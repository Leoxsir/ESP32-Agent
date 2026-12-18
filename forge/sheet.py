"""Functional groups on a single EasyEDA sheet. Never infer electrical roles from names."""
from collections import defaultdict
import math
import re

TITLES = {
    "core": "主控芯片", "power": "供电与去耦", "clock": "时钟",
    "memory": "存储器", "debug": "下载与调试", "reset_boot": "复位与启动",
    "sensors": "传感器", "interfaces_protection": "接口与保护",
    "rf": "射频", "usb": "USB", "other": "其他器件",
}


def reviewed(circuit, approved):
    rails = {}
    for pin in approved["pins"]:
        kind = {"supply": "Power", "ground": "Ground"}.get(pin.get("role"))
        net = pin.get("net")
        if kind and net and rails.setdefault(net, kind) != kind:
            raise ValueError(f"{net} 同时被声明为电源和地")
    return dict(circuit, sheet_input=dict(core=approved["mcu"]["ref"], rails=rails))


def caption(item):
    # Native symbols already display designator and value. Add complementary ratings only.
    ratings = item.get("ratings")
    if isinstance(ratings, dict):
        fields = [str(ratings[k]) for k in ("voltage", "tolerance", "power", "dielectric") if ratings.get(k)]
    elif isinstance(ratings, str):
        fields = re.findall(r"(?:^|;)(?:额定电压|精度|温度系数|功率|额定电流|常温频差|负载电容|存储容量):([^;]+)", ratings)
    else:
        fields = []
    text = "  ".join(v for v in fields if v.strip() not in ("", "-"))
    if not text or len(text) > 20:
        text = item.get("footprint", "")
    return text if isinstance(text, str) and len(text) <= 20 and text.isprintable() else ""


def group_parts(circuit, boxes, compact=False):
    groups = defaultdict(list)
    blocks = [b for b in circuit.get("design_blocks", []) if b.get("status") == "required"]
    bom = {b["ref"]: b for b in circuit["bom"]}
    for _, _, _, part in boxes:
        ref = part["ref"]
        nets = {p["net"] for p in part["pins"] if p["net"]}
        candidates = [b for b in blocks if ref in b["refs"]]
        if ref == circuit["sheet_input"]["core"]:
            group = "core"
        elif candidates:
            # Prefer the most specific block over a generic supply association.
            best = max(candidates, key=lambda b: (b["name"] != "power", len(nets.intersection(b["nets"])), b["name"]))
            group = best["name"] if best["name"] in TITLES else "other"
        else:
            group = "other"
        box = part["bbox"]
        width = box["maxX"] - box["minX"]
        height = box["maxY"] - box["minY"]
        edges = part.get("edges", {})
        small = (len(part["pins"]) == 2 and width <= (60 if compact else 50) and height <= 22
                 and part.get("inline", False) and set(edges.values()) == {"left", "right"} and part["lead"] <= (60 if compact else 50))
        if not small:
            longest = max((len(n) for n in nets), default=0)
            if not compact and longest > 5 and not part.get("vertical", True):
                part = dict(part, lead=max(part["lead"], 10 + longest*10))
        groups[group].append(dict(part, group=group, caption=caption(bom[ref]), small=small))
    return groups


