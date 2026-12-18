"""Conservative top-side placement. All coordinates and lengths here are mil."""
import math
import re
from collections import Counter, defaultdict

MM = 1000/25.4


def validate_config(config):
    if not isinstance(config, dict) or set(config) - {"width_mm", "height_mm", "fixed", "keepouts", "near", "memory_clock", "top_signals", "power_top"}:
        raise ValueError("板框参数无效")
    if type(config.get("power_top",False)) is not bool:
        raise ValueError("power_top 必须为布尔值")
    for key in ("memory_clock","top_signals"):
        nets = config.get(key,[])
        if (not isinstance(nets,list) or not all(isinstance(n,str) and n for n in nets)
                or len(set(nets))!=len(nets)):
            raise ValueError(key+" 必须是不重复的网络名数组")
    def number(n):
        return type(n) in (int, float) and math.isfinite(n) and 0 <= n <= 500
    w, h = config.get("width_mm"), config.get("height_mm")
    if not all(number(n) and n > 0 for n in (w, h)):
        raise ValueError("板宽与板高须为 0 至 500 mm 的正数")
    fixed, keepouts, near = (config.get(k, default) for k, default in
                             (("fixed", {}), ("keepouts", []), ("near", {})))
    if not isinstance(fixed, dict) or not isinstance(keepouts, list) or not isinstance(near, dict):
        raise ValueError("固定位置、禁布区或就近约束格式不正确")
    for pos in fixed.values():
        if not isinstance(pos, list) or len(pos) != 2 or not all(map(number, pos)):
            raise ValueError("固定位置须为 [x,y] 毫米坐标")
    for rect in keepouts:
        if not isinstance(rect, list) or len(rect) != 4 or not all(map(number, rect)):
            raise ValueError("禁布区须为 [x,y,宽,高] 毫米坐标")
        x,y,a,b = rect
        if not a or not b or x+a > w or y+b > h:
            raise ValueError("禁布区为空或超过板框")
    for target in near.values():
        if not isinstance(target, list) or len(target) != 2 or not all(isinstance(v,str) and v for v in target):
            raise ValueError("就近目标须为 [位号,脚号] 字符串")
    return round(w*MM, 3), round(h*MM, 3)


def verify_parts(netlist, parts):
    source = list(netlist["components"].values())
    expected = {item["props"]["Designator"]: item for item in source}
    refs = {p["ref"] for p in parts}
    if not source or len(parts) != len(refs) or len(source) != len(expected) or refs != set(expected):
        raise ValueError("PCB 与原理图位号集合不一致或存在重复位号")
    for p in parts:
        ref = p["ref"]
        item = expected[ref]
        props = item["props"]
        if (not p.get("foot") or not p["foot"].get("uuid") or p["foot"]["uuid"] != props["Footprint"]
                or p.get("mpn") != props["Manufacturer Part"] or p.get("code") != props["Supplier Part"]):
            raise ValueError(f"{ref} 型号、C 编号或工程封装 UUID 不一致")
        def endpoints(pins):
            return Counter((str(pin["number"]), pin["net"] or "") for pin in pins)
        if not p["pads"] or endpoints(p["pads"]) != endpoints(item["pinInfoMap"].values()):
            raise ValueError(f"{ref} 焊盘编号、数量或网络与原理图不符（含 NC、EP）")
        if p.get("layer") != 1 or p.get("rotation") not in (0,180) or p.get("locked") is not False:
            raise ValueError(f"{ref} 不属于未锁定、未旋转的顶层器件")
    return sum(len(p["pads"]) for p in parts)


def limits(p, geometry):
    g = geometry.get(p["foot"]["uuid"])
    if not g or not g.get("fullBBox") or g.get("uuid") != p["foot"]["uuid"]:
        raise ValueError(p["ref"]+" 无法获取工程库封装边界")
    boxes = [g[k] for k in ("fullBBox","courtyardBBox","bodyBBox") if g.get(k)]
    x = max(abs(b[k]) for b in boxes for k in ("minX","maxX"))
    y = max(abs(b[k]) for b in boxes for k in ("minY","maxY"))
    if not all(math.isfinite(v) and v > 0 for v in (x,y)):
        raise ValueError("无效封装尺寸")
    return math.ceil(x), math.ceil(y)


def inside(config, plan):
    w,h = validate_config(config)
    occupied = [(x*MM,y*MM,(x+a)*MM,(y+b)*MM) for x,y,a,b in config.get("keepouts", [])]
    for p in plan:
        x,y,a,b = (p[k] for k in ("x","y","rx","ry"))
        if not (a+30 <= x <= w-a-30 and b+30 <= y <= h-b-30):
            raise ValueError(p["ref"]+" 超出板边预留范围")
        if any(x+a+16 > l and x-a-16 < r and y+b+16 > bottom and y-b-16 < top
               for l,bottom,r,top in occupied):
            raise ValueError(p["ref"]+" 与其他器件或禁布区冲突")
        occupied.append((x-a,y-b,x+a,y+b))


