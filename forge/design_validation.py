"""Structural consistency checks, NOT electrical validation or source authenticity proof."""
from . import electrical, chips
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import urlparse


_CATALOG_CODE = re.compile(r"(?<![a-z0-9_-])c[1-9][0-9]*(?![a-z0-9_-])")


def catalog_match(text, code, mpn):
    """Accept a single-product excerpt or an unambiguous row in a multi-product list."""
    if not mpn or mpn != mpn.strip() or len(mpn.splitlines()) != 1:
        return False
    token = re.compile(r"(?<![a-z0-9_./+\-])" + re.escape(mpn.casefold()) + r"(?![a-z0-9_./+\-])")
    wanted = {code.casefold()}
    codes = set(_CATALOG_CODE.findall(text))
    if codes == wanted:
        return bool(token.search(text))
    return code.casefold() in codes and any(
        token.search(line) and set(_CATALOG_CODE.findall(line)) == wanted
        for line in text.splitlines()
    )


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def validate_design(data, phase, project_root, upstream=None):
    try:
        return _validate_design(data, phase, project_root, upstream)
    except (KeyError, TypeError, ValueError, AttributeError):
        return {"ready_for_review": False, "errors": ["交付字段类型/关联结构不合法，请修订方案"], "checks": "结构校验未通过"}


def circuit_trial_errors(data, project_root, upstream):
    """Report structural errors separately for a draft whose holds were checked by the importer."""
    try:
        return _validate_design(data, "circuit", project_root, upstream, trial=True)["errors"]
    except (KeyError, TypeError, ValueError, AttributeError):
        return ["工程验证数据结构无效"]


