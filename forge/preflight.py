"""Review a routing snapshot, keeping native DRC and release eligibility independent."""
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path

from . import pcb, plane_review, routing
from .placement import validate_config
from .projects import write_json

# Screening targets only. They are not a fabricator's process specification.
TARGETS = dict(trace_mil=5, power_mil=8, hole_mil=10, ring_mil=5, edge_mil=10)


def screen(board, copper, power):
    w,h = validate_config(board)
    values = {key:[] for key in TARGETS}
    for l in copper["lines"]:
        width = l["width"]
        values["trace_mil"].append(width)
        if l["net"] in power:
            values["power_mil"].append(width)
        for x,y in ((l["x"],l["y"]),(l["endX"],l["endY"])):
            values["edge_mil"].append(min(x,y,w-x,h-y)-width/2)
    for v in copper["vias"]:
        x,y = v["x"],v["y"]
        values["edge_mil"].append(min(x,y,w-x,h-y)-v["diameter"]/2)
        values["hole_mil"].append(v["hole"])
        values["ring_mil"].append((v["diameter"]-v["hole"])/2)
    result = {}
    for k,threshold in TARGETS.items():
        data = values[k]
        if not all(math.isfinite(v) for v in data):
            raise ValueError("几何测量值无效")
        result[k] = dict(minimum=round(min(data),4) if data else None,target=threshold,
                         passed=bool(data) and min(data)>=threshold)
    return result


def review(out):
    hashes = {}
    def read(name):
        data = (out/(name+".json")).read_bytes()
        hashes[name] = sha256(data).hexdigest()
        return json.loads(data)

    board, copper, props = read("board"),read("copper"),read("routing-settings")
    outline, drc, fmt = read("route-outline"),read("route-drc"),read("route-format")
    parts = read("routed-pads")
    pcb.check_result(board,read("netlist"),read("placement"),parts,outline["outlines"])
    cfg = props["engineConfig"]
    groups = {c["name"]:c["nets"] for c in cfg["classes"]}
    ground = cfg["pours"][0]["net"]
    clocks = groups.get("clock",[])+groups.get("memory_clock",[])
    power = groups.get("power",[])+groups.get("focus_power",[])
    metrics = screen(board,copper,power)
    stats = routing.lengths(copper)
    checks = routing.verify(props,copper,drc,outline.get("ratlines"))["checks"]
    previous = read("routing-checks")
    for name in ("persisted","original_vias"):
        checks[name] = previous.get(name) is True
    focused = groups.get("focus_power",[])+groups.get("focus_signal",[])
    if focused:
        checks["focused_top"] = all(n in stats and stats[n]["layers"]==[1] and not stats[n]["vias"]
                                     for n in focused)
    checks["source_format"] = fmt.get("ok") is True and fmt["summary"].get("error")==0
    checks["dfm_screen"] = all(row["passed"] for row in metrics.values())
    checks["power_evidence"] = bool(power) and all(n in stats for n in power)
    if board.get("power_top"):
        checks["power_top"] = bool(power) and all(
            n in stats and stats[n]["layers"]==[1] and not stats[n]["vias"] for n in power)
    checks["memory_clock_declared"] = not groups.get("memory") or bool(groups.get("memory_clock"))
    checks["critical_top"] = bool(clocks) and all(
        n in stats and stats[n]["layers"]==[1] and not stats[n]["vias"] for n in clocks)
    raw = read("ground-regions")
    try:
        if not isinstance(raw,list):
            raise ValueError("未取得底层覆铜数据")
        plane = plane_review.sample(board,copper,raw,ground,clocks)
    except (ValueError,KeyError,IndexError,TypeError,ArithmeticError) as exc:
        plane = dict(error=str(exc),nets={})
    checks["plane_samples"] = bool(plane["nets"]) and all(
        r["uncovered"]==0 for r in plane["nets"].values())
    audit = routing.audit(fmt,copper,ground)
    return dict(production_ready=False,checks=checks,evidence_sha256=hashes,
                blockers=[k for k,v in checks.items() if not v],
                diagnostics=dict(Counter(i["kind"] for i in audit)),metrics=metrics,plane=plane,
                networks={n:stats.get(n) for n in clocks+power},
                manual=["确认工厂叠层、孔径、阻焊、铜厚和装配公差",
                        "核对峰值电流、压降、温升与去耦回路",
                        "复核晶振负载、时钟时序、阻抗与回流连续性",
                        "复核封装、接口方向、机械配合及样机验证结果"])


def markdown(report):
    names = dict(trace_mil="走线",power_mil="电源线",hole_mil="过孔孔径",
                 ring_mil="过孔环宽",edge_mil="线和过孔距板边")
    lines = ["# PCB 生产前预审 · 未放行","",
             "自动检查未通过项 " + ("、".join(report["blockers"]) or "无，仍需人工评审"),
             "", "## 几何初筛", "", "单位为 mil，阈值是实验目标，须对照板厂工艺重新确认。","",
             "| 项目 | 最小实测 | 目标下限 |","|---|---:|---:|"]
    for k,v in report["metrics"].items():
        lines.append(f'| {names[k]} | {v["minimum"] if v["minimum"] is not None else "未测"} | {v["target"]} |')
    lines += ["","## 关键网络与底层地铜","",
              "沿顶层时钟线中心每隔最多 2 mil 取样。缺口坐标以板框左下角为原点，单位 mm。"
              "未计入独立地线和热焊盘辐条。覆盖率不能证明回流连续，也不代表电气仿真结果。","",
              "| 网络 | 总长 mm | 过孔 | 缺口点 / 采样点 | 首个缺口 mm |","|---|---:|---:|---:|---|"]
    for n,s in report["networks"].items():
        p = report["plane"]["nets"].get(n)
        ratio = f'{p["uncovered"]} / {p["samples"]}' if p else "未测"
        pos = p["first_mm"][0] if p and p["first_mm"] else "—"
        if s:
            lines.append(f'| {n} | {s["mm"]} | {s["vias"]} | {ratio} | {pos} |')
        else:
            lines.append(f'| {n} | 无走线数据 | — | — | — |')
    if "error" in report["plane"]:
        lines += ["", "地铜检查未完成，"+report["plane"]["error"]]
    lines += ["","## 源文件诊断","",json.dumps(report["diagnostics"],ensure_ascii=False),
              "", "以 route-format.json 为准。过孔读回接地不会消除静态格式错误。",
              "", "## 待人工复核",""]+["- [ ] "+s for s in report["manual"]]
    return "\n".join(lines)+"\n"


def archive(out, disk):
    result = review(out)
    result["pcb_sha256"] = sha256(disk.read_bytes()).hexdigest()
    if result["plane"]["nets"]:
        def load(name):
            return json.loads((out/(name+".json")).read_text(encoding="utf-8"))
        ground = load("routing-settings")["engineConfig"]["pours"][0]["net"]
        svg = plane_review.preview(load("board"),load("copper"),load("ground-regions"),ground,result["plane"])
        (out/"return-path.svg").write_text(svg,encoding="utf-8")
    write_json(out/"preflight.json",result)
    (out/"preflight.md").write_text(markdown(result),encoding="utf-8")
    return result


def recheck(out, disk):
    """Offline only. Compare a supplied board with the archived review."""
    saved = json.loads((out/"preflight.json").read_text(encoding="utf-8"))
    result = review(out)
    result["pcb_sha256"] = sha256(disk.read_bytes()).hexdigest()
    if result != saved:
        raise ValueError("PCB 或预审结果已变化，请重新在嘉立创完成回读与检查")
    return result
