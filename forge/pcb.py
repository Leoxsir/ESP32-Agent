"""Explicit placement-only export. Never write to an existing schematic project."""
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path
import re
import time
import uuid

from . import drawing, eda, pcb_api as api, schematic_api as sch, sheet
from .design_validation import digest
from .locking import workspace_lock
from .placement import inside, place, validate_config, verify_parts
from .projects import Projects, write_json


@contextmanager
def board_session(cli, pid):
    with drawing.editor(cli) as invoke:
        if invoke(sch.OPEN, pid) is not True:
            raise RuntimeError("新建工程未能打开")
        page = invoke(sch.PAGE, pid)
        if page["projectId"] != pid:
            raise RuntimeError("活动工程不一致")
        pcb = invoke(api.OPEN, dict(page=page))

        def call(operation, **kwargs):
            return invoke(operation, dict(page=page, pcb=pcb, **kwargs))
        yield call


def check_result(config, netlist, plan, parts, outlines):
    count = verify_parts(netlist, parts)
    w,h = validate_config(config)
    if len(outlines) != 1:
        raise ValueError("板框数量异常")
    path = outlines[0]
    if len(path) != 11 or path[2] != "L":
        raise ValueError("板框不是预期闭合矩形")
    vertices = [tuple(path[i:i+2]) for i in (0,3,5,7,9)]
    expected = [(0,0),(w,0),(w,h),(0,h)]
    if vertices[0] != vertices[-1] or any(not any(
            abs(x-a)<.05 and abs(y-b)<.05 for x,y in vertices) for a,b in expected
    ) or any(x!=a and y!=b for (x,y),(a,b) in zip(vertices,vertices[1:])):
        raise ValueError("重开后板框尺寸或闭合性不符")
    actual = {p["ref"]:p for p in parts}
    if len(plan) != len(parts) or {p["ref"] for p in plan} != set(actual):
        raise ValueError("布局计划位号不完整")
    checked = []
    for row in plan:
        p = actual[row["ref"]]
        if any(abs(p[k]-row[k]) > .05 for k in ("x","y","rotation")):
            raise ValueError("重开后位置或角度不一致 "+row["ref"])
        checked.append(dict(row,x=p["x"],y=p["y"]))
    inside(config,checked)
    return count


def generate(circuit, out, config, *, profile="baseline"):
    w,h = validate_config(config)
    write_json(out/"board.json",config)
    report = drawing.generate(circuit,out,"Forge-PCB-"+uuid.uuid4().hex[:10])
    write_json(out/"schematic.json",report)
    geometry_check = report["overlap"]
    if (not report["matched"] or report["drc"]["status"] != "clean" or geometry_check["collisions"]
            or geometry_check["unchecked"] or geometry_check["checked"] != report["components"]
            or report["format_summary"].get("error")):
        raise ValueError("新建原理图未通过连接、重叠或规则检查，未导入 PCB")
    pid = report["projectId"]
    netlist = json.loads((out/"netlist.json").read_text(encoding="utf-8"))
    layout = json.loads((out/"layout.json").read_text(encoding="utf-8"))
    cli = eda.executable()
    if eda.doctor(cli)["mode"] != "HALF_OFFLINE":
        raise ValueError("PCB 初排需要半离线模式")
    files = list((Path(report["manifest"]).parent/"pcb").glob("*.epcb2"))
    if len(files)!=1:
        raise ValueError("未找到唯一的新建 PCB 文件")
    disk = files[0]
    original = disk.read_bytes()
    with board_session(cli,pid) as call:
        if call(api.IMPORT) is not True:
            raise RuntimeError("未确认原理图导入结果，不重复导入")
        for attempt in range(5):
            parts = call(api.READ)
            if len(parts)==len(netlist["components"]):
                break
            time.sleep(.6)
        write_json(out/"imported.json",parts)
        verify_parts(netlist,parts)
        if any(p["rotation"] for p in parts):
            raise ValueError("导入包含预旋转器件，需手动布局")
        geometry = call(api.GEOMETRY, ids=sorted({p["foot"]["uuid"] for p in parts}))
        write_json(out/"geometry.json",geometry)
        plan = place(parts,geometry,layout,circuit["sheet_input"],config,profile=profile)
        write_json(out/"placement.json",plan)
        ids = {p["ref"]:p["id"] for p in parts}
        if call(api.PLACE,w=w,h=h,plan=[dict(row,id=ids[row["ref"]]) for row in plan]) is not True:
            raise RuntimeError("PCB 保存失败")
        for _ in range(30):
            if disk.is_file() and disk.stat().st_size and disk.read_bytes()!=original:
                break
            time.sleep(.3)
        else:
            raise RuntimeError("PCB 文件未确认落盘")
    with board_session(cli,pid) as call:
        final = call(api.READ)
        info = call(api.CHECK)
        write_json(out/"pcb-pads.json", final)
        write_json(out/"outline.json",info)
        pads = check_result(config,netlist,plan,final,info["outlines"])
        try:
            drc = call(api.DRC)
            if not isinstance(drc,dict) or not isinstance(drc.get("violations"),list):
                raise ValueError("未获取 PCB 规则明细")
        except (RuntimeError,ValueError) as error:
            drc = dict(state="incomplete",reason=str(error),violations=[])
    write_json(out/"pcb-drc.json",drc)
    check = eda.call(cli, "format", "validate", "--file", str(disk))
    write_json(out/"pcb-format.json",check)
    from .board_preview import render
    (out/"board.svg").write_text(render(config,plan,final),encoding="utf-8")
    return dict(placement_verified=True,routed=False,format_ok=check.get("ok") is True,
                format_summary=check.get("summary",{}),manifest=report["manifest"],components=len(final),pads=pads,
                ratlines=info.get("ratlines"),drc=drc["state"],violations=drc.get("totalCount"),
                rules=dict(Counter(i.get("errorType","?") for i in drc["violations"])),config=config)


