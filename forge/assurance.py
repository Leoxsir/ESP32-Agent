"""Offline, revision-scoped design review and laboratory handoff."""
import hashlib
import io
import json
from decimal import Decimal, InvalidOperation
import re
import zipfile

from . import chips, drawing, knowledge, optimize, preflight, sheet
from .design_validation import validate_design
from .projects import Projects
from .store import now
from .operations import port_history

INVALID = (ValueError, OSError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError, RecursionError)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False).encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    if path.is_symlink() or path.stat().st_size > 16*1024*1024:
        raise ValueError("证据文件异常")
    return json.loads(path.read_bytes())


def boards(base, revision):
    for folder in sorted(base.glob("*-"+str(revision)+"-????????????")):
        if folder.is_symlink() or not re.fullmatch(r"(route|optimize)-\d+-[a-f0-9]{12}", folder.name):
            continue
        candidates = [folder] if folder.name.startswith("route-") else [folder/k for k in optimize.PROFILES]
        for candidate in candidates:
            if candidate.is_symlink() or not (candidate/"preflight.json").exists():
                continue
            name = candidate.relative_to(base).as_posix()
            try:
                if any(p.is_symlink() for p in candidate.iterdir()):
                    raise ValueError()
                yield name, preflight.recheck(candidate, candidate/"snapshot.epcb2")
            except INVALID:
                yield name, None


def review(engine, run, root, selected):
    rid, rev, results = run["id"], run["revision"], run["results"]
    base = root/"artifacts"/rid
    if base.resolve() != base:
        raise ValueError("设计目录不可为链接")
    rows = []
    proofs = {}

    def add(label, weight, ok, remedy):
        rows.append(dict(label=label, weight=weight, points=weight if ok else 0,
                         remedy="" if ok else remedy))

    for key, label, weight in (("sensors", "器件与资料", 10), ("mcu_pins", "引脚分配与启动约束", 20),
                               ("circuit", "原理图、供电、去耦与复位", 20)):
        reason = "完成该阶段并保存产物"
        valid = False
        if key in results:
            try:
                step = next(s for s in run["steps"] if s["id"] == key)
                result = results[key]
                checked = validate_design(result["deliverable"], step["design_phase"], root, results)
                artifact = run["artifacts"][key]
                path = (root/artifact["path"]).resolve()
                if base not in path.parents:
                    raise ValueError()
                raw = path.read_bytes()
                if sha(raw) != artifact["sha256"] or json.loads(raw) != result:
                    raise ValueError()
                proofs[key] = sha(raw)
                valid = checked["ready_for_review"] is True
                reason = "、".join(checked["errors"][:4]) or "复核资料"
            except INVALID:
                reason = "产物已变更或不完整，回退修订"
        add(label, weight, valid, reason)
    try:
        drawing.approved_results(engine, run["project"], rid, rev)
        approved = all(r["points"] for r in rows)
    except INVALID:
        approved = False
    add("三次人工审核与快照", 10, approved, "逐阶段审核并核对当前版本")
    matched = False
    if approved:
        try:
            folder = base/f"drawing-{rev}"
            if folder.is_symlink():
                raise ValueError()
            report = read(folder/"report.json")
            netlist = read(folder/"netlist.json")
            circuit = sheet.reviewed(results["circuit"]["deliverable"], results["mcu_pins"]["deliverable"])
            matched = (report["revision"] == rev and report["projectId"] == netlist["projectId"]
                       and drawing.compare(circuit, netlist)["matched"] and read(folder/"drc.json")["status"] == "clean")
            proofs["netlist"] = sha(encode(netlist))
        except INVALID:
            pass
    add("EDA 网表一致且规则检查干净", 15, matched, "重新回读网表，检查未连接及规则告警")
    if selected is not None and not isinstance(selected, str):
        raise ValueError("无效 PCB 候选")
    choices = dict(boards(base, rev))
    if not selected and len(choices) == 1:
        selected = next(iter(choices))
    if selected and selected not in choices:
        raise ValueError("请重新选择本版 PCB")
    pcb = choices.get(selected)
    if pcb:
        proofs["pcb"] = pcb["pcb_sha256"]
    add("PCB 布线与预审", 25, approved and pcb and not pcb["blockers"],
        ("处理 " + "、".join(pcb["blockers"]) if pcb and pcb["blockers"] else
         "选择本版候选，核对 PCB 快照、回流及预审资料，完成设计审核"))
    chip = results.get("mcu_pins", {}).get("deliverable", {}).get("mcu", {})
    chip = chip.get("mpn") if isinstance(chip, dict) else None
    history = []
    if isinstance(chip, str) and 0 < len(chip) <= 128:
        series = chips.series(chip)
        hits = knowledge.search(engine, run["project"], series, "故障", exclude=rid)
        history = [dict(title=x["title"], lines=x["lines"][:3]) for x in hits["items"]
                   if knowledge.normalize(x["title"].split(" · ")[0]) == knowledge.normalize(series)][:5]
    return dict(rows=rows, score=sum(r["points"] for r in rows), proofs=proofs, chip=chip,
                candidates=list(choices), selected=selected, history=history,
                manual=pcb["manual"] if pcb else ["复核封装、叠层、电源、时序、回流和装配公差"])


