"""Create new schematics only. Existing editor sessions are never write targets."""
import base64
import json
import math
import re
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from . import eda, schematic_api as api, sheet
from .projects import Projects, write_json
from .locking import workspace_lock


@contextmanager
def editor(cli):
    prior = {str(s["sessionId"]) for s in eda.call(cli, "session", "list")}
    opened = eda.call(cli, "open", "--headless", "true")
    sid = opened.get("sessionId")
    sessions = eda.call(cli, "session", "list")
    if not sid or str(sid) in prior or not any(
        s.get("sessionId") == sid and s.get("origin") == "cli" and s.get("headless") is True
        and not s.get("path") for s in sessions
    ):
        raise RuntimeError("未能确认独立空白会话，停止绘图")

    def invoke(operation, data):
        source = ("const input=" + json.dumps(data, allow_nan=False) + ";\n" + operation).encode()
        value = eda.call(cli, "invoke", "--session", str(sid), "--code-file", "-", source=source)
        return json.loads(value) if operation == api.EXPORT else value

    try:
        yield invoke
    finally:
        closed = eda.call(cli, "session", "close", "--session", str(sid), "--destroy")
        if closed.get("sessionId") != sid or closed.get("status") != "closed":
            raise RuntimeError("请检查绘图会话是否已关闭")


def same_package(requested, package):
    """Normalize typography, retaining family, pin count, dimensions and suffixes."""
    a, b = (str(x or "").strip().upper() for x in (requested, package))
    if not a or not b:
        return False
    if a == b or (re.fullmatch(r"[RC]\d{4}",a) and a[1:] == b):
        return True
    def qfn(name):
        m = re.fullmatch(r"(QFN|WQFN|VQFN|TQFN)-?(\d+) *(?:\(([^()]+)\)| (.+))",name)
        if m:
            size = re.fullmatch(r"(\d+(?:\.\d+)?) *[X×*] *(\d+(?:\.\d+)?)(?: *MM)?", (m[3] or m[4]).strip())
            if size:
                return m[1], m[2], size[1], size[2]
    normalized = qfn(a)
    return normalized is not None and normalized == qfn(b)


