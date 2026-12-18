"""Create new local schematics only. Existing editor sessions are never write targets."""
import base64
import json
import math
import re
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from . import eda, schematic_api as api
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
        return eda.call(cli, "invoke", "--session", str(sid), "--code-file", "-", source=source)

    try:
        yield invoke
    finally:
        closed = eda.call(cli, "session", "close", "--session", str(sid), "--destroy")
        if closed.get("sessionId") != sid or closed.get("status") != "closed":
            raise RuntimeError("请检查绘图会话是否已关闭")


def plan(circuit, devices):
    """Pack rows using full symbol bounds plus clearance for named wire ends."""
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
        if not package or (requested != package and not
                (re.fullmatch(r"[RC]\d{4}", requested) and requested[1:] == package)):
            raise ValueError(f"{ref} 审核封装 {requested} 与目录封装 {package or '缺失'} 不一致，请先核对")
        pins = [dict(number=str(p["number"]), net=p["net"]) for p in components[ref]]
        if sorted(p["number"] for p in pins) != sorted(device["pins"]):
            raise ValueError(f"{ref} 符号引脚和已批准物理脚不一致，需核对多部件、隐藏脚和 EP")
        box = device["bbox"]
        lead = max(50, 10 + max(len(p["net"] or "") for p in pins) * 6)
        w = math.ceil((box["maxX"] - box["minX"] + 2*lead + 70)/10)*10
        vertical = lead if device.get("vertical", True) else 0
        h = math.ceil((box["maxY"] - box["minY"] + 2*vertical + 70)/10)*10
        nets = {p["net"] for p in pins if p["net"] and p["net"] != "GND"}
        frequency.update(nets)
        part = dict(device, ref=ref, pins=pins, lead=lead,
                    x=100+lead+35-box["minX"], y=-80-vertical-40-box["maxY"])
        boxes.append((w, h, nets, part))

    # Keep local nets together within a row. Retry at full width and then
    # without connectivity preference if a compact layout would overflow.
    target = min(1350, max([240 * math.ceil(math.sqrt(len(boxes)))] + [b[0] for b in boxes]))
    for limit, group in ((target, True), (1350, True), (1350, False)):
        remaining = sorted(boxes, key=lambda b: (-b[1], -b[0], b[3]["ref"]))
        parts = []
        y = width = 0
        while remaining:
            x = 0
            height = remaining[0][1]
            if y + height > 850 or remaining[0][0] > limit:
                break
            adjacent = set()
            while remaining:
                fits = [b for b in remaining if x+b[0] <= limit]
                if not fits:
                    break
                def affinity(b):
                    return sum(1 / frequency[n] for n in sorted(adjacent & b[2]))
                selected = max(fits, key=affinity) if group and adjacent else fits[0]
                remaining.remove(selected)
                w, _, adjacent, part = selected
                parts.append(dict(part, x=part["x"]+x, y=part["y"]-y))
                x += w
            width = max(width, x)
            y += height
        if not remaining:
            return parts, dict(minX=100, maxX=100+width, minY=-80-y, maxY=-80)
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
    for key in sorted(expected.keys() | actual.keys()):
        if expected.get(key) != actual.get(key):
            errors.append(f"{key[0]}.{key[1]} 预期 {expected.get(key, '无此脚') or 'NC'}，实际 {actual.get(key, '缺失') or 'NC'}")
    return dict(matched=bool(expected) and not errors, errors=errors, components=len(seen),
                pins=len(actual), nets=len(set(actual.values()) - {""}))


def generate(circuit, out, name):
    cli = eda.executable()
    info = eda.doctor(cli)
    if info["mode"] != "HALF_OFFLINE":
        raise ValueError("当前绘图仅支持半离线模式，未自动切换模式")
    with editor(cli) as invoke:
        devices = []
        unique = [dict(lcsc=code, mpn=mpn) for code, mpn in
                  dict.fromkeys((b["lcsc"], b["mpn"]) for b in circuit["bom"])]
        for i in range(0, len(unique), 8):
            devices.extend(invoke(api.PREFLIGHT, unique[i:i+8]))
        parts, region = plan(circuit, devices)
        write_json(out/"layout.json", parts)
        paths = invoke("return await eda.sys_FileSystem.getProjectsPaths();", None)
        if not isinstance(paths, list) or not paths:
            raise RuntimeError("未获取到本地工程位置，请检查 EDA 外部交互权限")
        # Creation can succeed even when the CLI response is lost. Never silently repeat it.
        write_json(out/"created.json", dict(name=name, status="requested"))
        pid = invoke(api.CREATE, name)
        write_json(out/"created.json", dict(name=name, projectId=pid))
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
        ctx = {"page": page}
        try:
            for part in parts:
                placed = invoke(api.PLACE, dict(ctx, part=part))
                if placed["ref"] != part["ref"] or placed["count"] != len(part["pins"]):
                    raise RuntimeError("放置结果不一致 " + part["ref"])
        finally:
            if invoke(api.PERSIST, ctx) is not True:
                raise RuntimeError("未确认工程写入")
        sheets = list((manifest.parent/"sch").rglob("*.esch2"))
        if len(sheets) != 1:
            raise RuntimeError("未找到唯一的已保存图页")
        check = eda.call(cli, "format", "validate", "--file", str(sheets[0]))
        write_json(out/"format.json", check)
        if check.get("ok") is not True:
            raise RuntimeError("源文件校验未通过，详见 format.json")
        for attempt in range(3):
            netlist = invoke(api.EXPORT, ctx)
            if netlist.get("projectId") != pid:
                raise RuntimeError("导出网表工程 ID 不匹配")
            write_json(out/"netlist.json", netlist)
            report = compare(circuit, netlist)
            if report["matched"] or attempt == 2:
                break
            time.sleep(1)
        write_json(out/"comparison.json", report)
        png = base64.b64decode(invoke(api.PREVIEW, dict(ctx, region=region)), validate=True)
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("未返回有效的 PNG 预览")
        (out/"preview.png").write_bytes(png)
    return dict(report, manifest=str(manifest), version=info["version"], projectId=pid,
                format_summary=check.get("summary", {}))


def draw(engine, project, run_id, revision):
    if not re.fullmatch("[a-f0-9]{12}", run_id) or type(revision) is not int:
        raise ValueError("无效运行或版本")
    projects = Projects(engine.root)
    root = projects.path(project)
    with engine.locked(), workspace_lock(root/".eda.lock"):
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
        relative = f"artifacts/{run_id}/drawing-{revision}"
        out = projects.inside(project, relative)
        if (out/"report.json").is_file():
            return json.loads((out/"report.json").read_text(encoding="utf-8"))
        if (out/"created.json").exists():
            raise ValueError(f"该版本已有未完成的工程，请先核对 {relative}/created.json，避免重复创建")
        out.mkdir(parents=True, exist_ok=True)
        name = "Forge-" + uuid.uuid4().hex[:12]
        engine.store.event(run_id, "eda.started", {"revision":revision, "name":name})
        try:
            result = generate(results["circuit"]["deliverable"], out, name)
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
