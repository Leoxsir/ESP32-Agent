"""Prepare the A1 sensor proposal, without advancing or approving a design run."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from forge import catalog
from forge.design_validation import validate_design
from forge.projects import Projects, now

PDF_SHA = "a2ccdb449fec94380742fe8eec851a11d9bd4142252d332b34682b4deecd7d89"
REPORT = ROOT/"docs/environment-review.md"


def prepare(root, project, raw):
    if hashlib.sha256(raw).hexdigest() != PDF_SHA:
        raise ValueError("厂商文件与 A1 审查版本不同，请重新核对版本、参数和页码")
    projects = Projects(root)
    base = projects.path(project)
    protocol = projects.inside(project, "contracts/protocol.json")
    config = json.loads(protocol.read_text(encoding="utf-8"))
    if config.get("version") != 1 or config.get("transport", {}).get("baud") != 115200:
        raise ValueError("当前协议与 A1 串口方案不一致")
    report = REPORT.read_text(encoding="utf-8")
    requirements = []
    for line in report.splitlines():
        if line.startswith("| R"):
            key, description, acceptance = [v.strip() for v in line.strip("|").split("|")]
            requirements.append(dict(id=key, description=description, acceptance=acceptance))
    if [r["id"] for r in requirements] != ["R1","R2","R3","R4"]:
        raise ValueError("需求表发生变化，请核对 A1")
    source = projects.inside(project, "sources/"+PDF_SHA+".pdf")
    if source.parent != base/"sources" or source.name != PDF_SHA+".pdf":
        raise ValueError("请核对资料目录")
    source.parent.mkdir(exist_ok=True)
    if not source.exists():
        with source.open("xb") as stream:
            stream.write(raw)
    evidence = dict(id="BOSCH", kind="manufacturer", url=catalog.MANUALS["BME280"],
                    title="BME280 Data sheet", locator="PDF pp. 1, 2, 9, 12, 15, 32–33",
                    path=source.relative_to(base).as_posix(), sha256=PDF_SHA, retrieved_at=now())
    sensor = dict(id="ENV1", category="温湿度", function_ids=["R1","R2"], quantity=1,
                  mpn="BME280", interface="I2C", voltage="3.3 V", address="0x76", source_ids=["BOSCH"],
                  signals=[dict(name="SDA", direction="bidirectional", sharing="I2C0.SDA"),
                           dict(name="SCL", direction="in", sharing="I2C0.SCL")])
    proposal = dict(phase="sensors", simulated=False, report_markdown=report, allow_module=False,
                    sources=[evidence], requirements=requirements, sensors=[sensor], other_peripherals=[],
                    blocking_items=["确认使用环境、整机精度与采样周期", "确认供电与串口接入方式"])
    check = validate_design(proposal, "sensors", base)
    if check["errors"] != ["存在阻塞项或缺少 blocking_items"]:
        raise ValueError("资料或方案异常 " + str(check["errors"]))
    return dict(version="A1", status="awaiting_confirmation", deliverable=proposal, validation=check)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project")
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--pdf", type=Path)
    src.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    raw = catalog.download(catalog.MANUALS["BME280"]) if args.fetch else args.pdf.read_bytes()
    result = prepare(ROOT, args.project, raw)
    blob = json.dumps(result, indent=2, ensure_ascii=False).encode()
    folder = Projects(ROOT).inside(args.project, "artifacts/environment-A1")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/(hashlib.sha256(blob).hexdigest()[:16]+".json")
    with path.open("xb") as stream:
        stream.write(blob)
    print(path)


if __name__ == "__main__":
    main()