def plan(circuit, devices, decoration=None):
    """Pack within a landscape sheet, snapping pin endpoints to the 5-unit grid."""
    library = {d["lcsc"]: d for d in devices}
    components = {item["ref"]: item["pins"] for item in circuit["components"]}
    boxes = []
    frequency = Counter()
    for item in circuit["bom"]:
        ref = item["ref"]
        device = library.get(item["lcsc"])
        if not device or device["mpn"] != item["mpn"]:
            raise ValueError(f"{ref} 库型号与审核记录不一致")
        package = str(device.get("footprint") or "").strip().upper()
        requested = str(item["footprint"]).strip().upper()
        if not same_package(requested, package):
            raise ValueError(f"{ref} 审核封装 {requested} 与目录封装 {package or '缺失'} 不一致，请先核对")
        pins = [dict(number=str(p["number"]), net=p["net"]) for p in components[ref]]
        if sorted(p["number"] for p in pins) != sorted(device["pins"]):
            raise ValueError(f"{ref} 符号引脚和已批准物理脚不一致，需核对多部件、隐藏脚和 EP")
        box = device["bbox"]
        lead = max(50, 10 + 5 * max(len(p["net"] or "") for p in pins))
        w = math.ceil((box["maxX"] - box["minX"] + 2*lead + 70)/10)*10
        vertical = lead if device.get("vertical", True) else 0
        h = math.ceil((box["maxY"] - box["minY"] + 2*vertical + 70)/10)*10
        nets = {p["net"] for p in pins if p["net"] and p["net"] != "GND"}
        frequency.update(nets)
        x = 60 + lead + 35 - box["minX"]
        y = 760 - vertical - 40 - box["maxY"]
        anchor = device.get("anchor", {"x": 0, "y": 0})
        x = round((x+anchor["x"])/5)*5-anchor["x"]
        y = round((y+anchor["y"])/5)*5-anchor["y"]
        part = dict(device, ref=ref, pins=pins, lead=lead, x=x, y=y)
        boxes.append((w, h, nets, part))

    if decoration is not None:
        arranged = sheet.layout(circuit, boxes)
        if arranged:
            parts, details = arranged
            decoration.update(details)
            return parts, dict(minX=55, maxX=1115, minY=55, maxY=765)

    # Fit smaller parts beside tall ICs. Retry with tighter horizontal margins
    # and largest parts first if grouping by common signal consumes too much space.
    for inset, group in ((0, True), (0, False), (20, True), (20, False)):
        skyline = [0] * 105
        parts = []
        width = 0
        remaining = sorted(boxes, key=lambda b: (-b[1], -b[0], b[3]["ref"]))
        adjacent = set()
        while remaining:
            def affinity(b):
                return sum(1 / frequency[n] for n in sorted(adjacent & b[2]))
            selected = max(remaining, key=affinity) if group and adjacent else remaining[0]
            remaining.remove(selected)
            w, h, adjacent, part = selected
            h -= inset
            cells = (w-inset) // 10
            choices = [(max(skyline[i:i+cells]), i) for i in range(106-cells)]
            if not choices or min(choices)[0]+h > 700:
                break
            y, i = min(choices)
            skyline[i:i+cells] = [y+h] * cells
            width = max(width, (i+cells)*10)
            parts.append(dict(part, x=part["x"]+i*10-inset//2, y=part["y"]-y))
        if len(parts) == len(boxes):
            return parts, dict(minX=60, maxX=60+width, minY=760-max(skyline), maxY=760)
    raise ValueError("超出单图页布局范围，请拆分设计，未创建工程")


def compare(circuit, netlist):
    expected = {(c["ref"], str(p["number"])): p["net"] or ""
                for c in circuit["components"] for p in c["pins"]}
    bom = {b["ref"]: b for b in circuit["bom"]}
    actual, seen, errors = {}, set(), []
    for comp in netlist["components"].values():
        props = comp["props"]
        ref = props["Designator"]
        if ref in seen or ref not in bom:
            errors.append(f"重复或未知位号 {ref}")
        seen.add(ref)
        if ref in bom:
            for key, field in (("Supplier Part", "lcsc"), ("Manufacturer Part", "mpn")):
                if props.get(key) != bom[ref][field]:
                    errors.append(f"{ref} {key} 不符")
        for pin in comp["pinInfoMap"].values():
            key = (ref, str(pin["number"]))
            if key in actual:
                errors.append(f"重复端点 {key}")
            actual[key] = pin["net"] or ""
    differences = []
    structural = bool(errors) or set(actual) != set(expected) or seen != set(bom)
    for key in sorted(expected.keys() | actual.keys()):
        if expected.get(key) != actual.get(key):
            differences.append(dict(ref=key[0], number=key[1], expected=expected.get(key), actual=actual.get(key)))
            errors.append(f"{key[0]}.{key[1]} 预期 {expected.get(key, '无此脚') or 'NC'}，实际 {actual.get(key, '缺失') or 'NC'}")
    return dict(matched=bool(expected) and not structural and not errors, errors=errors, components=len(seen),
                differences=differences, structural=structural,
                pins=len(actual), nets=len(set(actual.values()) - {""}))


def repair_plan(report, wires):
    """Require an unambiguous discrepancy on an owned, labelled stub. Never guess connectivity."""
    changes = []
    if report["structural"] or not 1 <= len(report["differences"]) <= 8:
        return []
    ids = Counter(w["id"] for w in wires.values())
    for diff in report["differences"]:
        wire = wires.get((diff["ref"], diff["number"]))
        if (not wire or not wire["id"] or ids[wire["id"]] != 1 or not diff["expected"]
                or not diff["actual"] or wire["net"] != diff["actual"]):
            return []
        changes.append({**wire, **diff})
    return changes


def verify(invoke, ctx, circuit, wires, out):
    """Wait for derived data, repair at most once, compare the entire project again."""
    history = []
    audit = dict(reads=history, repairs=[])
    for cycle in range(2):
        for attempt in range(3):
            netlist = invoke(api.EXPORT, ctx)
            if netlist.get("projectId") != ctx["page"]["projectId"]:
                raise RuntimeError("导出网表工程 ID 不匹配")
            report = compare(circuit, netlist)
            history.append(report)
            write_json(out/"netlist.json", netlist)
            write_json(out/"verification.json", audit)
            if report["matched"]:
                return report
            if attempt < 2:
                time.sleep(1)
        if cycle or history[-3:] != [report]*3:
            break
        changes = repair_plan(report, wires)
        if not changes:
            break
        write_json(out/"before-repair.json", netlist)
        try:
            for change in changes:
                entry = dict(request=change)
                audit["repairs"].append(entry)
                write_json(out/"verification.json", audit)
                entry["result"] = invoke(api.REPAIR, dict(ctx, wire=change))
                write_json(out/"verification.json", audit)
        finally:
            if invoke(api.SAVE_CLOUD if ctx.get("cloud") else api.PERSIST, ctx) is not True:
                raise RuntimeError("未确认纠错落盘")
    return report


def design_rules(invoke, ctx):
    try:
        issues = invoke(api.DRC, ctx)
        if not isinstance(issues, list) or not all(isinstance(i, dict) and
                i.get("type") in ("warn", "error", "fatalError") and i.get("rule") for i in issues):
            raise ValueError("无法识别原理图规则检查结果")
    except (ValueError, RuntimeError) as exc:
        return dict(status="unavailable", reason=str(exc))
    warnings = sum(i["type"] == "warn" for i in issues)
    return dict(status="review" if issues else "clean", errors=len(issues)-warnings,
                warnings=warnings, rules=dict(Counter(i["rule"] for i in issues)), issues=issues)


def save_preview(invoke, ctx, region, out):
    png = base64.b64decode(invoke(api.PREVIEW, dict(ctx, region=region)), validate=True)
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise RuntimeError("未返回有效的 PNG 预览")
    (out/"preview.png").write_bytes(png)


def generate(circuit, out, name, *, cloud=False):
    cli = eda.executable()
    info = eda.doctor(cli)
    if cloud and info["mode"] != "ONLINE":
        raise ValueError("个人云端测试需要在线模式")
    if not cloud and info["mode"] != "HALF_OFFLINE":
        raise ValueError("当前绘图仅支持半离线模式，未自动切换模式")
    with editor(cli) as invoke:
        devices = []
        unique = [dict(lcsc=code, mpn=mpn) for code, mpn in
                  dict.fromkeys((b["lcsc"], b["mpn"]) for b in circuit["bom"])]
        if cloud:
            bindings = {row["LCSC"]:row for row in circuit["library"]}
            for part in unique:
                part["binding"] = bindings[part["lcsc"]]
        for i in range(0, len(unique), 8):
            devices.extend(invoke(api.PREFLIGHT, unique[i:i+8]))
        decoration = {}
        parts, region = plan(circuit, devices, decoration)
        write_json(out/"sheet.json", decoration)
        write_json(out/"layout.json", parts)
        if not cloud:
            paths = invoke("return await eda.sys_FileSystem.getProjectsPaths();", None)
            if not isinstance(paths, list) or not paths:
                raise RuntimeError("未获取到本地工程位置，请检查 EDA 外部交互权限")
        # Creation can succeed even when the CLI response is lost. Never silently repeat it.
        write_json(out/"created.json", dict(name=name, status="requested"))
        pid = invoke(api.CREATE, name)
        write_json(out/"created.json", dict(name=name, projectId=pid))
        if not cloud:
            for _ in range(20):
                manifest = next((Path(path)/name/(name+".eprj3") for path in paths
                                 if (Path(path)/name/(name+".eprj3")).is_file()), None)
                if manifest:
                    break
                time.sleep(0.25)
            if not manifest:
                raise RuntimeError(f"未找到新工程 {name} 的 .eprj3 文件，停止写入")
        if invoke(api.OPEN, pid) is not True:
            raise RuntimeError("新工程未能打开")
        page = invoke(api.PAGE, pid)
        if page["projectId"] != pid:
            raise RuntimeError("工程 ID 不一致")
        ctx = {"page": page, "cloud": cloud}
        wires = {}
        branches = []
        try:
            for part in parts:
                placed = invoke(api.PLACE, dict(ctx, part=part))
                if placed["ref"] != part["ref"] or placed["count"] != len(part["pins"]):
                    raise RuntimeError("放置结果不一致 " + part["ref"])
                branches.extend(placed["branches"])
                for wire in placed["wires"]:
                    wires[(part["ref"], wire["number"])] = wire
            if decoration and invoke(api.DECORATE, dict(ctx, sheet=decoration, branches=branches)) is not True:
                raise RuntimeError("图页标注未确认")
            if cloud:
                if not decoration:
                    decoration = dict(frames=[], labels=[], flags=[], links=[], traces=[])
                if invoke(api.CLOUD_CANVAS, dict(ctx, sheet=decoration, branches=branches)) is not True:
                    raise RuntimeError("云端画布写入未确认")
        finally:
            if invoke(api.SAVE_CLOUD if ctx.get("cloud") else api.PERSIST, ctx) is not True:
                raise RuntimeError("未确认工程写入")
        if not cloud:
            sheets = list((manifest.parent/"sch").rglob("*.esch2"))
            if len(sheets) != 1:
                raise RuntimeError("未找到唯一的已保存图页")
        report = verify(invoke, ctx, circuit, wires, out)
        audit = json.loads((out/"verification.json").read_text(encoding="utf-8"))
        report["repair_count"] = len(audit["repairs"])
        drc = design_rules(invoke, ctx)
        write_json(out/"drc.json", drc)
        report["drc"] = {k:v for k,v in drc.items() if k != "issues"}
        report["layout"] = {k: len(decoration.get(k, [])) for k in ("frames","labels","flags","links","traces")}
        try:
            overlap = invoke(api.OVERLAP, ctx)
            if (not isinstance(overlap, dict) or overlap.get("pageUuid") != page["doc"]
                    or type(overlap.get("checkedCount")) is not int
                    or not all(isinstance(overlap.get(k), list) for k in ("overlaps", "uncheckedComponents"))):
                raise ValueError("未能核实重叠检查图页或返回格式")
        except (RuntimeError, ValueError) as exc:
            overlap = dict(checkedCount=0, overlaps=[], uncheckedComponents=[], reason=str(exc))
        write_json(out/"overlap.json", overlap)
        report["overlap"] = dict(checked=overlap["checkedCount"], collisions=len(overlap["overlaps"]),
                                 unchecked=report["components"] if "reason" in overlap else len(overlap["uncheckedComponents"]))
        if not cloud:
            check = eda.call(cli, "format", "validate", "--file", str(sheets[0]))
            write_json(out/"format.json", check)
            if check.get("ok") is not True:
                raise RuntimeError("源文件校验未通过，详见 format.json")
        write_json(out/"comparison.json", report)
        if not cloud:
            save_preview(invoke, ctx, region, out)
    if cloud:
        return read_cloud(cli, circuit, out, ctx, region,
                          dict(report, manifest=name, cloud=True, version=info["version"], projectId=pid))
    return dict(report, manifest=str(manifest), version=info["version"], projectId=pid,
                format_summary=check.get("summary", {}))


def reopen_saved(invoke, pid):
    """The online client may still be closing the previous project session."""
    for attempt in range(3):
        try:
            if invoke(api.OPEN, pid) is True:
                return True
        except RuntimeError as exc:
            if "新工程打开失败" not in str(exc) or attempt == 2:
                raise
        if attempt < 2:
            time.sleep(1 + attempt)
    return False


def read_cloud(cli, circuit, out, ctx, region, report):
    """Read an existing page in a fresh session. Never initialize a missing sheet."""
    pid = report["projectId"]
    with editor(cli) as reopen:
        if (pid != ctx["page"]["projectId"] or not reopen_saved(reopen, pid)
                or reopen(api.READ_PAGE, ctx) is not True):
            raise RuntimeError("重新打开云端工程时图页不一致")
        saved = reopen(api.EXPORT, ctx)
        if saved.get("projectId") != pid:
            raise RuntimeError("云端回读工程 ID 不符")
        write_json(out/"reopened.json", saved)
        check = compare(circuit, saved)
        details = reopen(api.CLOUD_DETAILS, ctx)
        check["details"] = details
        expected = sorted([comp["ref"], str(pin["number"])] for comp in circuit["components"]
                          for pin in comp["pins"] if pin["net"] is None)
        if sorted(details["nc"]) != expected:
            check["errors"].append("NC 标记不一致")
        layout = report["layout"]
        if (details["frames"] != layout["frames"] or details["flags"] != layout["flags"]
                or details["texts"] != layout["frames"] + layout["labels"]):
            check["errors"].append("功能区、标注或电源符号数量不一致")
        check["matched"] = check["matched"] and not check["errors"]
        report["reopened"] = check
        report["matched"] = report["matched"] and check["matched"]
        drc = design_rules(reopen, ctx)
        write_json(out/"drc.json", drc)
        report["drc"] = {k:v for k,v in drc.items() if k != "issues"}
        write_json(out/"comparison.json", report)
        save_preview(reopen, ctx, region, out)
    return report


def approved_results(engine, project, run_id, revision):
    run = engine.store.project_run(run_id, project)
    results = run["results"]
    gate = results.get("schematic_review", {})
    if (run["status"] != "completed" or run["workflow"] != "esp32-sensor-design"
            or revision != run["revision"] or revision != gate.get("revision")
            or not all(results.get(k, {}).get("human_reviewed") is True
                       for k in ("sensors_review", "pins_review", "schematic_review"))
            or not {"sensors", "mcu_pins", "circuit"} <= gate.get("snapshots", {}).keys()):
        raise ValueError("当前版本尚未通过三次审核，或页面已过期")
    engine.check_review_snapshots(run, gate)
    return results


def draw(engine, project, run_id, revision, *, cloud=False):
    if not re.fullmatch("[a-f0-9]{12}", run_id) or type(revision) is not int:
        raise ValueError("无效运行或版本")
    projects = Projects(engine.root)
    root = projects.path(project)
    with engine.locked(), workspace_lock(root/".eda.lock"):
        if cloud:
            from .trial import WORKFLOW, snapshots
            run = engine.store.project_run(run_id, project)
            if run["workflow"] != WORKFLOW or run["revision"] != revision:
                raise ValueError("仅允许独立 C1 测试记录创建个人云端工程")
            results, fingerprint = snapshots(projects, project)
            if run["fingerprint"] != fingerprint or results != run["results"]:
                raise ValueError("草案或引用资料已变更，请重新导入")
        else:
            results = approved_results(engine, project, run_id, revision)
        relative = f"artifacts/{run_id}/drawing-{revision}"
        out = projects.inside(project, relative)
        if (out/"report.json").is_file():
            return json.loads((out/"report.json").read_text(encoding="utf-8"))
        if (out/"created.json").exists():
            raise ValueError(f"该版本已有未完成的工程，请先核对 {relative}/created.json，避免重复创建")
        out.mkdir(parents=True, exist_ok=True)
        name = ("Forge-C1-" if cloud else "Forge-") + uuid.uuid4().hex[:12]
        engine.store.event(run_id, "eda.started", {"revision":revision, "name":name})
        try:
            circuit = sheet.reviewed(results["circuit"]["deliverable"], results["mcu_pins"]["deliverable"])
            result = generate(circuit, out, name, cloud=True) if cloud else generate(circuit, out, name)
            result.update(revision=revision, directory=relative)
            write_json(out/"report.json", result)
            engine.store.event(run_id, "eda.finished", {"revision":revision, "matched":result["matched"]})
            return result
        except (KeyError, AttributeError, TypeError, IndexError) as exc:
            engine.store.event(run_id, "eda.failed", {"name":name, "error":"unexpected response"})
            raise RuntimeError("EDA 或设计数据字段不完整，请核对版本与报告") from exc
        except Exception as exc:
            engine.store.event(run_id, "eda.failed", {"name":name, "error":str(exc)})
            raise