def place(parts, geometry, layout, sheet_input, config, *, profile="baseline"):
    w,h = validate_config(config)
    by_ref = {p["ref"]:p for p in parts}
    groups = {p["ref"]:p.get("group","other") for p in layout}
    core = sheet_input["core"]
    grounds = {k for k,v in sheet_input["rails"].items() if v=="Ground"}
    supplies = {k for k,v in sheet_input["rails"].items() if v=="Power"}
    fixed, near = config.get("fixed", {}), config.get("near", {})
    if not ({core}|set(fixed)|set(near)|{t[0] for t in near.values()}) <= set(by_ref):
        raise ValueError("固定位置或就近约束含未知位号")
    if set(fixed) & set(near):
        raise ValueError("同一器件不能同时指定固定和就近约束")
    dims = {ref:limits(p,geometry) for ref,p in by_ref.items()}
    def priority(ref):
        p = by_ref[ref]
        group = groups.get(ref)
        if ref in fixed: return 0
        if ref == core: return 1
        if re.match(r"^(J|CN|P)\d",ref): return 2
        if profile in ("source","return") and (len(p["pads"]) == 2 and
                any(pad["net"] in config.get("memory_clock",[]) for pad in p["pads"])):
            # Place series elements before the memory IC or just after its package.
            return 2.5 if profile == "source" else 3.5
        if ref in near: return 3
        if group == "clock": return 4
        if group == "rf": return 5
        if len(p["pads"]) > 2: return 6
        if ref.startswith("C"): return 7
        return 8
    result, placed = [], {}
    targets = defaultdict(list)
    assigned = Counter()
    pending = sorted(by_ref, key=lambda r:(priority(r), -len(by_ref[r]["pads"]), r))
    obstacles = [(x*MM,y*MM,(x+a)*MM,(y+b)*MM) for x,y,a,b in config.get("keepouts", [])]
    while pending:
        ref = next((r for r in pending if r not in near or near[r][0] in placed), None)
        if not ref:
            raise ValueError("就近约束循环引用")
        pending.remove(ref)
        p = by_ref[ref]
        a,b = dims[ref]
        options = []
        for pad in p["pads"]:
            net = pad["net"]
            if not net or net in grounds:
                continue
            for parent,number,px,py in targets[net]:
                if ref in near and near[ref] != [parent,number]:
                    continue
                if ref not in near and priority(ref) in (4,5,6,8) and net in supplies:
                    continue
                dx,dy = pad["x"]-p["x"],pad["y"]-p["y"]
                options.append((parent,number,px-dx,py-dy,net,0))
                if ref not in fixed and len(p["pads"]) == 2 and re.fullmatch(r"[RCL][0-9]+", ref):
                    options.append((parent,number,px+dx,py+dy,net,180))
        if ref in near and not options:
            raise ValueError(f"{ref} 没有与就近目标相同的非地网络")
        tx,ty = w/2,h/2
        if ref == core and ref not in near:
            options = []
        if priority(ref) == 2 and ref not in near:
            ty = b+45
            options = []
        if ref in fixed:
            candidates = [tuple(v*MM for v in fixed[ref])]
        else:
            step = max(10, math.ceil(max(w,h)/180))
            candidates = ((x,y) for x in range(a+32,int(w-a-30),step)
                          for y in range(b+32,int(h-b-30),step))
        best = None
        for x,y in candidates:
            if any(x+a+18>l and x-a-18<r and y+b+18>bot and y-b-18<top
                   for l,bot,r,top in obstacles):
                continue
            distance = math.hypot(x-tx,y-ty)
            target = None
            if options:
                def cost(t):
                    parent,num,u,v,net,rotation = t
                    penalty = 0
                    if ref.startswith("C") and net in supplies and ref not in near:
                        penalty = assigned[parent,num]*160 + (0 if parent.startswith("U") else 500)
                    return math.hypot(x-u,y-v)+penalty
                target = min(options,key=cost)
                distance = cost(target) + .03*distance
            if best is None or distance < best[0]:
                best = distance,x,y,target
        if not best:
            raise ValueError(f"{ref} 无可用位置，请调整尺寸或约束")
        _,x,y,t = best
        row = dict(ref=ref,rotation=t[-1] if t else 0,x=round(x,3),y=round(y,3),rx=a,ry=b,group=groups.get(ref,"other"))
        if t:
            parent,num,u,v,net,rotation = t
            row.update(target=[parent,num],net=net,pad_distance_mm=round(math.hypot(x-u,y-v)/MM,3))
            if ref.startswith("C"):
                assigned[parent,num]+=1
        result.append(row)
        placed[ref] = row
        obstacles.append((x-a,y-b,x+a,y+b))
        sign = -1 if row["rotation"] else 1
        for pad in p["pads"]:
            targets[pad["net"]].append((ref,str(pad["number"]),x+sign*(pad["x"]-p["x"]),y+sign*(pad["y"]-p["y"])))
    inside(config,result)
    return result
