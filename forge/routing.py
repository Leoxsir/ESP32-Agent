"""Native, isolated, two-layer experimental routing. No fabrication output."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
import time

from . import eda, pcb_api as api
from .projects import write_json

START = api.BOARD + """
if((await eda.pcb_PrimitiveLine.getAll()).length ||
   (await eda.pcb_PrimitivePour.getAll()).length)throw Error("PCB 已有走线或铺铜");
return await eda.pcb_Document.startAutoRouting(input.props);
"""
STATUS = api.BOARD + "return await eda.pcb_Document.getAutoJobStatus(input.job);"
CANCEL = api.BOARD + "return await eda.pcb_Document.cancelAutoJob(input.job);"
REBUILD = api.BOARD + "return (await eda.pcb_PrimitivePour.rebuildAllCopperRegions()).length;"
SAVE = api.BOARD + "return await eda.pcb_Document.save();"
COPPER = api.BOARD + """
const lines=(await eda.pcb_PrimitiveLine.getAll()).map(l=>({
 net:l.getState_Net(),layer:l.getState_Layer(),width:l.getState_LineWidth(),
 x:l.getState_StartX(),y:l.getState_StartY(),endX:l.getState_EndX(),endY:l.getState_EndY()}));
const vias=(await eda.pcb_PrimitiveVia.getAll()).map(v=>({
 id:v.getState_PrimitiveId(),net:v.getState_Net(),x:v.getState_X(),y:v.getState_Y(),
 hole:v.getState_HoleDiameter(),diameter:v.getState_Diameter()}));
const pours=(await eda.pcb_PrimitivePour.getAll()).map(p=>({
 id:p.getState_PrimitiveId(),net:p.getState_Net(),layer:p.getState_Layer()}));
const fills=(await eda.pcb_PrimitivePoured.getAll()).map(p=>({
 id:p.getState_PourPrimitiveId(),layer:p.getState_Layer()}));
