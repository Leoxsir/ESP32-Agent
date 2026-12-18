"""Supplement a draft with verifiable manufacturer excerpts, without changing its baseline."""
import copy
import hashlib
import re
import urllib.request
from collections import defaultdict
from html import unescape

from . import catalog
from .design_validation import validate_design
from .projects import write_json


def product_page(url):
    limit = 2 * 1024 * 1024
    with urllib.request.build_opener(catalog.NoRedirect).open(url, timeout=12) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("厂商网页过大")
    return raw


def samsung_specs(raw, mpn):
    html = raw.decode("utf-8")
    if not re.search(r"<li>\s*" + re.escape(mpn) + r"\s*</li>", html):
        raise ValueError("包装型号未命中")
    rows = re.findall(r'<th scope="row">([^<]+)</th>\s*<td>([^<]+)</td>', html)
    values = {}
    for field in ("Size Code", "Capacitance", "Tolerance", "Rated Voltage", "Temperature Characteristic"):
        found = {unescape(v).strip() for k,v in rows if k.strip() == field}
        if len(found) != 1:
            raise ValueError(field + " 缺失或冲突")
        values[field] = found.pop()
    return values


def verify_specs(specs, item):
    def normalize(v):
        return re.sub(r"(?<=\d)\.0+(?=[a-zA-Z])", "", v).replace("μ","u").replace("µ","u")
    ratings = dict(field.split(":", 1) for field in item["ratings"]["catalog"].split(";") if ":" in field)
    expected = {"Size Code":item["footprint"], "Capacitance":item["value"],
                "Tolerance":ratings.get("精度"), "Rated Voltage":ratings.get("额定电压"),
                "Temperature Characteristic":ratings.get("温度系数")}
    values = dict(specs)
    values["Size Code"] = values["Size Code"].split(" (")[0]
    values["Temperature Characteristic"] = values["Temperature Characteristic"].split("(")[0]
    values["Rated Voltage"] = values["Rated Voltage"].removesuffix("dc")
    for key, value in expected.items():
        if not value or normalize(value) != normalize(values[key]):
            raise ValueError(item["ref"]+" "+key+" 与目录不符")
    if normalize(ratings.get("容值","")) != normalize(item["value"]):
        raise ValueError(item["ref"]+" 标称值与目录不符")


def check_archive(projects, project, review):
    sources = {s["id"]:s for s in review["deliverable"]["sources"]}
    for item in review["added"]:
        source = sources[item["source"]]
        for path, digest in (("path","sha256"),("original","original_sha256")):
            file = projects.inside(project, source[path])
            if (file.parent != projects.path(project)/"sources" or not file.is_file()
                    or hashlib.sha256(file.read_bytes()).hexdigest() != source[digest]):
                raise ValueError("原厂网页或摘录有变，请重新核对资料")


def supplement(root, results, out):
    circuit = copy.deepcopy(results["circuit"]["deliverable"])
    manufacturers = {s["id"] for s in circuit["sources"] if s["kind"]=="manufacturer"}
    library = {x["LCSC"]:x for x in circuit["library"]}
    groups = defaultdict(list)
    for item in circuit["bom"]:
        if manufacturers.isdisjoint(item["source_ids"]):
            groups[item["lcsc"]].append(item)
    added, pending = [], []
    for code, items in groups.items():
        row = library[code]
        mpn = row["MPN"]
        entry = dict(lcsc=code, mpn=mpn, refs=[b["ref"] for b in items])
        if (row["Maker"] != "SAMSUNG(三星)" or not re.fullmatch("CL[A-Z0-9]{13}", mpn)
                or any(b["mpn"] != mpn for b in items)):
            pending.append(dict(entry, reason="需原厂资料与型号核对"))
            continue
        url = "https://product.samsungsem.com/mlcc/" + mpn[:-1] + ".do"
        try:
            raw = product_page(url)
            specs = samsung_specs(raw, mpn)
            for item in items:
                verify_specs(specs, item)
        except (OSError, ValueError) as exc:
            pending.append(dict(entry, reason=str(exc)[:140]))
            continue
        excerpt = mpn + "".join("\n"+k+" "+v for k,v in specs.items())
        record = catalog.register(root, "manufacturer", "Samsung MLCC "+mpn, url, raw,
                                  [("Package codes / Characteristics", excerpt)], publisher_page=True)[0]
        if record["sha256"] != hashlib.sha256(excerpt.encode()).hexdigest():
            raise ValueError("摘录与网页不一致")
        circuit["sources"].append(record)
        for item in items:
            item["source_ids"].append(record["id"])
        added.append(dict(entry, url=url, specs=specs, source=record["id"]))
    validation = validate_design(circuit, "circuit", root, results)
    summary = dict(added=added, pending=pending, missing_refs=sum(len(p["refs"]) for p in pending),
                   validation=validation, production_ready=False, human_reviewed=False)
    write_json(out/"supplemented.json", dict(deliverable=circuit, **summary))
    return summary
