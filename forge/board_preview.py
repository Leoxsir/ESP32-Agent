"""Scale drawing from the reopened PCB. No routing is implied by this view."""
from html import escape
from .placement import MM, validate_config

COLORS = {"core":"#34548c","memory":"#734c93","clock":"#a95132","power":"#177261",
          "debug":"#256581","reset_boot":"#935d1d","rf":"#953e54","usb":"#4c6480"}


def render(config, plan, parts):
    w,h = validate_config(config)
    placed = {p["ref"]:p for p in plan}
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-20 -20 {w+40} {h+40}" width="1600" height="{round(1600*(h+40)/(w+40))}">',
             f'<rect width="{w}" height="{h}" fill="#102931" stroke="#9ecbc0" stroke-width="6"/>']
    for x,y,a,b in config.get("keepouts",[]):
        lines.append(f'<rect x="{x*MM}" y="{h-(y+b)*MM}" width="{a*MM}" height="{b*MM}" fill="#923e4c"/>')
    for p in parts:
        ref = p["ref"]
        row = placed[ref]
        x,y,a,b = p["x"],h-p["y"],row["rx"],row["ry"]
        color = COLORS.get(row["group"],"#415662")
        lines.append(f'<g><title>{escape(ref)} · {escape(p["mpn"])}</title>')
        lines.append(f'<rect x="{x-a}" y="{y-b}" width="{2*a}" height="{2*b}" rx="6" fill="{color}" stroke="#9fbabb" stroke-width="2"/>')
        for pin in p["pads"]:
            shape=pin["shape"]
            px,py=pin["x"],h-pin["y"]
            width,height = (shape[1:3] if len(shape)>=3 and all(isinstance(n,(int,float)) for n in shape[1:3]) else (10,10))
            lines.append(f'<rect x="{px-width/2}" y="{py-height/2}" width="{width}" height="{height}" rx="2" fill="#f5ce7d" transform="rotate({-pin["angle"]} {px} {py})"/>')
        size=min(25, 2*a/(.75*len(ref)),b)
        lines.append(f'<text x="{x}" y="{y+size*.33}" text-anchor="middle" font-family="Helvetica,sans-serif" font-weight="bold" font-size="{size}" fill="white" stroke="#102931" stroke-width="5" paint-order="stroke">{escape(ref)}</text></g>')
    return "\n".join(lines+["</svg>"])


def traces(config, copper, parts):
    """Top view, both routing layers. Omit pours so tracks remain visible."""
    w,h = validate_config(config)
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="1800" height="{round(1800*h/w)}">',
             f'<rect width="{w}" height="{h}" fill="#0a2330"/>',
             f'<g transform="translate(0 {h}) scale(1 -1)" stroke-linecap="round">']
    for layer,color in ((2,"#4ab7fd"),(1,"#f67961")):
        for s in copper["lines"]:
            if s["layer"] == layer:
                lines.append(f'<path d="M{s["x"]} {s["y"]} L{s["endX"]} {s["endY"]}" '
                             f'stroke="{color}" stroke-width="{s["width"]}"><title>{escape(s["net"])}</title></path>')
    for p in parts:
        for pad in p["pads"]:
            x,y = pad["x"],pad["y"]
            shape = pad["shape"]
            a,b = shape[1:3] if len(shape)>=3 and all(isinstance(v,(float,int)) for v in shape[1:3]) else (10,10)
            radius = min(a,b)/2 if shape[0] in ("ELLIPSE","OVAL") else 1
            lines.append(f'<rect x="{x-a/2}" y="{y-b/2}" width="{a}" height="{b}" rx="{radius}" '
                         f'transform="rotate({pad["angle"]} {x} {y})" fill="#f5cf84">'
                         f'<title>{escape(p["ref"])} · {escape(str(pad["number"]))} {escape(pad["net"] or "")}</title></rect>')
    for via in copper["vias"]:
        x,y=via["x"],via["y"]
        lines.append(f'<circle cx="{x}" cy="{y}" r="{via["diameter"]/2}" fill="#ade3d5"/>')
        lines.append(f'<circle cx="{x}" cy="{y}" r="{via["hole"]/2}" fill="#0a2330"/>')
    return "\n".join(lines+["</g></svg>"])
