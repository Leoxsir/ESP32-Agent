"""Expand the C1 library and connection snapshot without opening an EDA project."""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from forge import assembly, electrical
from forge.design_validation import validate_design
from scripts.environment_pins import read_pins

DOC = ROOT/"docs/environment-c1"
BLOCKS = {
    "power":"5 V 输入降压到 3.3 V，独立模拟支路及去耦",
    "memory":"封装内 Flash 专用电源去耦",
    "usb":"原生 USB Serial/JTAG 与双方向设备端连接",
    "interfaces_protection":"输入自恢复保险丝及数据与 CC 静电保护",
    "reset_boot":"启动电平、EN 延时、复位和下载按键",
    "clock":"40 MHz 主晶体，初始负载与谐波抑制",
    "sensors":"BME280 地址 0x76，I²C 和双电源去耦",
    "debug":"UART0 仅限 3.3 V 恢复接口",
    "rf":"本版不开无线，LNA_IN 暂不布线，终端处理需再核实",
}
HOLDS = ["逐料核对原厂规格、晶体起振裕量和封装方向",
         "核对 USB 插入浪涌、允许电流、稳压负载与温升",
         "复核射频端、板厂层叠、差分阻抗及 EDA 回读和 ERC/DRC"]


def read_table(name):
    with (DOC/name).open(encoding="utf-8",newline="") as f:
        return list(csv.DictReader(f))


def mapping(words):
    pairs = [word.split(":",1) for word in words.split()]
    result = dict(pairs)
    if len(result)!=len(pairs):
        raise ValueError("脚号重复")
    return result


def compile_circuit(pins, parts, wiring):
    library = {p["LCSC"]:p for p in parts}
    if len(library)!=len(parts) or set(library)!={r["LCSC"] for r in wiring}:
        raise ValueError("库快照和装配表不一致")
    mcu = dict(ref="U1",mpn="ESP32-C3FH4X",package="QFN32 5x5 mm",
               required_blocks=sorted(set(BLOCKS)-{"rf"}))
    approved = dict(mcu=mcu,pins=pins)
    groups, by_block = [], defaultdict(list)
    for row in wiring:
        ref,code = row["Ref"],row["LCSC"]
        item = library[code]
        names = mapping(item["SymbolPins"])
        if sorted(names)!=sorted(item["PadNumbers"].split()):
            raise ValueError(ref+" 符号与焊盘编号不同")
        inst = dict(ref=ref)
        group = dict(mpn=item["MPN"],value=row["Value"],ratings={"catalog":item["Ratings"]},
                     lcsc=code,footprint=item["Package"],source_ids=[code],instances=[inst])
        spec = row["PinNets"]
        if ref=="U1":
            if spec!="B1" or names!={p["package_pin"]:p["pin_name"] for p in pins}:
                raise ValueError("B1 与主控符号不符")
            group["footprint"]=mcu["package"]
        else:
            group["pin_names"]=names
            nets = mapping(spec) if ":" in spec else {str(i):n for i,n in enumerate(spec.split(),1)}
            inst["connections"]={k:None if n=="NC" else n for k,n in nets.items()}
            if ref=="U2":
                inst["signals"]={"3":"SDA","4":"SCL"}
        groups.append(group)
        by_block[row["Block"]].append(ref)
    data=assembly.expand(dict(assembly=groups,report_markdown=(DOC/"review.md").read_text(encoding="utf-8"),
                              phase="circuit",simulated=False,mcu_mpn=mcu["mpn"],blocking_items=HOLDS,
                              peripheral_components=[dict(peripheral_id="ENV1",ref="U2")]),approved)
    comps={c["ref"]:c for c in data["components"]}
    bom={p["ref"]:p for p in data["bom"]}
    if set(by_block)!=set(BLOCKS)-{"rf"}:
        raise ValueError("电路块不完整")
    blocks=[]
    for name,reason in BLOCKS.items():
        refs=by_block[name]
        nets=sorted({p["net"] for ref in refs for p in comps[ref]["pins"] if p["net"]})
        blocks.append(dict(name=name,status="required" if refs else "not_applicable",rationale=reason,
                           refs=refs,nets=nets,source_ids=sorted({bom[r]["lcsc"] for r in refs})))
    domains=[dict(net=net,min_mv=3000,nominal_mv=3300,max_mv=3600,peak_ma=peak,capacity_ma=capacity,
                  bypass_refs=caps) for net,peak,capacity,caps in (
        ("VDD3V3",500,1000,["C2","C3","C4","C5","C6","C13","C14"]),
        ("VDD3P3_RF",300,900,["C7","C8"]))]
    data.update(design_blocks=blocks,power_domains=domains)
    expected = {ref:code for code,refs in {
        "C39731285":"U1","C92489":"U2","C40256":"U3","C165948":"J1","C2937625":"J2",
        "C2892421":"F1","C7519":"D1 D2","C23186":"R1 R2","C23345":"R3 R4",
        "C25804":"R5 R6 R7 R8","C23162":"R9 R10","C720477":"SW1 SW2","C86081":"L1",
        "C18216":"L2","C2043678":"L3","C47089401":"Y1","C96446":"C1 C7","C45783":"C2",
        "C14663":"C3 C4 C5 C6 C8 C13 C14","C15849":"C9 C10","C92671":"C11 C12",
    }.items() for ref in refs.split()}
    if {ref:b["lcsc"] for ref,b in bom.items()} != expected:
        raise ValueError("C1 位号与物料编号不符")
    for ref,mpn in {"U2":"BME280","U3":"TPS62162DSGR","D1":"USBLC6-2SC6",
                    "J1":"TYPE-C-31-M-12","Y1":"40MHZ/3225/12PF/10PPM"}.items():
        if bom[ref]["mpn"]!=mpn:
            raise ValueError(ref+" 型号不一致")
    def require(ok,message):
        if not ok:
            raise ValueError(message)
        return True
    electrical.check_circuit(approved,blocks,comps,bom,[{"id":"ENV1"}],require)
    electrical.check_domains(domains,approved,comps,require)
    check_wiring(data)
    return data


