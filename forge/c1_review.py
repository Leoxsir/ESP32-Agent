"""Electrical checks for the C1 topology. No production or human approval."""
import re

from .part_review import capacitance_pf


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


def number(text, suffix):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)"+re.escape(suffix), text)
    if not m or not 0 < float(m[1]) < 1e9:
        raise ValueError("参数单位或数值异常 "+text)
    return float(m[1])


def review(circuit):
    if circuit["mcu_mpn"] != "ESP32-C3FH4X":
        raise ValueError("当前规则仅针对 C1 的 ESP32-C3FH4X 引脚表")
    bom = {b["ref"]:b for b in circuit["bom"]}
    pins = {c["ref"]:{p["number"]:p["net"] for p in c["pins"]} for c in circuit["components"]}
    rails = {r["net"]:r for r in circuit["power_domains"]}
    checks, metrics = [], {}

    def check(name, ok, note):
        checks.append(dict(name=name, status="matched" if ok else "block", note=note))

    def manual(name, note):
        checks.append(dict(name=name, status="review", note=note))

    def mcu(mapping):
        return all(k in pins["U1"] and pins["U1"][k] == v for k,v in mapping.items())

    def rating(ref, key):
        fields = dict(x.split(":",1) for x in bom[ref]["ratings"]["catalog"].split(";") if ":" in x)
        if key not in fields:
            raise ValueError(ref+" 缺少 "+key)
        return fields[key]

    def value(ref):
        return bom[ref]["value"]

    def cap(ref):
        pf = capacitance_pf(value(ref))
        check(ref+" 容值", pf == capacitance_pf(rating(ref,"容值")), "标称值与目录容值应一致")
        return float(pf)

    try:
        check_wiring(circuit)
    except (ValueError, KeyError) as exc:
        check("端点与网络", False, str(exc)+"，按 C1 连接表复核后重新导出")
    else:
        check("端点与网络", True, "核对 USB、保护、降压、时钟、启动和传感器连接及网络端点")
    main, branch = rails["VDD3V3"], rails["VDD3P3_RF"]
    peak, rf = main["peak_ma"], branch["peak_ma"]
    rated = 1000*number(rating("U3","输出电流"), "A")
    check("主电源与采样", bom["U3"]["mpn"]=="TPS62162DSGR" and
          main["nominal_mv"] == 3300 and rating("U3","输出电压")=="3.3V" and
          0 < rf <= peak and max(500, peak) <= main["capacity_ma"] <= rated and
          mcu({"11":"VDD3V3","17":"VDD3V3","18":"VDD_SPI","31":"VDD3V3","32":"VDD3V3","33":"GND"}),
          "主轨预算包含模拟支路。核对 U3 固定输出、反馈、VOS 取样、裸露焊盘和稳压器电流余量")
    check("降压外围", value("L1")=="2.2uH" and cap("C2")==22e6 and pins["C2"]=={"1":"VDD3V3","2":"GND"},
          "C1 初值为 2.2 µH 和 22 µF。按直流偏压复核有效容量与环路稳定性")
    watts = main["nominal_mv"]*peak/1e6
    hold = number(rating("F1","保持电流(Ihold)"),"mA")
    inputs = [round(watts*1000/(v*0.85),2) for v in (5,4.5)]
    metrics.update(input_ma_at_5v=inputs[0], input_ma_at_4v5=inputs[1],
                   converter_loss_w=round(watts*(1/0.85-1),3), fuse_headroom_ma=round(hold-inputs[1],2),
                   cin_upper_uf=round(cap("C1")/1e6*(1+number(rating("C1","精度").removeprefix("±"),"%")/100),3))
    check("F1 标称余量", inputs[1] < hold, "按 4.5 V 和 85% 效率估算。F1 保持电流不可代替主机授权电流")
    manual("USB 供电与浪涌", "测量正反插、枚举前后电流、VBUS 低谷和热态降额。超预算时评估受控上电")
    dcr = number(rating("L2","直流电阻(DCR)"),"mΩ")
    metrics["l2_drop_mv"] = round(rf*dcr/1000,3)
    check("模拟供电", mcu({"2":"VDD3P3_RF","3":"VDD3P3_RF"}) and
          max(500,rf) <= number(rating("L2","额定电流"),"mA") and rf <= branch["capacity_ma"] and
          main["nominal_mv"]-metrics["l2_drop_mv"] >= branch["min_mv"] and
          all(pins[k]=={"1":"VDD3P3_RF","2":"GND"} for k in ("C7","C8")) and
          cap("C7")==10e6 and cap("C8")==100000,
          "核对 L2 额定电流与 C7、C8 去耦，另测模拟支路瞬态电压")
    a,b = cap("C11"),cap("C12")
    load = number(rating("Y1","负载电容"),"pF")
    metrics["crystal_load_pf"] = round(a*b/(a+b)+3,3)
    check("晶体与负载", mcu({"29":"XTAL_N","30":"XTAL_P"}) and value("L3")=="24nH" and
          rating("Y1","频率")=="40MHz" and value("Y1")=="40MHz CL12pF" and load==12 and
          abs(metrics["crystal_load_pf"]-load)<0.001,
          "按寄生 3 pF 估算两侧电容串联等效值，结合实板寄生重算并调整")
    manual("晶体温漂", "Y1 常温频差 "+rating("Y1","常温频差")+"，频率稳定度 "+rating("Y1","频率稳定度")+
           "。取得全温和老化数据，核验 ±10 ppm 目标、起振裕量和驱动功率，必要时换型")
    metrics["en_tau_ms"] = round(number(value("R5"),"k")*cap("C10")/1e6,3)
    check("启动与复位", mcu({"6":"STRAP2","7":"CHIP_EN","14":"STRAP8","15":"BOOT_N"}) and
          all(value("R"+str(i))=="10k" for i in range(5,9)) and metrics["en_tau_ms"]==10 and
          not any("BOOT_N" in nets.values() for k,nets in pins.items() if k.startswith("C")),
          "核对 GPIO2/8/9 上拉和按键。RC 时间常数不能证明上电时序，实测稳压后至 EN 拉高和复位低电平各至少 50 µs")
    check("USB-C 数据与 CC", mcu({"25":"USB_DM","26":"USB_DP"}) and
          value("R1")==value("R2")=="5.1k" and value("R3")==value("R4") and value("R3") in ("22R","33R"),
          "核对 CC 独立下拉、GPIO18 为 D−、GPIO19 为 D+ 和两路等值串阻")
    absent = [net for net in ("USB_DP","USB_DM") if not any(
        k.startswith("C") and set(nets.values())=={net,"GND"} for k,nets in pins.items())]
    if absent:
        manual("USB 调试预留", "网表未见 "+"、".join(absent)+" 到地的调试电容。检查 PCB 是否需在 MCU 侧预留对称空贴焊盘，默认不装")
    check("无线禁用边界", mcu({"1":None}), "此版 LNA_IN 暂为 NC，若变更需重新审核 RF 方案")
    manual("射频端处理", "保持无线禁用，向原厂核实未用端处理。启用前需另行设计匹配、天线及阻抗并实测")
    return dict(checks=checks, metrics=metrics, production_ready=False,
                assumptions=dict(efficiency=0.85, input_v=[5,4.5], stray_pf=3, main_peak_ma=peak,
                                 analog_peak_included_ma=rf, measured=False),
                counts={s:sum(x["status"]==s for x in checks) for s in ("matched","block","review")})
