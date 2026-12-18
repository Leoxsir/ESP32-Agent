"""Supplement a draft with verifiable manufacturer excerpts, without changing its baseline."""
import copy
import hashlib
import io
from decimal import Decimal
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


def yageo_specs(text, mpn):
    lines = [" ".join(x.split()) for x in text.replace("\u200b", "").splitlines()]
    if not lines or lines[0] != mpn:
        raise ValueError("国巨规格书首页型号不符")

    def field(pattern):
        found = [m[1] for line in lines if (m := re.fullmatch(pattern, line))]
        if len(found) != 1:
            raise ValueError("国巨规格字段缺失或重复")
        return found[0]

    return {"Size Code":field(r"Case Code \(EIA / mm\) (\d{4}) / \d{4}"),
            "Capacitance":field(r"Capacitance (\d+(?:\.\d+)? [unp]F)").replace(" ",""),
            "Tolerance":"±"+field(r"Tolerance (\d+(?:\.\d+)?%)"),
            "Rated Voltage":field(r"Voltage DC (\d+(?:\.\d+)?) VDC")+"V",
            "Temperature Characteristic":field(r"Temp\. Coefficient ([A-Z0-9]+)")}


def capacitance_pf(value):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([pnuμµ])F",value)
    if not match or not Decimal(match[1]):
        raise ValueError("电容值无效")
    return Decimal(match[1]) * {"p":1,"n":1000,"u":1000000,"μ":1000000,"µ":1000000}[match[2]]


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
        if key == "Capacitance" and capacitance_pf(value) == capacitance_pf(values[key]):
            continue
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
        samsung = row["Maker"] == "SAMSUNG(三星)" and re.fullmatch("CL[A-Z0-9]{13}", mpn)
        yageo = row["Maker"] == "YAGEO(国巨)" and re.fullmatch("CC[A-Z0-9]{15}", mpn)
        if not (samsung or yageo) or any(b["mpn"] != mpn for b in items):
            pending.append(dict(entry, reason="需原厂资料与型号核对"))
            continue
        try:
            if samsung:
                url = "https://product.samsungsem.com/mlcc/" + mpn[:-1] + ".do"
                raw = product_page(url)
                specs = samsung_specs(raw, mpn)
                title, locator = "Samsung MLCC ", "Package codes / Characteristics"
            else:
                from pypdf import PdfReader
                from pypdf.errors import PdfReadError
                url = "https://yageogroup.com/download/specsheet/" + mpn
                raw = catalog.download(url)
                try:
                    specs = yageo_specs(PdfReader(io.BytesIO(raw)).pages[0].extract_text(), mpn)
                except (PdfReadError, IndexError) as exc:
                    raise ValueError("国巨 PDF 首页不可读") from exc
                title, locator = "Yageo MLCC ", "PDF p. 1 / Specifications"
            for item in items:
                verify_specs(specs, item)
        except (OSError, ValueError) as exc:
            pending.append(dict(entry, reason=str(exc)[:140]))
            continue
        excerpt = mpn + "".join("\n"+k+" "+v for k,v in specs.items())
        record = catalog.register(root, "manufacturer", title+mpn, url, raw,
                                  [(locator, excerpt)], publisher_page=bool(samsung))[0]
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
