"""Import an environment C1 engineering draft without issuing any review decisions."""
import hashlib
import io
import json
import re
import uuid

from . import catalog
from .chat import ChatSession
from .design_validation import circuit_trial_errors, digest, validate_design
from .projects import Projects
from .store import now

WORKFLOW = "environment-c1-test"
HOLDS = [
    "逐料核对原厂规格、晶体起振裕量和封装方向",
    "核对 USB 插入浪涌、允许电流、稳压负载与温升",
    "复核射频端、板厂层叠、差分阻抗及 EDA 回读和 ERC/DRC",
]


def snapshots(projects, project):
    base = projects.path(project)
    def read(name):
        path = projects.inside(project, "artifacts/environment-" + name)
        if not path.is_file():
            raise ValueError("缺少本项目的环境监测快照 environment-" + name)
        return path.read_bytes()

    raw = read("C1/circuit.json")
    circuit = json.loads(raw)
    binding = circuit["b1_sha256"]
    if not re.fullmatch("[0-9a-f]{64}", binding):
        raise ValueError("B1 摘要无效")
    prior = read("B1/" + binding[:16] + ".json")
    if hashlib.sha256(prior).hexdigest() != binding:
        raise ValueError("B1 与 C1 不一致")
    b = json.loads(prior)
    if (circuit["status"] != "draft_C1" or circuit["production_ready"] is not False
            or circuit["blocking_items"] != HOLDS or circuit["mcu_mpn"] != "ESP32-C3FH4X"):
        raise ValueError("此入口仅支持已识别的环境监测 C1 草案，请核查阻塞项与型号")
    results = {}
    def check(key, phase, data):
        validation = validate_design(data, phase, base, results)
        errors = validation["errors"]
        if phase == "circuit":
            errors = circuit_trial_errors(data, base, results)
        if errors:
            raise ValueError(phase + " 校验失败 " + "，".join(errors[:5]))
        results[key] = dict(deliverable=data, validation=validation, human_reviewed=False)

    check("sensors", "sensors", b["sensors"])
    check("mcu_pins", "pins", b["deliverable"])
    sources = list(b["deliverable"]["sources"]) + list(b["sensors"]["sources"])
    catalog_ids = {}
    for row in circuit["library"]:
        code = row["LCSC"]
        if not re.fullmatch(r"C[1-9]\d*", code) or code in catalog_ids:
            raise ValueError("目录编号异常")
        original = read("C1/" + code + ".json")
        item = json.loads(original)
        fields = dict(LCSC="lcsc", MPN="mpn", Maker="maker", Package="footprint",
                      DeviceUUID="deviceId", SymbolUUID="sym", FootprintUUID="fp")
        pins = sorted((str(p["number"]), p["name"]) for p in item["pins"])
        if (any(not item[k] or item[k] != row[f] for f,k in fields.items())
                or " ".join(n+":"+name for n,name in pins) != row["SymbolPins"]
                or sorted(item["pads"]) != sorted(row["PadNumbers"].split())):
            raise ValueError(code + " 本地库快照不一致")
        text = "\t".join(item[k] for k in ("lcsc","mpn","footprint","maker"))
        text += "".join(f"\nPad {n}  {name}" for n,name in pins)
        record = catalog.register(base, "lcsc", code+" "+item["mpn"],
                                  "https://www.lcsc.com/product-detail/"+code+".html",
                                  original, [(code, text)])[0]
        sources.append(record)
        catalog_ids[code] = record["id"]
    if set(catalog_ids) != {x["lcsc"] for x in circuit["bom"]}:
        raise ValueError("BOM 与目录不一致")
    ti = read("C1/tps62162.pdf")
    if hashlib.sha256(ti).hexdigest() != "abc824ca04ee985ede3a513172ccdd2a42c8e1fdcfc3af5acdbe2c1af31aaa72":
        raise ValueError("稳压器手册版本变化")
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ValueError("导入 C1 所需的 pypdf 尚未安装") from None
    pages = PdfReader(io.BytesIO(ti)).pages
    manual = catalog.register(base, "manufacturer", "TI TPS62162",
                              "https://www.ti.com/lit/ds/symlink/tps62162.pdf", ti,
                              [("PDF pp. 4, 16–17", "\n".join(pages[i].extract_text() for i in (3,15,16)))])[0]
    sources.append(manual)
    circuit["sources"] = sources
    manuals = {"ESP32-C3FH4X":["C12","C16","C17"], "BME280":["BOSCH"], "TPS62162DSGR":[manual["id"]]}
    by_ref = {}
    for item in circuit["bom"]:
        ids = [catalog_ids[item["lcsc"]]] + manuals.get(item["mpn"], [])
        item["source_ids"] = by_ref[item["ref"]] = ids
    for item in circuit["components"]:
        item["source_ids"] = by_ref[item["ref"]]
    for block in circuit["design_blocks"]:
        ids = [catalog_ids[k] for k in block["source_ids"]]
        block["source_ids"] = ids + {"sensors":["BOSCH"], "power":[manual["id"],"C26"],
                                     "rf":["C25"]}.get(block["name"], ["C12","C16","C17"])
    for domain in circuit["power_domains"]:
        domain["source_ids"] = ["C26", manual["id"]]
    check("circuit", "circuit", circuit)
    return results, digest([hashlib.sha256(raw).hexdigest(), results])


def start(engine, project):
    projects = Projects(engine.root)
    results, fingerprint = snapshots(projects, project)
    session = ChatSession(engine.root, project=project, workflow="esp32-sensor-design")
    session.title = "环境监测 C1 · 工程验证"
    session.run_id = uuid.uuid4().hex[:12]
    steps = [dict(id=k, title=t) for k,t in zip(results, ("传感器资料", "引脚与网络", "C1 草案与器件快照"))]
    run = dict(id=session.run_id, project=project, conversation_id=session.id, workflow=WORKFLOW,
               provider="local-import", goal=session.title, status="completed", revision=0, created_at=now(),
               steps=steps, index=len(steps), results=results, fingerprint=fingerprint, pending=None,
               artifacts={}, feedback=[], production_ready=False)
    engine.store.save(run)
    engine.store.event(run["id"], "trial.imported", dict(summary="已校验 A2、B1 和 C1，保留正式审核阻塞项"))
    session.save()
    return dict(id=session.id, run_id=session.run_id)