def check_wiring(data):
    pins={c["ref"]:{p["number"]:p["net"] for p in c["pins"]} for c in data["components"]}
    def expect(ref,nets):
        if pins.get(ref)!={str(i):None if v=="NC" else v for i,v in enumerate(nets.split(),1)}:
            raise ValueError(ref+" 端点与 C1 要求不符")
    expect("U2","GND VDD3V3 I2C_SDA I2C_SCL GND VDD3V3 GND VDD3V3")
    expect("U3","GND VIN5 VIN5 GND GND VDD3V3 SW_BUCK NC GND")
    expect("J2","GND U0RXD U0TXD")
    expect("D1","DM_CONN GND DP_CONN DP_CONN VBUS DM_CONN")
    expect("D2","CC1 GND CC2 CC2 VBUS CC1")
    expect("Y1","X_P GND XTAL_N GND")
    for pair,net in [("A6 B6","DP_CONN"),("A7 B7","DM_CONN"),("A5","CC1"),("B5","CC2"),
                     ("A4B9 B4A9","VBUS"),("A1B12 B1A12 1 2 3 4","GND"),("A8 B8",None)]:
        if any(pins["J1"][n]!=net for n in pair.split()):
            raise ValueError("USB-C 接点错误 "+pair)
    for ref,nets in {"F1":"VBUS VIN5","L1":"SW_BUCK VDD3V3","L2":"VDD3V3 VDD3P3_RF","L3":"XTAL_P X_P",
                     "R1":"CC1 GND","R2":"CC2 GND","R3":"DM_CONN USB_DM","R4":"DP_CONN USB_DP",
                     "SW1":"CHIP_EN GND","SW2":"BOOT_N GND","C1":"VIN5 GND","C9":"VDD_SPI GND",
                     "C10":"CHIP_EN GND","C11":"X_P GND","C12":"XTAL_N GND"}.items():
        expect(ref,nets)
    for i,net in enumerate("CHIP_EN STRAP2 STRAP8 BOOT_N I2C_SDA I2C_SCL".split(),5):
        expect("R"+str(i),"VDD3V3 "+net)
    if any(len(n["endpoints"])<2 for n in data["nets"]):
        raise ValueError("存在单端网络")
    remaining={(ref,num,net) for ref,group in pins.items() for num,net in group.items() if net}
    for row in data["nets"]:
        for end in row["endpoints"]:
            key=(end["ref"],end["pin"],row["name"])
            if key not in remaining:
                raise ValueError("网表与物理脚不符")
            remaining.remove(key)
    if remaining:
        raise ValueError("网表遗漏连接")


