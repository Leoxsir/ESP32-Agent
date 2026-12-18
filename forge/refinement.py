"""One bounded name correction on a previously verified personal-cloud trial."""
import copy
import json
import re

from . import drawing, eda, schematic_api as api, trial
from .locking import workspace_lock
from .part_review import check_archive, supplement
from .projects import Projects, write_json


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def targets(drc, page):
    issues = drc.get("issues")
    if (drc.get("status") != "review" or not issues or len(issues) != 1
            or issues[0].get("type") != "warn" or issues[0].get("rule") != "ATTRMATCHCODE"):
        raise ValueError("仅可修订单条 ATTRMATCHCODE 警告")
    refs = {}
    for item in issues[0]["primitives"]:
        match = re.fullmatch(r"([A-Za-z]+[0-9]+)\(\$[^()]+\)", item["name"])
        if not match or match[1] in refs or item["sheet"] != page or not item["primitiveId"]:
            raise ValueError("警告定位不唯一或图页不符")
        refs[match[1]] = item["primitiveId"]
    if not 1 <= len(refs) <= 8 or len(set(refs.values())) != len(refs):
        raise ValueError("名称修订超出范围")
    return refs


def plan(circuit, netlist, refs, invoke):
    if not drawing.compare(circuit, netlist)["matched"]:
        raise ValueError("基础网表不一致")
    props = {x["props"]["Designator"]: x["props"] for x in netlist["components"].values()}
    library = {row["LCSC"]:row for row in circuit["library"]}
    devices, changes = {}, []
    for ref, ident in refs.items():
        p = props[ref]
        code = p["Supplier Part"]
        if code not in devices:
            devices[code] = invoke(api.NAME_SOURCE, library[code])
        source = devices[code]
        template = source["template"]
        if (not p.get("Name") or p["Name"] != source["name"] or p["Name"] == template
                or template not in ("={Value}", "={Manufacturer Part}")
                or (template == "={Value}" and (not p.get("Value") or source.get("value") != p["Value"]))):
            raise ValueError(ref + " 不满足恢复库名称模板的条件")
        changes.append(dict(ref=ref, id=ident, lcsc=code, mpn=p["Manufacturer Part"],
                            before=p["Name"], after=template))
    return changes


def corrected(netlist, changes):
    result = copy.deepcopy(netlist)
    props = {x["props"]["Designator"]:x["props"] for x in result["components"].values()}
    for change in changes:
        props[change["ref"]]["Name"] = change["after"]
    return result


def refine(engine, project, rid, revision, *, sources_only=False, electrical_only=False):
    projects = Projects(engine.root)
    root = projects.path(project)
    with engine.locked(), workspace_lock(root/".eda.lock"):
        run = engine.store.project_run(rid, project)
        if (run["workflow"] != trial.WORKFLOW or type(revision) is not int or revision != 0
                or run["revision"] != revision or not re.fullmatch("[a-f0-9]{12}", rid)):
            raise ValueError("仅允许验证过的 C1 测试运行")
        results, fingerprint = trial.snapshots(projects, project)
        if fingerprint != run["fingerprint"] or results != run["results"]:
            raise ValueError("草案或来源发生变化")
        relative = f"artifacts/{rid}/drawing-0"
        base = projects.inside(project, relative)
        out = projects.inside(project, relative+"/refinement")
        def audit():
            return electrical_report(projects, project, results, base, out, relative, fingerprint)

        if electrical_only:
            return audit()
        if not sources_only and not (base/"report.json").is_file():
            raise ValueError("请先生成并复读测试工程")
        out.mkdir(exist_ok=True)
        if sources_only or not (out/"supplemented.json").exists():
            review = supplement(root, results, out)
            engine.store.event(rid, "trial.sources", dict(summary=f"核对厂商资料后还有 {review['missing_refs']} 个位号缺少原厂引用"))
        else:
            review = read(out/"supplemented.json")
            check_archive(projects, project, review)
            review.pop("deliverable")
        if sources_only:
            return dict(review, directory=relative+"/refinement", electrical=audit())
        if (out/"report.json").is_file():
            return dict(read(out/"report.json"), sources=review, electrical=audit())
        report = read(base/"report.json")
        created = read(base/"created.json")
        pid, name = created["projectId"], created["name"]
        names = [e["data"]["name"] for e in engine.store.events(rid) if e["kind"]=="eda.started"]
        if (not names or names[-1] != name or not re.fullmatch("Forge-C1-[a-f0-9]{12}",name)
                or not re.fullmatch("[a-f0-9]{32}",pid) or report["projectId"] != pid
                or report["manifest"] != name or not report.get("cloud") or not report["matched"]
                or not report["reopened"]["matched"] or report["directory"] != relative):
            raise ValueError("未确认测试工程归属或复读结果")
        circuit = results["circuit"]["deliverable"]
        engine.store.event(rid, "trial.check", dict(summary="复核实时网表、库名称和规则定位"))
        try:
            result = repair(circuit, base, out, report)
        except Exception as exc:
            engine.store.event(rid, "trial.stop", dict(summary="修订中止，需复核 "+str(exc)[:160]))
            raise
        result.update(directory=relative+"/refinement", production_ready=False)
        write_json(out/"report.json", result)
        engine.store.event(rid, "trial.result", dict(summary="独立复读和 DRC 通过" if result["verified"] else "修订后需检查差异"))
        return dict(result, sources=review, electrical=audit() if result["verified"] else None)