def _validate_design(data, phase, project_root, upstream=None, *, trial=False):
    errors = []
    upstream = upstream or {}
    def need(ok, message):
        if not ok:
            errors.append(message)
        return bool(ok)
    def present(obj, names, label):
        if not isinstance(obj, dict):
            errors.append(label + " 必须是对象")
            return False
        missing = [key for key in names if not obj.get(key)]
        need(not missing, label + " 缺少字段: " + ", ".join(missing))
        return not missing
    def rows(obj, name, nonempty=False):
        value = obj.get(name)
        if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
            errors.append(name + " 必须是对象数组")
            return []
        need(not nonempty or bool(value), name + " 不能为空")
        return value
    def integer(value):
        return type(value) is int and value >= 0

    if not isinstance(data, dict):
        return {"ready_for_review": False, "errors": ["交付必须为对象"]}
    need(data.get("phase") == phase, "阶段 phase 不匹配")
    need(data.get("simulated") is False, "模拟/未声明真实性的报告不能批准为硬件设计")
    need(bool(data.get("report_markdown")), "缺少面向用户的完整报告 report_markdown")
    if not trial:
        need(isinstance(data.get("blocking_items"), list) and not data["blocking_items"], "存在阻塞项或缺少 blocking_items")
    unresolved = {"TBD", "TODO", "待定", "待核验", "未知"}
    critical = {"mpn", "package", "package_pin", "pin_name", "number", "name", "net", "value", "footprint", "lcsc", "voltage"}
    def scan(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in critical and isinstance(item, str) and item.strip().upper() in unresolved:
                    need(False, "关键字段尚未核实: " + key)
                if key not in ("report_markdown", "sources"):
                    scan(item)
        elif isinstance(value, list):
            for item in value:
                scan(item)
    scan(data)
    sources = {}
    source_text = {}
    for source in rows(data, "sources", True):
        present(source, ("id", "kind", "url", "title", "locator", "path", "sha256", "retrieved_at"), "资料来源")
        sid = source.get("id")
        if not isinstance(sid, str):
            need(False, "来源 id 必须为字符串")
            continue
        need(sid not in sources, "来源 ID 重复: " + sid)
        sources[sid] = source
        need(source.get("kind") in ("manufacturer", "lcsc", "library"), "来源类型无效")
        url = urlparse(str(source.get("url", "")))
        need(url.scheme == "https" and bool(url.hostname), "资料来源需要 HTTPS URL")
        if source.get("kind") == "lcsc":
            host = url.hostname or ""
            need(any(host == d or host.endswith("." + d) for d in ("lcsc.com", "szlcsc.com", "jlc.com", "jlc.cn", "jlcpcb.com", "lceda.cn")), "C 编号来源不是嘉立创/LCSC 目录")
        try:
            path = (Path(project_root) / source["path"]).resolve()
            root = Path(project_root).resolve()
            if root not in path.parents or path.relative_to(root).parts[0] != "sources" or any(p.startswith(".") for p in path.relative_to(root).parts):
                raise ValueError()
            content = path.read_bytes()
            need(hashlib.sha256(content).hexdigest() == source["sha256"], "来源文件 hash 不匹配: " + sid)
            try:
                source_text[sid] = content.decode("utf-8").casefold()
            except UnicodeDecodeError:
                source_text[sid] = ""
        except (OSError, KeyError, TypeError, ValueError):
            need(False, "来源文件不存在或越界: " + sid)
    def refs(obj, label, kinds=()):
        ids = obj.get("source_ids")
        if not need(isinstance(ids, list) and bool(ids) and all(isinstance(s, str) and s in sources for s in ids), label + " 缺可核验来源引用"):
            return
        for kind in kinds:
            need(any(sources[s].get("kind") == kind for s in ids), label + " 缺少 " + kind + " 来源")
    def prior(key):
        return upstream.get(key, {}).get("deliverable", {})

    if phase == "sensors":
        for field in ("target_mpn", "target_series"):
            if field in data:
                need(isinstance(data[field], str) and data[field].strip(), field+" 不能为空")
        reqs = rows(data, "requirements", True)
        req_ids = [r.get("id") for r in reqs]
        need(all(isinstance(i, str) for i in req_ids) and len(set(map(str, req_ids))) == len(req_ids), "需求 ID 缺失或重复")
        for r in reqs:
            present(r, ("id", "description", "acceptance"), "需求")
        peripherals = rows(data, "sensors") + rows(data, "other_peripherals")
        seen = set()
        for item in peripherals:
            present(item, ("id", "function_ids", "category", "mpn", "interface", "voltage"), "传感器/外设")
            ident = str(item.get("id"))
            need(ident not in seen, "外设 ID 重复")
            seen.add(ident)
            need(type(item.get("quantity")) is int and item["quantity"] == 1, "每条外设记录必须是独立实例 quantity=1，多只器件使用独立 ID")
            need(isinstance(item.get("function_ids"), list) and all(i in req_ids for i in item["function_ids"]), "外设功能关联无效")
            refs(item, ident, ("manufacturer",))
            signals = rows(item, "signals")
            for signal in signals:
                present(signal, ("name", "direction"), "外设信号")
                need("sharing" in signal and (signal["sharing"] is None or isinstance(signal["sharing"], str)), "信号必须声明 sharing（专线为 null）")
            names = [s.get("name") for s in signals]
            need(len(set(map(str, names))) == len(names), "同一外设信号名重复；多个器件请使用独立 ID")
        need(type(data.get("allow_module", False)) is bool, "allow_module 必须为布尔值")
    elif phase == "pins":
        mcu = data.get("mcu", {})
        if present(mcu, ("ref", "mpn", "package"), "MCU"):
            refs(mcu, "MCU", ("manufacturer",))
            spec = prior("sensors")
            if spec.get("target_mpn"):
                need(spec["target_mpn"].strip().upper() == mcu["mpn"].strip().upper(), "偏离已批准订购型号")
            if spec.get("target_series"):
                need(chips.series(spec["target_series"]) == chips.series(mcu["mpn"]), "偏离已批准芯片系列")
            need(mcu.get("bare_chip") is True or (mcu.get("bare_chip") is False and prior("sensors").get("allow_module") is True), "默认裸芯片；模组需要在已批准需求中明确允许")
        candidates = rows(data, "candidates", True)
        need(len(candidates) >= 2 or bool(data.get("single_candidate_reason")), "缺候选对比或单候选原因")
        for c in candidates:
            present(c, ("mpn", "package", "decision", "reason"), "候选")
            refs(c, "候选", ("manufacturer",))
        need(any(c.get("mpn") == mcu.get("mpn") and c.get("package") == mcu.get("package") for c in candidates), "推荐 MCU 不在候选表")
        budget = data.get("pin_budget", {})
        if not isinstance(budget, dict):
            budget = {}
        counts = [budget.get(k) for k in ("required_gpio", "available_gpio", "reserved_gpio")]
        if need(all(integer(n) for n in counts), "GPIO 预算须为非负整数"):
            need(counts[0] + counts[2] <= counts[1], "GPIO 需求与保留量超过可用资源")
        need(bool(budget.get("explanation")), "缺 GPIO 预算计数说明")
        pins = rows(data, "pins", True)
        pin_map = {}
        for pin in pins:
            present(pin, ("package_pin", "pin_name", "function"), "MCU 引脚")
            number = str(pin.get("package_pin"))
            need(number not in pin_map, "物理引脚重复: " + number)
            pin_map[number] = pin
            need("net" in pin and (pin["net"] is None or isinstance(pin["net"], str) and bool(pin["net"])), "引脚网络无效，NC 用 null")
            refs(pin, "引脚 " + number, ("manufacturer",))
        need(type(mcu.get("package_pin_count")) is int and mcu["package_pin_count"] == len(pins), "全部封装引脚（含 EP）未完整覆盖")
        peripherals = prior("sensors").get("sensors", []) + prior("sensors").get("other_peripherals", [])
        signals = {(p["id"], s["name"]): s for p in peripherals for s in p["signals"]}
        linked = {}
        assignments = {}
        for link in rows(data, "peripheral_links"):
            key = (str(link.get("peripheral_id")), str(link.get("signal")))
            need(key in signals and key not in linked, "外设信号映射未知或重复: " + str(key))
            linked[key] = link
            number = str(link.get("package_pin"))
            need(number in pin_map and link.get("net") and pin_map[number].get("net") == link.get("net"), "外设映射的 MCU 脚/网络不一致")
            if number in assignments:
                previous = assignments[number][0]
                sharing = signals.get(key, {}).get("sharing")
                need(bool(sharing) and sharing == signals.get(previous, {}).get("sharing"), "独占信号错误复用同一 MCU 引脚")
            assignments.setdefault(number, []).append(key)
        electrical.check_pins(mcu, pins, budget, assignments, signals, sources, source_text, need)
        need(set(linked) == set(signals), "外设信号未完整分配")
        if all(integer(n) for n in counts):
            need(counts[0] >= len(assignments), "GPIO 预算小于实际分配的独立物理脚数")
    elif phase == "circuit":
        approved = prior("mcu_pins")
        mcu = approved.get("mcu", {})
        need(data.get("mcu_mpn") == mcu.get("mpn") and bool(mcu.get("mpn")), "MCU 型号与已批准方案不同")
        blocks = rows(data, "design_blocks", True)
        for block in blocks:
            present(block, ("name", "status", "rationale"), "设计块")
            need(block.get("status") in ("required", "not_applicable"), "设计块状态无效")
            refs(block, "设计块", ("manufacturer",))
        bom = {}
        catalog_parts = {}
        for item in rows(data, "bom", True):
            present(item, ("ref", "mpn", "value", "ratings", "footprint", "lcsc"), "BOM")
            ref = str(item.get("ref"))
            need(ref not in bom, "BOM 位号重复: " + ref)
            bom[ref] = item
            need(bool(re.fullmatch(r"C[1-9][0-9]*", str(item.get("lcsc", "")))), "嘉立创编号缺失/无效: " + ref)
            refs(item, "BOM " + ref, ("lcsc",) if trial else ("manufacturer", "lcsc"))
            code = str(item.get("lcsc", ""))
            mpn = str(item.get("mpn", ""))
            need(catalog_parts.setdefault(code, mpn.casefold()) == mpn.casefold(),
                 f"同一嘉立创编号对应多个型号: {ref} {code}")
            supplier_ids = [sid for sid in item.get("source_ids", []) if sources.get(sid, {}).get("kind") == "lcsc"]
            need(any(catalog_match(source_text.get(sid, ""), code, mpn) for sid in supplier_ids),
                 f"嘉立创可读快照缺少同一条目的完整编号和型号: {ref} {code} / {mpn}")
            if ref == mcu.get("ref"):
                expected_pads = {str(p["package_pin"]).casefold() for p in approved.get("pins", [])}
                for sid in supplier_ids:
                    text = source_text.get(sid, "")
                    if not catalog_match(text, code, mpn):
                        continue
                    pads = re.findall(r"^pad (\S+)  ", text, re.MULTILINE)
                    if pads:
                        need(set(pads) == expected_pads and len(pads) == len(expected_pads),
                             "嘉立创 MCU 符号脚号与已批准封装不一致，检查 EP 和隐藏脚")
        components = {}
        actual = {}
        for comp in rows(data, "components", True):
            ref = str(comp.get("ref"))
            need(ref not in components, "元件位号重复")
            components[ref] = comp
            refs(comp, "元件 " + ref)
            comp_pins = rows(comp, "pins", True)
            need(type(comp.get("pin_count")) is int and comp["pin_count"] == len(comp_pins), "元件全部物理引脚未完整覆盖: " + ref)
            for pin in comp_pins:
                present(pin, ("number", "name"), "元件引脚")
                key = (ref, str(pin.get("number")))
                need(key not in actual, "元件物理引脚重复: " + str(key))
                need("net" in pin and (pin["net"] is None or isinstance(pin["net"], str) and bool(pin["net"])), "元件引脚缺 net/NC 说明")
                actual[key] = pin.get("net")
        need(set(bom) == set(components), "BOM 与元件位号未一一对应（包括所有 R/C）")
        need(mcu.get("ref") in bom and bom.get(mcu.get("ref"), {}).get("mpn") == mcu.get("mpn"), "BOM 中 MCU 缺失或型号不同")
        peripherals = prior("sensors").get("sensors", []) + prior("sensors").get("other_peripherals", [])
        mappings = rows(data, "peripheral_components")
        expected_peripherals = {p["id"]: p for p in peripherals}
        mapped = {}
        used_refs = {mcu.get("ref")}
        signal_nets = {(link["peripheral_id"], link["signal"]): link["net"]
                       for link in approved.get("peripheral_links", [])}
        for mapping in mappings:
            ident = mapping.get("peripheral_id")
            ref = mapping.get("ref")
            need(ident in expected_peripherals and ident not in mapped, "外围器件映射未知或重复")
            need(ref not in used_refs, f"位号复用: {ident} 须使用独立器件，不能重复使用 {ref}")
            used_refs.add(ref)
            mapped[ident] = ref
            need(ref in bom and bom.get(ref, {}).get("mpn") == expected_peripherals.get(ident, {}).get("mpn"), "BOM 遗漏/替换已确认传感器或外设")
        need(set(mapped) == set(expected_peripherals), "已确认传感器/外设没有全部落实到 BOM")
        # Compare the peripheral end as well as the MCU end of each approved connection.
        for ident, peripheral in expected_peripherals.items():
            ref = mapped.get(ident)
            pins = components.get(ref, {}).get("pins", [])
            names = {s["name"] for s in peripheral["signals"]}
            for pin in pins:
                if "signal" in pin:
                    need(pin["signal"] in names and (pin["name"] not in names or pin["name"] == pin["signal"]),
                         f"{ref} 第 {pin.get('number')} 脚的 signal 未声明或与引脚名冲突")
            for signal in peripheral["signals"]:
                name = signal["name"]
                expected = signal_nets.get((ident, name))
                matches = [p for p in pins if p.get("signal", p.get("name")) == name]
                label = f"{ident}.{name} ({ref})"
                if not need(len(matches) == 1, f"{label} 须对应唯一物理脚，多功能脚请填写 signal"):
                    continue
                pin = matches[0]
                need(bool(expected) and pin.get("net") == expected,
                     f"{label} 第 {pin.get('number')} 脚应接 {expected}，实际为 {pin.get('net') or 'NC'}")
        expected_mcu = {(mcu.get("ref"), str(p["package_pin"])): p.get("net") for p in approved.get("pins", [])}
        actual_mcu = {k: v for k, v in actual.items() if k[0] == mcu.get("ref")}
        need(actual_mcu == expected_mcu and bool(expected_mcu), "MCU 全部引脚/网络与已批准引脚方案不一致")
        electrical.check_circuit(approved, blocks, components, bom, prior("sensors").get("sensors"), need)
        if "power_domains" in data:
            domains = rows(data, "power_domains", True)
            for domain in domains:
                refs(domain, "电源域", ("manufacturer",))
            electrical.check_domains(domains, approved, components, need)
        represented = {}
        seen_nets = set()
        for net in rows(data, "nets", True):
            name = net.get("name")
            need(isinstance(name, str) and bool(name) and name not in seen_nets, "网络名无效或重复")
            seen_nets.add(str(name))
            endpoints = rows(net, "endpoints", True)
            need(len(endpoints) >= 2 or bool(net.get("single_endpoint_reason")), "单端悬空网络缺少解释: " + str(name))
            for endpoint in endpoints:
                key = (str(endpoint.get("ref")), str(endpoint.get("pin")))
                need(key in actual and actual[key] == name and key not in represented, "网络端点未知、重复或与元件不一致: " + str(key))
                represented[key] = name
        need(len(seen_nets) == len({n.casefold() for n in seen_nets}), "网表名称不能仅靠大小写区分")
        need(represented == {k: v for k, v in actual.items() if v is not None}, "网表未覆盖全部非 NC 端点或错误包含 NC")
    else:
        need(False, "未知设计校验阶段")
    return {"ready_for_review": not errors, "errors": errors, "checks": "结构、证据文件 hash、引脚角色与连接一致性；不证明来源真实性/电气正确性"}
