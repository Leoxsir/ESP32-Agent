"""Compile repeated parts and the reviewed MCU pin table into a reviewable circuit."""
from collections import defaultdict


def expand(data, approved):
    """An assembly is an alternative input, never an override of an explicit netlist."""
    if "assembly" not in data:
        return data
    if any(k in data for k in ("bom", "components", "nets")):
        raise ValueError("assembly 与手写 BOM、元件或网表不能同时使用")
    assembly = data["assembly"]
    if not isinstance(data.get("report_markdown"), str) or not data["report_markdown"].strip():
        raise ValueError("需要面向审核者的设计报告")
    mcu = approved["mcu"]
    bom, components = [], []
    endpoints = defaultdict(list)
    seen = set()
    if not isinstance(assembly, list) or not assembly:
        raise ValueError("assembly 必须是非空器件组数组")
    for group in assembly:
        instances = group["instances"]
        if not isinstance(instances, list) or not instances:
            raise ValueError("器件组缺实例")
        for instance in instances:
            ref = instance["ref"]
            if not isinstance(ref, str) or not ref.strip() or ref in seen:
                raise ValueError("位号缺失或重复 " + str(ref))
            seen.add(ref)
            part = {k: group[k] for k in ("mpn", "value", "ratings", "footprint", "lcsc", "source_ids")}
            bom.append(dict(part, ref=ref))
            if ref == mcu["ref"]:
                if (set(instance) != {"ref"} or len(instances) != 1 or "pin_names" in group
                        or part["mpn"] != mcu["mpn"] or part["footprint"] != mcu["package"]):
                    raise ValueError("MCU 必须独立成组并沿用已确认型号、封装和引脚")
                pins = [dict(number=str(p["package_pin"]), name=p["pin_name"], net=p["net"])
                        for p in approved["pins"]]
            else:
                if set(instance) - {"ref", "connections", "signals"}:
                    raise ValueError(f"{ref} 有未识别的连接字段，请按装配表格式填写")
                names, mapping = group["pin_names"], instance["connections"]
                signals = instance.get("signals", {})
                if (not isinstance(names, dict) or not names or not isinstance(mapping, dict)
                        or not isinstance(signals, dict) or set(names) != set(mapping)
                        or not set(signals) <= set(names)):
                    raise ValueError(f"{ref} 物理脚、信号和连接不一致，NC 须显式填 null")
                pins = []
                for number, name in names.items():
                    pin = dict(number=number, name=name, net=mapping[number])
                    if number in signals:
                        pin["signal"] = signals[number]
                    pins.append(pin)
            components.append(dict(ref=ref, pins=pins, pin_count=len(pins), source_ids=part["source_ids"]))
            for pin in pins:
                if pin["net"] is not None:
                    endpoints[pin["net"]].append(dict(ref=ref, pin=pin["number"]))
    if mcu["ref"] not in seen:
        raise ValueError("缺少已审核 MCU 实例")
    reasons = data.get("single_endpoint_reasons", {})
    if not isinstance(reasons, dict) or any(len(endpoints.get(n, [])) != 1 for n in reasons):
        raise ValueError("单端网络原因必须对应实际单端网络")
    nets = []
    for name, ends in endpoints.items():
        net = dict(name=name, endpoints=ends)
        if name in reasons:
            net["single_endpoint_reason"] = reasons[name]
        nets.append(net)
    report = [data["report_markdown"], "", "## 自动展开的装配清单", ""]
    for b in bom:
        report.append(f"- {b['ref']} · {b['mpn']} · {b['value']} · {b['footprint']} · {b['lcsc']}")
    report.extend(["", "## 逐网端点", ""])
    for name, ends in endpoints.items():
        report.append(f"- {name} → " + "、".join(f"{e['ref']}.{e['pin']}" for e in ends))
    nc = [f"{c['ref']}.{p['number']}" for c in components for p in c["pins"] if p["net"] is None]
    if nc:
        report.append("- NC → " + "、".join(nc))
    result = dict(data, bom=bom, components=components, nets=nets, report_markdown="\n".join(report))
    del result["assembly"]
    return result
