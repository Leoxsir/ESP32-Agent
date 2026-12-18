"""Bounded PCB experiments. A recommended candidate never authorizes fabrication."""
import json
import math
from collections import Counter
from pathlib import Path
import shutil

from . import preflight, routing
from .design_validation import digest
from .projects import write_json

PROFILES = {"baseline":"原始策略", "source":"时钟串联器件优先", "return":"减少底层走线",
            "feedback":"缺口附近单网调整"}
WEIGHTS = dict(coverage=45, clock=25, power=15, vias=15)


def read(folder, name):
    return json.loads((folder/(name+".json")).read_text(encoding="utf-8"))


def identity(board, parts):
    # Library and primitive UUIDs are project-local. Compare physical and electrical data.
    items = sorted((p["ref"],p["code"],p["mpn"],p["foot"]["name"],
                    sorted((str(pin["number"]),pin["net"] or "",json.dumps(pin["shape"]))
                           for pin in p["pads"])) for p in parts)
    return digest([board,items])


def focus_net(folder):
    """Find a likely contributor to gaps, not proof of a discontinuous return."""
    report = preflight.recheck(folder,folder/"snapshot.epcb2")
    props = read(folder,"routing-settings")["engineConfig"]
    ground = props["pours"][0]["net"]
    lines = [l for l in read(folder,"copper")["lines"]
             if l["layer"]==2 and l["net"] and l["net"]!=ground]
    hits = Counter()
    for row in report["plane"]["nets"].values():
        for x,y in row["missing_mm"]:
            nearby = set()
            for l in lines:
                a,b = l["x"],l["y"]
                dx,dy = l["endX"]-a,l["endY"]-b
                u,v = x/.0254-a,y/.0254-b
                t = min(1,max(0,(u*dx+v*dy)/(dx*dx+dy*dy or 1)))
                if math.hypot(u-t*dx,v-t*dy)<=l["width"]/2+props["rules"]["clearance"]:
                    nearby.add(l["net"])
            hits.update(nearby)
    return min(hits,key=lambda n:(-hits[n],n)) if hits else None


def evaluate(folder):
    report = preflight.recheck(folder,folder/"snapshot.epcb2")
    checks = report["checks"]
    rows = report["plane"]["nets"]
    reject = [key for key,passed in checks.items()
              if not passed and key not in ("source_format","plane_samples")]
    if not rows or any(not r["samples"] for r in rows.values()):
        reject.append("missing_plane")
    if not checks["source_format"] and (not report["diagnostics"] or
            set(report["diagnostics"])-{"ground_via_readback","missing_setting"}):
        reject.append("unknown_format_error")
    lengths = report["networks"]
    critical = sum(lengths[n]["mm"] for n in rows if lengths.get(n))
    if not critical or any(not lengths.get(n) for n in rows):
        reject.append("missing_clock")
    copper = read(folder,"copper")
    worst = max((r["uncovered"]/r["samples"] for r in rows.values() if r["samples"]),default=1)
    settings = read(folder,"routing-settings")["engineConfig"]
    focus = [n for c in settings["classes"] if c["name"].startswith("focus_") for n in c["nets"]]
    return dict(focus=focus,profile=folder.name,label=PROFILES[folder.name],rejected=reject,
                design=identity(read(folder,"board"),read(folder,"routed-pads")),
                clocks=sorted(rows),blockers=report["blockers"],diagnostics=report["diagnostics"],
                ground_gaps={n:[r["uncovered"],r["samples"]] for n,r in rows.items()},
                coverage=round(1-worst,6),clock=round(critical,3),
                power=report["metrics"]["power_mil"]["minimum"],vias=len(copper["vias"]),
                ratlines=read(folder,"route-outline").get("ratlines"),
                violations=read(folder,"route-drc").get("totalCount"),score=None)


def rank(rows):
    good = [r for r in rows if not r["rejected"]]
    if len({(r["design"],tuple(r["clocks"])) for r in good}) > 1:
        raise ValueError("候选板框、约束、器件、焊盘网络或关键线不一致，不能比较")
    if len(good)<2:
        return None
    shortest = min(r["clock"] for r in good)
    fewest = min(r["vias"] for r in good)
    widest = max(r["power"] for r in good)
    for r in good:
        ratios = dict(coverage=r["coverage"],clock=shortest/r["clock"],
                      power=r["power"]/widest,vias=(1+fewest)/(1+r["vias"]))
        r["points"] = {k:round(WEIGHTS[k]*v,3) for k,v in ratios.items()}
        r["score"] = round(sum(r["points"].values()),3)
    # Never prefer a blocked candidate to one which clears all automatic checks.
    best = min(good,key=lambda r:(bool(r["blockers"]),-r["score"],-r["coverage"],
                                  r["clock"],r["vias"],list(PROFILES).index(r["profile"])))
    return best["profile"]


