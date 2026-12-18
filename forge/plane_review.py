"""Sample ground fill under critical top-layer centerlines. Not an SI simulation."""
import math

from .pcb_api import BOARD
from .placement import validate_config

REGIONS = BOARD + """
const regions=[];
for(const p of await eda.pcb_PrimitivePoured.getAll()){
 if(p.getState_Layer()!==2)continue;
 const faces=[];
 for(const f of p.getState_PourFills()){
  if(f.fill)faces.push(f.path.getSourceStrictComplex());
 }
 regions.push({id:p.getState_PourPrimitiveId(),layer:2,faces});
}
return regions;
"""


def flatten(path):
    """Convert LCEDA L/ARC fill boundaries to chords, in native path units."""
    points = [(path[0],path[1])]
    i = 2
    while i < len(path):
        if path[i] == "L":
            i += 1
            while i < len(path) and isinstance(path[i],(int,float)):
                points.append((path[i],path[i+1]))
                i += 2
        elif path[i] == "ARC":
            x,y = points[-1]
            angle,u,v = path[i+1:i+4]
            if not 0 < abs(angle) < 360:
                raise ValueError("圆弧角度无效")
            theta = math.radians(angle)
            t = .5/math.tan(theta/2)
            cx,cy = (x+u)/2-(v-y)*t,(y+v)/2+(u-x)*t
            start = math.atan2(y-cy,x-cx)
            radius = math.hypot(x-cx,y-cy)
            steps = math.ceil(abs(angle)/5)
            for j in range(1,steps):
                a = start+theta*j/steps
                points.append((cx+radius*math.cos(a),cy+radius*math.sin(a)))
            points.append((u,v))
            i += 4
        else:
            raise ValueError("不支持的铺铜轮廓命令")
    if len(points)<3 or not all(math.isfinite(x) and math.isfinite(y) for x,y in points):
        raise ValueError("轮廓数据不完整")
    return points


def inside(ring,x,y):
    odd = False
    a,b = ring[-1]
    for u,v in ring:
        if (b>y)!=(v>y) and x < (u-a)*(y-b)/(v-b)+a:
            odd = not odd
        a,b = u,v
    return odd


def sample(board,copper,regions,ground,nets):
    ids = {p["id"] for p in copper["pours"] if p["net"]==ground and p["layer"]==2}
    faces = [[flatten(path) for path in face] for region in regions
             if region["layer"]==2 and region["id"] in ids for face in region["faces"]]
    if not faces or not all(faces):
        raise ValueError("底层地铜轮廓缺失")
    w,h = validate_config(board)
    xs,ys = zip(*(pt for rings in faces for ring in rings for pt in ring))
    # Client 4.1.128 exposes fill contours at 1/10 of primitive coordinates.
    scales = [s for s in (1,10) if all(0<=gap<=.06*dim for gap,dim in
              [(min(xs)*s,w),(w-max(xs)*s,w),(min(ys)*s,h),(h-max(ys)*s,h)])]
    if len(scales)!=1:
        raise ValueError("铺铜坐标与板框无法对齐")
    scale = scales[0]

    def covered(x,y):
        return any(sum(inside(r,x/scale,y/scale) for r in rings)%2 for rings in faces)

    # Independent registration check against actual non-ground holes.
    holes = [v for v in copper["vias"] if v["net"] and v["net"]!=ground]
    if not holes or any(covered(v["x"],v["y"]) for v in holes):
        raise ValueError("无法用非地过孔确认地铜坐标")
    rows = {}
    for name in nets:
        lines = [l for l in copper["lines"] if l["net"]==name]
        if not lines or any(l["layer"]!=1 for l in lines):
            raise ValueError("关键线缺失或不全在顶层")
        total = 0
        missing = []
        for line in lines:
            x,y = line["x"],line["y"]
            dx,dy = line["endX"]-x,line["endY"]-y
            count = max(1,math.ceil(math.hypot(dx,dy)/2))
            for j in range(count+1):
                a,b = x+dx*j/count,y+dy*j/count
                total += 1
                if not covered(a,b):
                    missing.append([round(a*.0254,3),round(b*.0254,3)])
        rows[name] = dict(samples=total,uncovered=len(missing),first_mm=missing[:1],missing_mm=missing)
    return dict(scale=scale,step_mil=2,registration_holes=len(holes),nets=rows)


def preview(board,copper,regions,ground,report):
    """Solid bottom ground, top critical traces and sampled gaps, viewed from above."""
    scale = report["scale"]
    w,h = validate_config(board)
    ids = {p["id"] for p in copper["pours"] if p["net"]==ground and p["layer"]==2}
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="1800" height="{round(1800*h/w)}">',
           f'<rect width="{w}" height="{h}" fill="#102434"/>',
           f'<g transform="translate(0 {h}) scale(1 -1)" stroke-linecap="round">']
    for region in regions:
        if region["layer"]!=2 or region["id"] not in ids:
            continue
        for face in region["faces"]:
            path = "".join("M"+" ".join(f"{x*scale:.3f},{y*scale:.3f}" for x,y in flatten(r))+"Z" for r in face)
            svg.append(f'<path d="{path}" fill="#1c756a" fill-rule="evenodd"/>')
    for line in copper["lines"]:
        if line["layer"]!=1:
            continue
        color = "#ffde76" if line["net"] in report["nets"] else "#8bbfb6"
        opacity = 1 if color=="#ffde76" else .27
        svg.append(f'<path d="M{line["x"]},{line["y"]} L{line["endX"]},{line["endY"]}" stroke="{color}" opacity="{opacity}" stroke-width="{line["width"]}"/>')
    for row in report["nets"].values():
        for x,y in row["missing_mm"]:
            svg.append(f'<circle cx="{x/.0254}" cy="{y/.0254}" r="5" fill="#ff6257"/>')
    return "\n".join(svg+["</g></svg>"])