def rows(parts, width, rails, compact=False):
    """Stack equal two-pin networks along a column to allow shared power rails."""
    pitch = 45 if compact else 60
    result = []
    small = []
    for p in sorted(parts, key=lambda p: (-len(p["pins"]), p["ref"])):
        if p["small"]:
            small.append(p)
            continue
        box = p["bbox"]
        lead = p["lead"]
        if box["maxX"]-box["minX"] + 2*lead > width-25:
            return None
        h = box["maxY"]-box["minY"] + (2*lead if p.get("vertical", True) else 0)
        result.append((math.ceil(h/10)*10+(20 if compact else 40), [p]))
    small.sort(key=lambda p: (sorted(pin["net"] or "" for pin in p["pins"]), p["ref"]))
    # Adjacent signal pairs, e.g. an EN pull-up and its timing capacitor.
    if width >= 330:
        for left in list(small):
            if left not in small:
                continue
            net = next(pin["net"] for pin in left["pins"] if left["edges"][pin["number"]] == "right")
            if not net or net in rails:
                continue
            right = next((p for p in small if p is not left and any(
                pin["net"] == net and p["edges"][pin["number"]] == "left" for pin in p["pins"])), None)
            if right:
                small.remove(left)
                small.remove(right)
                result.append((pitch, [left, right]))
    if small:
        count = min(len(small), width//165)
        size = math.ceil(len(small)/count)
        for i in range(size):
            result.append((pitch, small[i::size]))
    return result


def snap(value):
    return round(value/5)*5


def arrange(groups, count, rails, compact=False):
    width = 1050//count
    stacks = [[] for _ in range(count)]
    heights = [0]*count
    bundles = []
    for key, parts in groups.items():
        lines = rows(parts, width, rails, compact)
        if not lines:
            return None
        bundles.append((sum(h for h, _ in lines)+(35 if compact else 45), key, lines))
    limit = 710 if compact else 700
    bundles.sort(key=lambda x: (-x[0], x[1]))

    def fit(index):
        if index == len(bundles):
            return True
        height = bundles[index][0]
        seen = set()
        for col in sorted(range(count), key=heights.__getitem__):
            if heights[col] in seen or heights[col]+height > limit:
                continue
            seen.add(heights[col])
            stacks[col].append(bundles[index])
            heights[col] += height
            if fit(index+1):
                return True
            heights[col] -= height
            stacks[col].pop()
        return False

    if sum(h for h, _, _ in bundles) > count*limit or not fit(0):
        return None
    parts, frames = [], []
    for col, stack in enumerate(stacks):
        if not stack:
            continue
        left, top = 60+col*width, 765 if compact else 760
        extra = min(50, (limit-heights[col])//(5*len(stack))*5)
        for h, key, lines in stack:
            h += extra
            frames.append(dict(group=key, title=f"{len(frames)+1:02d}    {TITLES[key]}", x=left+5, y=top-h+5, width=width-10, height=h-10))
            y = top-30-snap(extra/2)
            for height, items in lines:
                for j, p in enumerate(items):
                    box, anchor = p["bbox"], p.get("anchor", {"x": 0, "y": 0})
                    cx = snap(left+(j+.5)*width/len(items))
                    cy = snap(y-height/2)
                    x = snap(cx-(box["minX"]+box["maxX"])/2+anchor["x"])-anchor["x"]
                    py = cy if p["small"] else snap(cy-(box["minY"]+box["maxY"])/2+anchor["y"])-anchor["y"]
                    parts.append(dict(p, x=x, y=py, cx=cx, cy=cy))
                y -= height
            top -= h
    return parts, frames


def decorate(parts, frames, rails):
    """The editor resolves the actual endpoints; never bridge across a group boundary."""
    flags, links, labels = [], [], []
    columns = defaultdict(list)
    pairs = defaultdict(list)
    traces = []
    for part in parts:
        box = part["bbox"]
        if part["caption"]:
            labels.append(dict(text=part["caption"], x=part["cx"]-min(55,len(part["caption"])*3),
                               y=part["y"]+math.ceil(box["maxY"])+14))
        if not part["small"]:
            continue
        for pin in part["pins"]:
            side = part["edges"][pin["number"]]
            pin["endX"] = part["cx"] + (-60 if side == "left" else 60)
            if pin["net"] and pin["net"] not in rails:
                pairs[part["group"], part["cy"], pin["net"]].append((part["cx"], side, pin))
            columns[part["group"], pin["endX"]].append((part, pin))
    for (_, y, net), ends in pairs.items():
        if len(ends) == 2:
            (x1, side1, p1), (x2, side2, p2) = sorted(ends, key=lambda v: v[0])
            if side1 == "right" and side2 == "left" and 0 < x2-x1 <= 210:
                p1["trace"] = p2["trace"] = len(traces)
                traces.append(dict(net=net, y=y))
    for (_, x), column in columns.items():
        previous = None
        for part, pin in sorted(column, key=lambda pair: -pair[0]["cy"]):
            net = pin["net"]
            if net not in rails:
                previous = None
                continue
            y = part["cy"]
            pin["railY"] = y
            if previous and previous["net"] == net and previous["last"]-y in (45, 60):
                links.append(dict(line=[x, previous["last"], x, y], net=net, bus=len(flags)-1))
                previous["last"] = y
                if rails[net] == "Ground":
                    previous["flag"]["y"] = y
            else:
                flag = dict(x=x, y=y, type=rails[net], net=net)
                flags.append(flag)
                previous = dict(net=net, last=y, flag=flag)
            pin["bus"] = len(flags)-1
    return dict(frames=frames, labels=labels, flags=flags, links=links, traces=traces)


def layout(circuit, boxes):
    if not circuit.get("sheet_input"):
        return None
    groups = group_parts(circuit, boxes)
    for count in (3, 2, 1):
        result = arrange(groups, count, circuit["sheet_input"]["rails"])
        if result:
            parts, frames = result
            return parts, decorate(parts, frames, circuit["sheet_input"]["rails"])
    rails = circuit["sheet_input"]["rails"]
    result = arrange(group_parts(circuit, boxes, compact=True), 3, rails, compact=True)
    if result:
        parts, frames = result
        return parts, decorate(parts, frames, rails)
    return None
