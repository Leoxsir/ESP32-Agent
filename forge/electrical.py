"""Conservative checks on declared pin roles and approved circuit requirements."""
from . import chips

BLOCKS = {"power", "reset_boot", "clock", "memory", "rf", "debug", "usb",
          "sensors", "interfaces_protection"}
ROLES = {"supply", "ground", "enable", "strap", "clock", "memory", "rf",
         "usb_dp", "usb_dm", "debug", "io", "input_only", "reserved", "nc", "dedicated"}


def check_pins(mcu, pins, budget, assignments, signals, sources, excerpts, need):
    mpn = mcu.get("mpn", "").strip().upper()
    profile = chips.MODELS.get(mpn)
    if profile and type(budget.get("available_gpio")) is int:
        need(budget["available_gpio"] <= profile[1], f"{mpn} 可用 GPIO 超过目录总量 {profile[1]}")
    need(bool(mpn) and mpn not in (set(chips.FAMILIES) - chips.MODELS.keys()) and mpn != "ESP32-C2",
         "系列名不能代替订购型号，请按具体封装选择")
    manuals = [s for s in mcu.get("source_ids", []) if sources.get(s, {}).get("kind") == "manufacturer"]
    need(any(chips.matches_title(excerpts.get(s, ""), mpn) for s in manuals),
         f"MCU 厂商摘录缺少完整订购型号 {mpn}，请引用型号对照表")
    expected = chips.document_key(mpn)
    if expected in chips.FAMILIES:
        for sid in set(manuals + [s for p in pins for s in p.get("source_ids", [])]):
            url = sources.get(sid, {}).get("url")
            if url in chips.PDFS.values():
                need(url == chips.PDFS.get(expected), f"{sid} 手册系列与 {mpn} 不一致")
    requested = mcu.get("required_blocks")
    need(isinstance(requested, list) and {"power", "reset_boot"} <= set(requested) <= BLOCKS,
         "required_blocks 须列明适用电路块，至少包括供电和启动复位")
    nets = {}
    seen = set()
    for pin in pins:
        role, number, net = pin.get("role"), str(pin["package_pin"]), pin.get("net")
        need(role in ROLES, f"物理脚 {number} 缺有效电气角色 role")
        seen.add(role)
        if role in {"supply", "ground", "enable", "usb_dp", "usb_dm"}:
            need(bool(net), f"物理脚 {number} 的 {role} 不可悬空")
        if role == "nc":
            need(net is None, f"NC 脚 {number} 不可接网")
        if role in {"strap", "reserved", "memory"}:
            need(bool(pin.get("constraints")), f"物理脚 {number} 缺启动或占用限制")
        if number in assignments:
            need(role not in {"supply", "ground", "reserved", "nc", "memory", "clock", "rf", "enable"},
                 f"外设错误占用专用脚 {number} ({role})")
            if role == "input_only":
                for key in assignments[number]:
                    need(signals.get(key, {}).get("direction") == "out", f"仅输入脚 {number} 不能驱动外设")
        if net:
            nets.setdefault(net, set()).add(role)
    need({"supply", "ground"} <= seen, "缺供电或接地引脚")
    need(len(nets) == len({name.casefold() for name in nets}), "MCU 网名不能仅靠大小写区分")
    for net, roles in nets.items():
        need(not (roles & {"ground", "supply"} and roles & {"clock", "usb_dp", "usb_dm", "rf"}),
             f"{net} 时钟、USB 或射频端直接接入电源或地")
        need(not ({"supply", "ground"} <= roles), f"{net} 电源与地短接")
        need(not ({"usb_dp", "usb_dm"} <= roles), f"{net} USB 差分对短接")
    if seen & {"usb_dp", "usb_dm"}:
        need({"usb_dp", "usb_dm"} <= seen and "usb" in (requested or []), "USB 须成对且列入必需电路")
    for role in ("rf", "clock", "memory", "debug"):
        if any(p.get("role") == role and p.get("net") for p in pins):
            need(role in (requested or []), f"{role} 已连接但未列入必需电路")