def compare(out):
    rows = []
    for name,label in PROFILES.items():
        folder = out/name
        try:
            rows.append(evaluate(folder))
        except (OSError,ValueError,KeyError,TypeError,ArithmeticError,IndexError) as exc:
            reason = "未完成" if (folder/"failed.json").exists() else "证据不可用"
            if (folder/"skipped.json").exists():
                reason = "未发现可单独调整的底层网络"
            rows.append(dict(profile=name,label=label,rejected=[reason],error=str(exc),score=None))
    winner = rank(rows)
    return dict(winner=winner,production_ready=False,weights=WEIGHTS,candidates=rows,
                ratlines=next((r["ratlines"] for r in rows if r["profile"]==winner),None))


def markdown(result):
    title = PROFILES.get(result["winner"],"有效候选不足，未推荐")
    lines = ["# PCB 方案比较 · 未放行","",f"优先复核方案为 **{title}**。","",
             "| 策略 | 飞线 | DRC 违规 | 最差时钟地铜覆盖 | 时钟总长 mm | 电源最窄 mil | 过孔 | 分数 |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in result["candidates"]:
        if "coverage" not in r:
            lines.append(f'| {r["label"]} | — | — | — | — | — | — | 未参评 |')
            continue
        score = r["score"] if r["score"] is not None else "未参评"
        lines.append(f'| {r["label"]} | {r["ratlines"]} | {r["violations"]} | {r["coverage"]:.2%} | '
                     f'{r["clock"]} | {r["power"]} | {r["vias"]} | {score} |')
    lines += ["","## 评分与限制","",
              "飞线、DRC、回读、几何初筛、关键线证据等硬性检查任一不通过则排除。至少两组可比较才推荐。"
              "无自动预审阻断项的候选优先。已识别的源文件诊断与地铜缺口允许用于实验比较，仍阻止生产。",
              "", "总分 100。最差单条时钟地铜覆盖比例占 45 分，最短时钟总长与本组总长之比占 25 分，"
              "电源最小宽度与各组最高值之比占 15 分，最少过孔数加一与本组过孔数加一之比占 15 分。"
              "仅在本轮入选的方案内比较。采样含端点，不能解释为连续覆盖长度或时序裕量。"]
    for r in result["candidates"]:
        lines += ["","## "+r["label"],""]
        if r.get("focus"):
            lines.append("本组单独限制到顶层的网络为 "+"、".join(r["focus"])+"。")
        if r["rejected"]:
            lines.append("排除原因为 "+"、".join(r["rejected"])+"。")
        if "ground_gaps" in r:
            lines.append("地铜未覆盖采样点为 "+"，".join(
                f"{n} {a}/{b}" for n,(a,b) in r["ground_gaps"].items())+"。")
            lines.append("预审待核对项为 "+("、".join(r["blockers"]) or "人工签核")+"。")
            lines.append(f'[查看预审报告]({r["profile"]}/preflight.md)')
    return "\n".join(lines)+"\n"


def generate(circuit,out,board):
    routing.strategy(circuit,board)
    for profile in PROFILES:
        folder = out/profile
        folder.mkdir(exist_ok=True)
        if (folder/"route-report.json").exists() or (folder/"created.json").exists():
            continue
        try:
            focus = None
            if profile == "feedback":
                focus = focus_net(out/"baseline")
                if not focus:
                    write_json(folder/"skipped.json",dict(reason="基准组未发现邻近的底层走线"))
                    continue
            report = routing.generate(circuit,folder,board,profile=profile,focus=focus)
            disk, = (Path(report["manifest"]).parent/"pcb").glob("*.epcb2")
            shutil.copyfile(disk,folder/"snapshot.epcb2")
            write_json(folder/"route-report.json",report)
        except (ValueError,RuntimeError,OSError) as exc:
            write_json(folder/"failed.json",dict(error=str(exc)))
    result = compare(out)
    (out/"comparison.md").write_text(markdown(result),encoding="utf-8")
    return result