return {lines,vias,pours,fills};
"""


def strategy(circuit, board, *, profile="baseline", focus=None):
    """Use reviewed blocks, never match nets by ESP32 variant or GPIO number."""
    if board.get("keepouts"):
        raise ValueError("当前禁布区仅限制器件，不能自动限制走线和铺铜，请保留初排")
    rails = circuit["sheet_input"]["rails"]
    grounds = [k for k,v in rails.items() if v == "Ground"]
    if len(grounds) != 1:
        raise ValueError("双层覆铜需要已审核的唯一地网络")
    ground = grounds[0]
    refs = defaultdict(set)
    for block in circuit.get("design_blocks", []):
        if block.get("status") == "required":
            refs[block["name"]].update(block["refs"])
    if refs["rf"] or refs["usb"]:
        raise ValueError("射频和 USB 需要专用阻抗、回流和差分约束，请保留初排")
    grouped = defaultdict(list)
    core = circuit["sheet_input"]["core"]
    for row in circuit["nets"]:
        name = row["name"]
        if not re.fullmatch(r"[A-Za-z0-9_+.-]+", name):
            raise ValueError("自动布线仅支持无通配符的简单网络名")
        if name in rails:
            if rails[name] == "Power":
                grouped["power"].append(name)
            continue
        members = {pin["ref"] for pin in row["endpoints"]} - {core}
        for key in ("clock","memory"):
            if members & refs[key]:
                grouped[key].append(name)
                break
    clocks = set(board.get("memory_clock",[]))
    top = set(board.get("top_signals",[]))
    signals = {n["name"] for n in circuit["nets"]} - set(rails)
    if not clocks <= set(grouped["memory"]):
        raise ValueError("存储器时钟必须属于当前设计的存储器网络")
    if not top <= signals - set(grouped["clock"]) - set(grouped["memory"]):
        raise ValueError("额外顶层网络须为未分组信号，不能重复指定时钟、电源或存储器网络")
    grouped["memory_clock"] = clocks
    grouped["top_signals"] = top
    grouped["memory"] = set(grouped["memory"]) - clocks
    power_options = dict(priority=80,widths=[16,12,8],decouple=True,neck=8,neckCost=10)
    if board.get("power_top"):
        power_options["layers"] = [1]
    classes = []
    for key, options in [
        ("clock",dict(priority=120,width=6,layers=[1])),
        ("memory_clock",dict(priority=115,width=6,layers=[1])),
        ("top_signals",dict(priority=110,width=6,layers=[1])),
        ("memory",dict(priority=100,width=6)),
        ("power",power_options)
    ]:
        if grouped[key]:
            classes.append(dict(name=key,nets=sorted(grouped[key]),**options))
    cfg = dict(layers=[dict(id=1,use="signal"),dict(id=2,use="signal",cost=3 if top else 1.3)],
               rules=dict(clearance=6,padClearance=6,width=6,edge=16,via=dict(d=24,h=12)),
               classes=classes,pours=[dict(layer=i,net=ground) for i in (1,2)],rounds=5)
    if focus:
        if focus not in {row["name"] for row in circuit["nets"]} or focus == ground:
            raise ValueError("单网调整目标不属于当前设计的非地网络")
        group = next((c for c in classes if focus in c["nets"]),None)
        if group is not None:
            group["nets"].remove(focus)
            if not group["nets"]:
                classes.remove(group)
        kind = "focus_power" if focus in grouped["power"] else "focus_signal"
        options = power_options if kind=="focus_power" else dict(width=6)
        classes.insert(0,dict(options,name=kind,nets=[focus],priority=112,layers=[1]))
    if profile == "source":
        cfg["layers"][1]["cost"] = 3
    elif profile == "return":
        cfg["layers"][1]["cost"] = 5
        power_options = next((c for c in classes if c["name"]=="power"),None)
        if power_options:
            power_options["viaCost"] = 120
    if ground != "GND":
        cfg["ground"] = dict(pattern=ground)
    return dict(optimization=2,existingPrimitiveMode="keep",engineConfig=cfg)


def audit(check, copper, ground):
    """Classify diagnostics without modifying the native project's mapping records."""
    vias = {v["id"]:v["net"] for v in copper["vias"]}
    issues = []
    for p in check.get("problems", []):
        if p["severity"] != "error":
            continue
        kind = "unresolved"
        if p["code"] == "SCHEMA_REQUIRED" and (p["type"],p.get("field")) in {
                ("PRIMITIVE","display"),("PREFERENCE","preferenceConfig")}:
            kind = "missing_setting"
        if p["code"] == "REF_DANGLING" and p["type"] == "PAD_NET":
            if vias.get(p.get("value")) == ground:
                kind = "ground_via_readback"
        issues.append(dict(kind=kind,id=p.get("id"),value=p.get("value")))
    if len(issues) != check.get("summary",{}).get("error"):
        raise ValueError("源文件诊断不完整")
    return issues


def run_job(call, props, out):
    write_json(out/"routing-settings.json",props)
    job = call(START,props=props)["jobId"]
    deadline = time.monotonic()+600
    while True:
        if time.monotonic() >= deadline:
            call(CANCEL,job=job)
            raise RuntimeError("自动布线超时，已请求取消，未保存")
        time.sleep(1)
        status = call(STATUS,job=job)
        write_json(out/"routing-job.json",status)
        if status.get("jobId") != job:
            raise RuntimeError("布线任务不一致")
        if status["state"] not in ("queued","running"):
            break
    if status["state"] != "completed" or status.get("partial"):
        raise RuntimeError("布线未完整提交，请查看 routing-job.json")
    if call(REBUILD) < 2:
        raise RuntimeError("未能重建双层铺铜")
    copper = call(COPPER)
    if not copper["lines"] or call(SAVE) is not True:
        raise RuntimeError("未确认走线或保存失败")
    return copper


def lengths(copper):
    summary = {}
    for line in copper["lines"]:
        row = summary.setdefault(line["net"],dict(mm=0,layers=set(),widths_mil=set(),vias=0))
        row["mm"] += math.hypot(line["x"]-line["endX"],line["y"]-line["endY"])*.0254
        row["layers"].add(line["layer"])
        row["widths_mil"].add(line["width"])
    for name,row in summary.items():
        row.update(mm=round(row["mm"],3),layers=sorted(row["layers"]),widths_mil=sorted(row["widths_mil"]),
                   vias=sum(v["net"] == name for v in copper["vias"]))
    return summary