def check_circuit(approved, blocks, components, bom, sensors, need):
    mcu = approved["mcu"]
    ref = mcu["ref"]
    required = set(mcu.get("required_blocks", [])) | {"power", "reset_boot"}
    if sensors:
        required.add("sensors")
    names = [b.get("name") for b in blocks]
    need(len(names) == len(set(names)) and BLOCKS <= set(names), "电路块重复或缺失（含 USB）")
    actual = {str(p["number"]): p for p in components.get(ref, {}).get("pins", [])}
    connected = {}
    for part, comp in components.items():
        for pin in comp["pins"]:
            if pin.get("net"):
                connected.setdefault(pin["net"], set()).add(part)
    for p in approved["pins"]:
        number = str(p["package_pin"])
        need(actual.get(number, {}).get("name") == p["pin_name"], f"MCU 第 {number} 脚名称与批准版本不同")
        if p.get("role") in {"ground", "supply", "enable", "usb_dp", "usb_dm", "clock", "memory", "rf", "debug"} and p.get("net"):
            need(bool(connected.get(p["net"], set()) - {ref}), f"MCU 第 {number} 脚没有外部连接")
    need(bom.get(ref, {}).get("footprint") == mcu["package"], "MCU 封装与批准版本不同")
    for block in blocks:
        name = block["name"]
        if name in required:
            need(block["status"] == "required", f"不得跳过已确认电路块 {name}")
        if block["status"] != "required":
            continue
        refs, nets = block.get("refs"), block.get("nets")
        if not need(isinstance(refs, list) and refs and isinstance(nets, list) and nets,
                    f"{name} 需要实际位号 refs 与网络 nets"):
            continue
        for part in refs:
            need(part in bom and any(part in connected.get(net, ()) for net in nets),
                 f"{name} 未关联实际器件 {part}")
        for net in nets:
            need(bool(connected.get(net, set()) & set(refs)), f"{name} 未关联实际网络 {net}")
        roles = {"power": {"supply", "ground"}, "usb": {"usb_dp", "usb_dm"},
                 "reset_boot": {"enable", "strap"}}.get(name, set())
        if name in {"clock", "memory", "debug", "rf"}:
            roles = {name}
        if name == "usb":
            need({p.get("role") for p in approved["pins"]} >= {"usb_dp", "usb_dm"},
                 "原生 USB 需要已确认的 D+ 和 D− 引脚")
        for pin in approved["pins"]:
            if pin.get("role") in roles and pin.get("net"):
                need(pin["net"] in nets, f"{name} 遗漏 MCU 网络 {pin['net']}")


def check_domains(domains, approved, components, need):
    """Validate declared ranges and capacitor endpoints, not inferred board voltages."""
    supplies = {p["net"] for p in approved["pins"] if p.get("role") == "supply"}
    grounds = {p["net"] for p in approved["pins"] if p.get("role") == "ground"}
    seen = set()
    for domain in domains:
        net = domain.get("net")
        need(net in supplies and net not in seen, f"电源域 {net} 重复或未连接 MCU 供电脚")
        seen.add(net)
        fields = ("min_mv", "nominal_mv", "max_mv", "peak_ma", "capacity_ma")
        numbers = [domain.get(k) for k in fields]
        if need(all(type(n) is int and n > 0 for n in numbers), f"{net} 电源预算须为正整数 mV / mA"):
            low, nominal, high, peak, capacity = numbers
            need(low <= nominal <= high, f"{net} 标称电压不在声明范围内")
            need(peak <= capacity, f"{net} 峰值电流超过声明供电能力")
        caps = domain.get("bypass_refs")
        if not need(isinstance(caps, list) and caps and len(caps) == len(set(caps)),
                    f"{net} 缺少去耦位号或位号重复"):
            continue
        for ref in caps:
            pins = components.get(ref, {}).get("pins", [])
            nets = {p["net"] for p in pins}
            need(ref.startswith("C") and len(pins) == 2 and net in nets and bool(nets & grounds),
                 f"{ref} 未跨接 {net} 与已确认地网")
    need(seen == supplies, "电源预算未覆盖全部 MCU 电源域")