def measurement(data):
    row = {}
    for key in ("board", "fixture", "conditions", "test", "unit", "firmware"):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip() or len(value)>160 or not value.isprintable():
            raise ValueError("请填写板号、仪器、条件、项目、单位及固件摘要")
        row[key] = value.strip()
    if not re.fullmatch("[0-9a-f]{64}", row["firmware"]):
        raise ValueError("请输入固件镜像的 SHA-256")
    raw = data.get("raw")
    if not isinstance(raw, str) or not 0 < len(raw) <= 32000:
        raise ValueError("请输入最多 32000 字符的原始读数")
    tokens = [data.get("low"), data.get("high")] + re.split(r"[,，\s]+", raw.strip())
    if any(not isinstance(x, str) or not re.fullmatch(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", x) for x in tokens):
        raise ValueError("上下限与读数均须为数值")
    try:
        low, high, *samples = map(Decimal, tokens)
    except InvalidOperation:
        raise ValueError("无效读数") from None
    if any(abs(x.adjusted())>300 for x in [low,high]+samples) or low>high:
        raise ValueError("请检查上下限及读数范围")
    failures = sum(not low<=v<=high for v in samples)
    return dict(row, raw=raw, low=str(low), high=str(high), count=len(samples), failures=failures,
                result="超限" if failures else "范围内", minimum=str(min(samples)), maximum=str(max(samples)))


def build_matches(directory, firmware):
    """Match an image digest, without assuming it reached a physical board."""
    matches = []
    outputs = directory/"outputs"
    if outputs.is_symlink():
        return matches
    for path in sorted(outputs.glob("*_idf-build.json"), reverse=True):
        try:
            result = read(path)
            if result["ok"] is not True or result["action"] != "build":
                continue
            offsets = [k for k,v in result["files"].items() if v["sha256"] == firmware]
            if offsets:
                matches.append(dict(target=knowledge.text(result["target"]), version=knowledge.text(result["version"]),
                                    offsets=offsets, build_sha256=sha(encode(result))))
        except INVALID:
            continue
        if len(matches)>=5:
            break
    return matches


def bundle(report):
    lines = ["# 打板前审查与实验记录", "", f'{report["project"]} · {report["run_id"]} · R{report["revision"]}',
             "", f'证据评分 {report["score"]}/100。仅供审查，未授权投产。', ""]
    for r in report["rows"]:
        lines.append(f'- {r["points"]}/{r["weight"]} {r["label"]}　{r["remedy"]}')
    lines += ["", "## 人工复核"] + ["- "+s for s in report["manual"]]
    lines += ["", "## 同系列历史线索"] + ["- "+x["title"]+" "+" ".join(x["lines"]) for x in report["history"]]
    lines += ["", "## 人工录入实验（未验证设备身份）", f'缺失或失效记录 {report["invalid"]} 条']
    for row in report["lab"]:
        lines.append("- " + " · ".join(str(row[k]) for k in ("board","test","result","failures","unit","firmware")))
    lines += ["", "## 运行记录", f'模型调用 {report["calls"]} / {report["limit"]} 次',
              f'PCB 候选 {report["selected"] or "未选择"}']
    lines.extend(f'- {x["time"]} {x["kind"]} {x["step"] or ""}' for x in report["failures"])
    files = {"review.md": "\n".join(lines).encode(), "evidence.json": encode(report)}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, raw in files.items():
            z.writestr(name, raw)
        z.writestr("SHA256SUMS", "".join(f"{sha(raw)}  {name}\n" for name, raw in files.items()))
    return buf.getvalue()


def action(engine, project, session, data):
    projects = Projects(engine.root)
    root = projects.path(project)
    with engine.locked():
        directory, chat = projects.conversation(project, session)
        rid = data.get("run_id")
        rev = data.get("revision")
        if not isinstance(rid, str) or not re.fullmatch("[0-9a-f]{12}", rid) or chat.get("run_id") != rid:
            raise ValueError("请刷新当前设计对话")
        run = engine.store.project_run(rid, project)
        if (type(rev) is not int or rev != run["revision"] or run["workflow"] != "esp32-sensor-design"
                or run.get("conversation_id") not in (None, session)):
            raise ValueError("设计或版本已变化")
        op = data.get("op", "review")
        if op not in ("review", "record", "export", "budget"):
            raise ValueError("未知审查操作")
        scope = dict(project=project, run_id=rid, revision=rev, session=session)
        report = review(engine, run, root, data.get("selected"))
        if op == "budget":
            limit = data.get("limit")
            if type(limit) is not int or not 0<=limit<=1000:
                raise ValueError("调用上限须为 0 至 1000 的整数")
            run["call_limit"] = limit
            engine.store.save(run)
            engine.store.event(rid, "budget.changed", dict(limit=limit, revision=rev))
        if op == "record":
            row = measurement(data)
            row["builds"] = build_matches(directory, row["firmware"])
            raw = encode(dict(scope, measurement=row, time=now(), proofs=report["proofs"]))
            path = projects.archive(project, session, "outputs", "measurement.json", raw)
            engine.store.event(rid, "lab.recorded", dict(scope, file=path.name, sha256=sha(raw)))
        records, invalid, cursor, failures = [], 0, 0, []
        while True:
            events = engine.store.events(rid, cursor)
            for event in events:
                cursor = event["seq"]
                body = event["data"]
                if event["kind"].endswith(".failed"):
                    failures.append(dict(time=event["time"], kind=event["kind"], step=body.get("step")))
                if event["kind"] != "lab.recorded" or body.get("revision") != rev or body.get("session") != session:
                    continue
                try:
                    path = directory/"outputs"/body["file"]
                    if path.resolve().parent != directory/"outputs" or path.is_symlink() or path.stat().st_size>256000:
                        raise ValueError()
                    raw = path.read_bytes()
                    if sha(raw) != body["sha256"]:
                        raise ValueError()
                    saved = json.loads(raw)
                    if saved["proofs"] != report["proofs"]:
                        raise ValueError()
                    records.append(dict(saved["measurement"], time=saved["time"], sha256=body["sha256"]))
                except INVALID:
                    invalid += 1
            if len(events)<500:
                break
        report.update(scope, ports=port_history(engine.store, project), schema=1, time=now(), production_ready=False, lab=records, invalid=invalid,
                      calls=run.get("calls_used", 0), limit=run.get("call_limit", 60),
                      failures=failures[-10:], status=run["status"])
        if op == "export":
            blob = bundle(report)
            if len(blob)>20*1024*1024:
                raise ValueError("审查包超过下载上限")
            path = projects.archive(project, session, "outputs", "review.zip", blob)
            engine.store.event(rid, "review.exported", dict(revision=rev, sha256=sha(blob)))
            return dict(path=path.relative_to(root).as_posix(), name=path.name)
        return report
