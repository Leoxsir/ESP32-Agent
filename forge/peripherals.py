"""Build a separate test image from the approved project snapshot."""
import hashlib
import io
import json
import re
import zipfile

from .chips import series
from .runtime import resource_root


GUIDE = [
    "手动验收，需按器件手册补充驱动或确认信号映射。",
    "填写已确认的 7 位 I²C 地址，核对外部上拉。仅探测 ACK，不代表读数有效。",
    "分别松开和按下再采样，核对两个电平。需要板上偏置。",
    "施加已知输入并记录 ADC 原始码，按设计量程核对。未校准。",
    "仅限普通限流 LED。确认有效电平后输出 350 ms 脉冲，目视确认。",
    "仅限隔离外设后的回环工装。连接 MCU TX 与 RX，115200 传输并核对四个字节。",
    "仅限隔离外设后的回环工装。连接 MOSI 与 MISO，核对四个字节。显示效果需另验。",
    "按接线填写 0x44 或 0x45。启动 SHT3x 单次采样并校验两组 CRC，需与参考仪表对比。",
    "按接线填写 0x76 或 0x77。核对 BME280 芯片 ID 0x60，不代表测量精度。",
]


def identify(item, links, pins):
    interface = str(item["interface"]).upper().replace("²", "2")
    category = str(item["category"]).upper()
    if interface == "I2C":
        mpn = item["mpn"].strip().upper()
        mode = 7 if re.fullmatch(r"SHT3[015]-DIS(?:-B)?",mpn) else 8 if mpn=="BME280" else 1
        signals = ["SDA", "SCL"]
    elif interface == "UART":
        # Peripheral RX connects to MCU TX.
        mode, signals = 5, ["RX", "TX"]
    elif interface == "SPI":
        mode, signals = 6, ["MOSI", "MISO", "SCLK"]
    elif len(links) == 1 and interface in ("GPIO", "ADC"):
        mode = 3 if interface == "ADC" else {"BUTTON":2, "按键":2, "LED":4, "指示灯":4}.get(category, 0)
        if not mode:
            return 0, []
        signals = [links[0]["signal"].upper()]
    else:
        return 0, []
    gpios = []
    for i, signal in enumerate(signals):
        matches = [link for link in links if link["signal"].upper() == signal]
        if len(matches) != 1:
            return 0, []
        link = matches[0]
        pin = pins.get(str(link["package_pin"]))
        inputs = mode in (2,3) or (mode in (5,6) and i == 1)
        if not pin or pin["net"] != link["net"] or pin["role"] not in (("io","input_only") if inputs else ("io",)):
            return 0, []
        directions = [s["direction"] for s in item["signals"] if s["name"]==link["signal"]]
        if len(directions)!=1 or (not inputs and directions[0] not in ("in","bidirectional")):
            return 0, []
        name = re.fullmatch(r"(?:GPIO|IO)([0-9]{1,3})", pin["pin_name"], re.I)
        gpio = pin.get("gpio")
        if gpio is None and name:
            gpio = int(name[1])
        if type(gpio) is not int or not 0 <= gpio < 128 or (name and int(name[1]) != gpio) or gpio in gpios:
            return 0, []
        gpios.append(gpio)
    return mode, gpios


def plan(results, run_id, revision):
    sensors, pins, circuit = [results[k]["deliverable"] for k in ("sensors","mcu_pins","circuit")]
    refs = {m["peripheral_id"]:m["ref"] for m in circuit["peripheral_components"]}
    by_number = {str(p["package_pin"]):p for p in pins["pins"]}
    goals = {r["id"]:r["acceptance"] for r in sensors["requirements"]}
    rows = []
    for item in sensors.get("sensors", []) + sensors.get("other_peripherals", []):
        links = [p for p in pins["peripheral_links"] if p["peripheral_id"] == item["id"]]
        mode, gpios = identify(item, links, by_number)
        rows.append(dict(slot=len(rows), ref=refs[item["id"]], mpn=item["mpn"], interface=item["interface"],
                         links=links, mode=mode, gpios=gpios, guide=GUIDE[mode],
                         criteria=[goals[k] for k in item["function_ids"]]))
    target = series(pins["mcu"]["mpn"]).lower().replace("-", "")
    if not re.fullmatch("esp32(?:[a-z][0-9]+)?",target):
        raise ValueError("未识别 ESP-IDF 目标，请核对芯片订购型号")
    result = dict(run=run_id,revision=revision,target=target,rows=rows,protocol=2,
                  chip=pins["mcu"]["mpn"])
    result["token"] = hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()[:20]
    return result