def verify(props, copper, drc, ratlines):
    cfg = props["engineConfig"]
    ground = cfg["pours"][0]["net"]
    planes = {(p["id"],p["layer"]) for p in copper["pours"] if p["net"] == ground}
    fills = {(p["id"],p["layer"]) for p in copper["fills"]}
    stats = lengths(copper)
    clock = [n for c in cfg["classes"] if c["name"] in ("clock","memory_clock","top_signals")
             for n in c["nets"]]
    checks = dict(
        connected=ratlines == 0,
        drc=drc.get("state")=="passed" and drc.get("totalCount")==0
            and drc.get("failedItems")==0 and drc.get("violations")==[],
        ground_planes={layer for _,layer in planes}=={1,2} and planes <= fills,
        clock_top=all(n in stats and stats[n]["layers"]==[1] and not stats[n]["vias"] for n in clock),
        traces=bool(stats) and all(l["layer"] in (1,2) and l["net"] for l in copper["lines"]))
    return dict(routed=all(checks.values()),checks=checks,segments=len(copper["lines"]),
                vias=len(copper["vias"]),fills=len(fills),production_ready=False)


def generate(circuit, out, board, *, profile="baseline", focus=None):
    from . import pcb, board_preview, plane_review, preflight
    props = strategy(circuit,board,profile=profile,focus=focus)
    ground = props["engineConfig"]["pours"][0]["net"]
    before = pcb.generate(circuit,out,board,profile=profile)
    write_json(out/"before-routing.json",before)
    if before["drc"] not in ("failed","passed") or set(before["rules"]) - {"No Connection"}:
        raise ValueError("初排存在非连接类 DRC 问题或未完成检查，已停止布线")

    def read(name):
        return json.loads((out/(name+".json")).read_text(encoding="utf-8"))
    pid = read("created")["projectId"]
    netlist, plan = read("netlist"), read("placement")
    cli = eda.executable()
    disk = next((Path(before["manifest"]).parent/"pcb").glob("*.epcb2"))
    original = disk.read_bytes()
    with pcb.board_session(cli,pid) as call:
        pcb.check_result(board,netlist,plan,call(api.READ),call(api.CHECK)["outlines"])
        initial = call(COPPER)
        issues = audit(read("pcb-format"),initial,ground)
        if any(i["kind"]=="unresolved" for i in issues):
            raise ValueError("存在无法核实的源文件错误，停止布线")
        saved = run_job(call,props,out)
        for _ in range(40):
            if disk.exists() and disk.stat().st_size and disk.read_bytes()!=original:
                break
            time.sleep(.25)
        else:
            raise RuntimeError("未确认布线落盘")
    with pcb.board_session(cli,pid) as call:
        parts = call(api.READ)
        copper = call(COPPER)
        drc = call(api.DRC)
        info = call(api.CHECK)
        pcb.check_result(board,netlist,plan,parts,info["outlines"])
        write_json(out/"routed-pads.json",parts)
        write_json(out/"copper.json",copper)
        write_json(out/"route-drc.json",drc)
        write_json(out/"route-outline.json",info)
        try:
            regions = call(plane_review.REGIONS)
        except (ValueError,RuntimeError) as exc:
            regions = dict(error=str(exc))
        write_json(out/"ground-regions.json",regions)
    check = eda.call(cli,"format","validate","--file",str(disk))
    write_json(out/"route-format.json",check)
    after = audit(check,copper,ground)
    write_json(out/"format-audit.json",dict(before=issues,after=after))
    write_json(out/"net-lengths.json",lengths(copper))
    (out/"routing.svg").write_text(board_preview.traces(board,copper,parts),encoding="utf-8")
    result = verify(props,copper,drc,info.get("ratlines"))
    result["checks"]["persisted"] = all(len(saved[k])==len(copper[k]) for k in saved)
    via_nets = {v["id"]:v["net"] for v in copper["vias"]}
    result["checks"]["original_vias"] = all(via_nets.get(v["id"])==v["net"] and bool(v["net"])
                                              for v in initial["vias"])
    result["routed"] = all(result["checks"].values())
    write_json(out/"routing-checks.json",result["checks"])
    (out/"snapshot.epcb2").write_bytes(disk.read_bytes())
    review = preflight.archive(out,disk)
    return dict(result,preflight=review,manifest=before["manifest"],placement_verified=True,config=board,
                components=len(parts),pads=before["pads"],format_ok=check.get("ok") is True,
                format_summary=check["summary"],diagnostics=dict(Counter(i["kind"] for i in after)),
                ratlines=info.get("ratlines"),drc=drc["state"],violations=drc.get("totalCount"),
                rules=dict(Counter(i["errorType"] for i in drc["violations"])))