def export(out, review=None):
    pins=read_pins(ROOT/"docs/environment-pins.csv")
    sources=read_table("library.csv")
    data=compile_circuit(pins,sources,read_table("wiring.csv"))
    if review:
        raw=review.read_bytes()
        b=json.loads(raw)
        base=review.resolve().parents[2]
        if (b["version"]!="B1" or b["deliverable"]["pins"]!=pins or
                b["deliverable"]["mcu"]["mpn"]!=data["mcu_mpn"] or
                hashlib.sha256(raw).hexdigest()[:16]!=review.stem):
            raise ValueError("输入与 B1 不符")
        sensor=b["sensors"]["sensors"][0]
        if (sensor["mpn"],sensor["address"],sensor["interface"])!=("BME280","0x76","I2C"):
            raise ValueError("B1 传感器或地址已变更")
        if {p["signal"]:p["package_pin"] for p in b["deliverable"]["peripheral_links"]}!={"SDA":"4","SCL":"5"}:
            raise ValueError("B1 传感器映射已变更")
        upstream={"sensors":{"deliverable":b["sensors"]}}
        for phase,record in (("sensors",b["sensors"]),("pins",b["deliverable"])):
            check=validate_design(record,phase,base,upstream)
            if not check["ready_for_review"]:
                raise ValueError(check["errors"])
        data["b1_sha256"]=hashlib.sha256(raw).hexdigest()
    data.update(library=sources,production_ready=False,status="draft_C1")
    out.mkdir(parents=True,exist_ok=False)
    (out/"circuit.json").write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
    (out/"review.md").write_text(data["report_markdown"],encoding="utf-8")
    def save(name,columns,rows):
        with (out/name).open("w",encoding="utf-8-sig",newline="") as f:
            writer=csv.writer(f,lineterminator="\n")
            writer.writerow(columns.split())
            writer.writerows(rows)
    save("nets.csv","Net Ref PinNumber PinName",((p["net"] or "NC",c["ref"],p["number"],p["name"])
         for c in data["components"] for p in c["pins"]))
    lookup={x["LCSC"]:x for x in sources}
    rows=[]
    for b in data["bom"]:
        p=lookup[b["lcsc"]]
        rows.append([b["ref"],p["Maker"],p["MPN"],b["value"],p["Package"],p["LCSC"],p["Ratings"],
                     p["DeviceUUID"],p["SymbolUUID"],p["FootprintUUID"],"LIBRARY_MATCH",
                     "https://www.lcsc.com/product-detail/"+p["LCSC"]+".html","2026-12-18"])
    save("parts.csv","Ref Manufacturer MPN Value Package LCSC Ratings DeviceUUID SymbolUUID FootprintUUID Status URL SnapshotDate",rows)
    save("purchase-review.csv","LCSC MPN Qty References Status",(
        (code,p["MPN"],len(refs)," ".join(refs),"REVIEW_ONLY") for code,p in lookup.items()
        for refs in [[b["ref"] for b in data["bom"] if b["lcsc"]==code]]))
    print(len(rows),"components",len(lookup),"parts",len(data["nets"]),"nets")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--review",type=Path)
    args=parser.parse_args()
    export(args.output,args.review)
