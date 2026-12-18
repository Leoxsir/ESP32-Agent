"""Rebuild an independent B1 review. Never approve an engine gate."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from forge import catalog
from forge.design_validation import validate_design
from forge.projects import Projects
from scripts.environment_review import PDF_SHA, prepare

MANUALS = {
    "ESP32-C3": ("C","fede706c39ce663c861136724ffe32dff3f1407fa7f2dac18bbd0d21f0634205",
                 (1,3,4,12,15,16,17,24,25,26,31)),
    "ESP32-S3": ("S","2d5a7cb7fd559d8d972bd88db32669c0196d23f22d7afaafb0f63d099b589a3f",(1,13)),
}


def references(base):
    folder = base/"sources"
    if folder.is_symlink() or (folder/"index.json").is_symlink():
        raise ValueError("资料目录异常")
    index = json.loads((folder/"index.json").read_text(encoding="utf-8"))
    sources = []
    for model,(prefix,expected,pages) in MANUALS.items():
        url = catalog.MANUALS[model]
        key = hashlib.sha256((url+expected).encode()).hexdigest()
        pdf = folder/(key+".pdf")
        if pdf.is_symlink() or hashlib.sha256(pdf.read_bytes()).hexdigest() != expected:
            raise ValueError("手册版本与 B1 不一致")
        for page in pages:
            path = folder/f"manufacturer-{key[:16]}-{page-1}.txt"
            rows = [x for x in index if x.get("path") == "sources/"+path.name]
            if len(rows)!=1 or path.is_symlink():
                raise ValueError("缺少唯一的厂商摘录")
            row = rows[0]
            if (row["url"]!=url or row["original_sha256"]!=expected or row["kind"]!="manufacturer"
                    or hashlib.sha256(path.read_bytes()).hexdigest()!=row["sha256"]):
                raise ValueError("厂商摘录与索引不符")
            sources.append(dict(row,id=prefix+str(page)))
    return sources


def read_pins(path):
    with path.open(encoding="utf-8",newline="") as f:
        rows = list(csv.DictReader(f))
    if [row["PinNumber"] for row in rows] != list(map(str, range(1,34))):
        raise ValueError("须按顺序覆盖全部 33 个焊盘")
    pins = []
    for r in rows:
        p = dict(package_pin=r["PinNumber"],pin_name=r["PinName"],role=r["Role"],
                 function=r["Function"],net=r["Net"] or None,constraints=r["Constraint"],
                 source_ids=[r["Datasource"],"C16","C17"])
        if r["GPIO"]:
            p["gpio"] = int(r["GPIO"])
        pins.append(p)
    expected = {4:0,5:1,6:2,8:3,9:4,10:5,12:6,13:7,14:8,15:9,16:10,25:18,26:19,27:20,28:21}
    if {i:p["gpio"] for i,p in enumerate(pins,1) if "gpio" in p} != expected:
        raise ValueError("物理脚与 GPIO 不符")
    for n in range(19,25):
        if pins[n-1]["role"]!="nc" or pins[n-1]["net"] is not None:
            raise ValueError("FH4X 未键合引脚不得接网")
    for n, role, net in ((4,"io","I2C_SDA"),(5,"io","I2C_SCL"),(25,"usb_dm","USB_DM"),
                         (26,"usb_dp","USB_DP"),(33,"ground","GND"),(18,"memory","VDD_SPI")):
        if (pins[n-1]["role"],pins[n-1]["net"]) != (role,net):
            raise ValueError("关键引脚功能或网络变化")
    return pins


def build(root, project, fetch=False):
    projects = Projects(root)
    base = projects.path(project)
    if fetch:
        for family in MANUALS:
            catalog.datasheet(base,family)
    sources = references(base)
    manual = projects.inside(project, "sources/"+PDF_SHA+".pdf")
    raw = catalog.download(catalog.MANUALS["BME280"]) if fetch else manual.read_bytes()
    sensors = prepare(root,project,raw)["deliverable"]
    report = (ROOT/"docs/environment-usb.md").read_text(encoding="utf-8")
    sensors.update(report_markdown=report.split("## B1")[0],blocking_items=[],
                   transport="USB Serial/JTAG",power_input="USB-C VBUS",period_ms=500)
    sensor_check = validate_design(sensors,"sensors",base)
    pins = read_pins(ROOT/"docs/environment-pins.csv")
    data = dict(phase="pins",report_markdown=report,simulated=False,blocking_items=[],sources=sources,
                mcu=dict(ref="U1",mpn="ESP32-C3FH4X",package="QFN32 5x5 mm",bare_chip=True,
                         package_pin_count=33,source_ids=["C1","C12","C15"],
                         required_blocks=["power","reset_boot","clock","memory","usb","debug","interfaces_protection"]),
                candidates=[dict(mpn="ESP32-C3FH4X",package="QFN32 5x5 mm",decision="推荐",
                                 reason="片内封装 4 MB Flash，原生 USB 与 I2C 资源充足",source_ids=["C12","C24"]),
                            dict(mpn="ESP32-S3FN8",package="QFN56 7x7 mm",decision="备选",
                                 reason="双核与 8 MB Flash，当前无需更大封装",source_ids=["S1","S13"])],
                pin_budget=dict(required_gpio=4,available_gpio=12,reserved_gpio=8,
                                explanation="16 减 3 绑带及 VDD_SPI，I2C 和 USB 各 2，UART0 留 2，JTAG 留 4，扩展留 2"),
                pins=pins,peripheral_links=[dict(peripheral_id="ENV1",signal=s,package_pin=n,net="I2C_"+s)
                                           for s,n in (("SDA","4"),("SCL","5"))])
    check = validate_design(data,"pins",base,{"sensors":{"deliverable":sensors}})
    if not sensor_check["ready_for_review"] or not check["ready_for_review"]:
        raise ValueError(sensor_check["errors"]+check["errors"])
    return dict(status="awaiting_pin_review",version="B1",sensors=sensors,sensor_validation=sensor_check,
                deliverable=data,validation=check,human_reviewed=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    parser.add_argument("--fetch",action="store_true")
    args = parser.parse_args()
    result = build(ROOT,args.project,args.fetch)
    blob = json.dumps(result,ensure_ascii=False,indent=2).encode()
    folder = Projects(ROOT).inside(args.project,"artifacts/environment-B1")
    folder.mkdir(parents=True,exist_ok=True)
    path = folder/(hashlib.sha256(blob).hexdigest()[:16]+".json")
    with path.open("xb") as stream:
        stream.write(blob)
    print(path)