def generate(folder, spec):
    base = resource_root()/"examples/bringup"
    main = folder/"main"
    main.mkdir(parents=True, exist_ok=True)
    table = []
    for row in spec["rows"]:
        args = [row["mode"]] + row["gpios"] + [-1]*(3-len(row["gpios"]))
        table.append("    {%d,%d,%d,%d}," % tuple(args))
    if not table:
        raise ValueError("审核方案中没有外设，请使用板卡自检")
    (main/"inputs.h").write_bytes((base.parent/"product/inputs.h").read_bytes())
    template = (base/"main/probes.h.in").read_text(encoding="utf-8")
    header = template.replace("@TOKEN@",spec["token"]).replace("@TABLE@", "\n".join(table))
    (main/"probes.h").write_text(header,encoding="utf-8")
    (folder/"CMakeLists.txt").write_bytes((base/"CMakeLists.txt").read_bytes())
    (main/"CMakeLists.txt").write_text('idf_component_register(SRCS "main.c" INCLUDE_DIRS "." PRIV_REQUIRES '
        'esp_timer spi_flash esp_hw_support esp_system esp_driver_gpio esp_driver_i2c esp_driver_spi esp_driver_uart esp_adc)\n')
    code = (base/"main/main.c").read_text(encoding="utf-8")
    code = '#define FORGE_PLAN "' + spec["token"] + '"\n' + code
    (main/"main.c").write_text(code,encoding="utf-8")
    (folder/"plan.json").write_text(json.dumps(spec,ensure_ascii=False,indent=2),encoding="utf-8")


def bundle(folder):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in folder.rglob("*"):
            if file.is_file():
                archive.write(file, file.relative_to(folder))
    return buffer.getvalue()


def probe(spec, data):
    slot, arg = data.get("slot"), data.get("arg")
    if type(slot) is not int or not 0 <= slot < len(spec["rows"]):
        raise ValueError("测试编号无效")
    row = spec["rows"][slot]
    allowed = {1:range(8,120),4:(0,1),7:(0x44,0x45),8:(0x76,0x77)}.get(row["mode"], (0,))
    if not row["mode"] or type(arg) is not int or arg not in allowed or data.get("confirm") is not True:
        raise ValueError("请确认测试条件、地址或电平，手动项不能驱动引脚")
    return dict(token=spec["token"],slot=slot,arg=arg,ref=row["ref"],mode=row["mode"])


def acceptance(spec, evidence, entries):
    if not isinstance(entries,list) or len(entries)!=len(spec["rows"]):
        raise ValueError("验收清单不完整")
    sample = evidence["bench"]["sample"] or {}
    if sample.get("plan") != spec["token"] or sample.get("target") != spec["target"]:
        raise ValueError("请先连接与验收计划匹配的外设测试固件")
    tests = evidence["bench"]["probes"]
    rows = []
    for row, entry in zip(spec["rows"],entries):
        if not isinstance(entry,dict):
            raise ValueError("验收记录格式错误")
        status, note = entry.get("status"), entry.get("note")
        if status not in ("待验","通过","失败") or not isinstance(note,str) or len(note)>500 or (
                status!="待验" and not note.strip()):
            raise ValueError("请为每项人工判定填写实测依据，最多 500 字")
        result = tests.get(spec["token"]+"-"+str(row["slot"]))
        if status=="通过" and row["mode"] and (not result or result["status"]!="passed"):
            raise ValueError(row["ref"]+" 需本连接最近一次探测成功后再确认通过")
        rows.append(dict(**row, probe=result, verdict=status, evidence=note))
    return dict(run=spec["run"],revision=spec["revision"],target=spec["target"],token=spec["token"],
                connection=evidence["connection"],port=evidence["port"],baud=evidence["baud"],
                passed=bool(rows) and all(r["verdict"]=="通过" for r in rows),rows=rows)