def create(engine, project, run_id, revision, config, *, route=False, optimize=False):
    if not re.fullmatch("[a-f0-9]{12}",run_id) or type(revision) is not int:
        raise ValueError("无效运行或版本")
    validate_config(config)
    projects = Projects(engine.root)
    root = projects.path(project)
    with engine.locked(), workspace_lock(root/".eda.lock"):
        results = drawing.approved_results(engine,project,run_id,revision)
        pins = results["mcu_pins"]["deliverable"]
        if (not pins["mcu"]["bare_chip"] or "rf" in pins["mcu"]["required_blocks"]) and not config.get("keepouts"):
            raise ValueError("模组或射频方案须先按参考设计提供禁布区")
        circuit = sheet.reviewed(results["circuit"]["deliverable"],pins)
        action = "route" if route else "pcb"
        builder = generate
        if route or optimize:
            from .routing import generate as builder
            if optimize:
                action = "optimize"
                from .optimize import generate as builder
            if not pins["mcu"]["bare_chip"] or set(pins["mcu"]["required_blocks"]) & {"rf","usb"}:
                raise ValueError("模组、射频和 USB 需单独约束，请保留初排")
        relative = f"artifacts/{run_id}/{action}-{revision}-{digest(config)[:12]}"
        out = projects.inside(project,relative)
        report = out/f"{action}-report.json"
        if report.is_file():
            cached = json.loads(report.read_text(encoding="utf-8"))
            if optimize:
                from .optimize import compare
                actual = compare(out)
                if any(cached.get(k)!=v for k,v in actual.items()):
                    raise ValueError("候选存档已变化，请检查预审数据，已停止显示旧推荐")
            return cached
        if (out/"created.json").exists():
            raise ValueError(f"已有未完成的独立工程，请核对 {relative}/created.json，未重复创建")
        out.mkdir(parents=True,exist_ok=True)
        engine.store.event(run_id,f"{action}.started",dict(revision=revision,directory=relative))
        try:
            result = builder(circuit,out,config)
            result.update(revision=revision,directory=relative)
            write_json(report,result)
            engine.store.event(run_id,f"{action}.finished",dict(directory=relative,ratlines=result["ratlines"]))
            return result
        except Exception as exc:
            engine.store.event(run_id,f"{action}.failed",dict(directory=relative,error=str(exc)))
            raise