def repair(circuit, base, out, report):
    cli = eda.executable()
    if eda.doctor(cli)["mode"] != "ONLINE":
        raise ValueError("需在线模式复读测试工程")
    pid, name = report["projectId"], report["manifest"]
    original = read(base/"reopened.json")
    audit = out/"changes.json"
    with drawing.editor(cli) as invoke:
        if invoke(api.OPEN, pid) is not True:
            raise RuntimeError("打开测试工程失败")
        page = invoke(api.TRIAL_PAGE, dict(id=pid, name=name))
        ctx = dict(page=page, cloud=True)
        refs = targets(read(base/"drc.json"), page["doc"])
        live = invoke(api.EXPORT, ctx)
        changes = plan(circuit, original, refs, invoke)
        expected = corrected(original, changes)
        if audit.exists():
            if read(audit) != changes or live != expected:
                raise ValueError("已有修订请求，未确认保存结果，停止重复写入")
        else:
            if live != original or live.get("projectId") != pid:
                raise ValueError("实时网表已变化，停止修订")
            drc = drawing.design_rules(invoke, ctx)
            if targets(drc, page["doc"]) != refs:
                raise ValueError("实时告警与原记录不一致")
            write_json(out/"before-drc.json", drc)
            write_json(audit, changes)
            if invoke(api.SET_NAMES, dict(ctx, projectName=name, changes=changes)) is not True:
                raise RuntimeError("修订未确认")
    region = dict(minX=55, maxX=1115, minY=55, maxY=765)
    result = drawing.read_cloud(cli, circuit, out, ctx, region, report)
    result["only_names_changed"] = read(out/"reopened.json") == expected
    result["verified"] = result["matched"] and result["only_names_changed"] and result["drc"]["status"] == "clean"
    result["changes"] = changes
    return result


def electrical_report(projects, project, results, base, out, relative, fingerprint):
    """Recheck local evidence without accessing an EDA session or a manufacturer site."""
    from .c1_review import review
    from .design_validation import digest, validate_design
    circuit = results["circuit"]["deliverable"]
    supplemented = out/"supplemented.json"
    if supplemented.exists():
        archive = read(supplemented)
        check_archive(projects, project, archive)
        enriched = archive["deliverable"]
        original = copy.deepcopy(circuit)
        for entry in archive["added"]:
            source = next((s for s in enriched["sources"] if s["id"] == entry["source"]), None)
            if not source or source["kind"] != "manufacturer" or source["url"] != entry["url"]:
                raise ValueError("补充来源不匹配")
            original["sources"].append(source)
            for item in original["bom"]:
                if item["ref"] in entry["refs"]:
                    if item["mpn"] != entry["mpn"] or item["lcsc"] != entry["lcsc"]:
                        raise ValueError("补充资料与料号不一致")
                    item["source_ids"].append(source["id"])
        if original != enriched:
            raise ValueError("补充资料改变了原设计")
        circuit = enriched
    strict = validate_design(circuit, "circuit", projects.path(project), results)
    manufacturers = {s["id"] for s in circuit["sources"] if s["kind"]=="manufacturer"}
    missing = [b["ref"] for b in circuit["bom"] if manufacturers.isdisjoint(b["source_ids"])]
    report = review(circuit)
    report.update(fingerprint=fingerprint, design_digest=digest(circuit), validation=strict,
                  missing_refs=missing, netlist="未绘图，仅检查草案", human_reviewed=False)
    revised = (out/"report.json").exists()
    folder = out if revised else base
    if not revised and (out/"changes.json").exists():
        raise ValueError("存在未完成的修订，请先独立复读")
    if (folder/"report.json").exists():
        saved = read(folder/"reopened.json")
        record = read(folder/"report.json")
        pid = read(base/"created.json")["projectId"]
        if (saved.get("projectId") != pid or record["projectId"] != pid or not record["matched"]
                or not record["reopened"]["matched"] or not drawing.compare(circuit, saved)["matched"]):
            raise ValueError("归档网表与 C1 不一致，请重新核对")
        if revised:
            changes = read(out/"changes.json")
            if (not record["verified"] or changes != record["changes"]
                    or saved != corrected(read(base/"reopened.json"), changes)):
                raise ValueError("名称修订记录不一致")
        report.update(netlist="修订后归档网表一致" if revised else "原始归档网表一致",
                      netlist_digest=digest(saved), drc=record["drc"])
    elif (base/"created.json").exists():
        raise ValueError("绘图未完成，缺少复读报告")
    filename = "electrical-"+digest(report)[:16]+".json"
    report["path"] = relative+"/refinement/"+filename
    if not (out/filename).exists():
        write_json(out/filename, report)
    elif read(out/filename) != report:
        raise ValueError("历史审查报告发生变化")
    return report
