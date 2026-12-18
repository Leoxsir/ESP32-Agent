"""Espressif SoC selector snapshot. Catalogue GPIO totals are upper bounds, never pin maps."""
import re

SOURCE = "https://www.espressif.com/products/socs"
# Each order code explicitly selects its document, including SiP and ESP868x parts.
# MPN: (document key, GPIO, integrated flash MB, PSRAM MB, package, catalogue notice)
MODELS = {
    "ESP32-S31NRV16": ("ESP32-S31", 60, None, 16, "QFN 8x8", ""),
    "ESP32-S31NRV32": ("ESP32-S31", 60, None, 32, "QFN 8x8", ""),
    "ESP32-S3": ("ESP32-S3", 45, None, None, "QFN 7x7", ""),
    "ESP32-S3R8": ("ESP32-S3", 45, None, 8, "QFN 7x7", ""),
    "ESP32-S3FN8": ("ESP32-S3", 45, 8, None, "QFN 7x7", ""),
    "ESP32-S3FH4R2": ("ESP32-S3", 45, 4, 2, "QFN 7x7", ""),
    "ESP32-S3R16V": ("ESP32-S3", 45, None, 16, "QFN 7x7", ""),
    "ESP32-S3RH2": ("ESP32-S3", 45, None, 2, "QFN 7x7", ""),
    "ESP32-S3-PICO-1-N8R2": ("ESP32-S3-PICO-1", 39, 8, 2, "LGA 7x7", ""),
    "ESP32-S3-PICO-1-N8R8": ("ESP32-S3-PICO-1", 39, 8, 8, "LGA 7x7", ""),
    "ESP32-S2": ("ESP32-S2", 43, None, None, "QFN 7x7", ""),
    "ESP32-S2R2": ("ESP32-S2", 43, None, 2, "QFN 7x7", ""),
    "ESP32-S2FH4": ("ESP32-S2", 43, 4, None, "QFN 7x7", ""),
    "ESP32-S2FN4R2": ("ESP32-S2", 43, 4, 2, "QFN 7x7", ""),
    "ESP32-P4NRW16X": ("ESP32-P4", 55, None, 16, "QFN 10x10", ""),
    "ESP32-P4NRW32X": ("ESP32-P4", 55, None, 32, "QFN 10x10", ""),
    "ESP32-P4NRW16": ("ESP32-P4", 55, None, 16, "QFN 10x10", ""),
    "ESP32-P4NRW32": ("ESP32-P4", 55, None, 32, "QFN 10x10", ""),
    "ESP32-C6": ("ESP32-C6", 30, None, None, "QFN 5x5", ""),
    "ESP32-C6FH4": ("ESP32-C6", 22, 4, None, "QFN 5x5", ""),
    "ESP32-C6FH8": ("ESP32-C6", 22, 8, None, "QFN 5x5", ""),
    "ESP32-C61HR2": ("ESP32-C61", 30, None, 2, "QFN 5x5", ""),
    "ESP32-C61HF4": ("ESP32-C61", 30, 4, None, "QFN 5x5", ""),
    "ESP32-C61HR8": ("ESP32-C61", 30, None, 8, "QFN 5x5", ""),
    "ESP32-C61HF8R8LA": ("ESP32-C61", 30, 8, 8, "LGA 5x5", "Sample"),
    "ESP32-C5NF8R2LA": ("ESP32-C5", 29, 8, 2, "LGA 6x6", "Sample"),
    "ESP32-C5HR8": ("ESP32-C5", 29, None, 8, "QFN 6x6", ""),
    "ESP32-C5HF4": ("ESP32-C5", 29, 4, None, "QFN 6x6", ""),
    "ESP32-C5HR2": ("ESP32-C5", 29, None, 2, "QFN 6x6", ""),
    "ESP32-C3": ("ESP32-C3", 22, None, None, "QFN 5x5", ""),
    "ESP32-C3FH4": ("ESP32-C3", 22, 4, None, "QFN 5x5", ""),
    "ESP32-C3FH4X": ("ESP32-C3", 16, 4, None, "QFN 5x5", ""),
    "ESP32-C3FN4": ("ESP32-C3", 22, 4, None, "QFN 5x5", "EOL"),
    "ESP32-C3FH8X": ("ESP32-C3", 22, 8, None, "QFN 5x5", ""),
    "ESP8685H4": ("ESP8685", 15, 4, None, "QFN 4x4", ""),
    "ESP8684H2X": ("ESP8684", 14, 2, None, "QFN 4x4", ""),
    "ESP8684H4X": ("ESP8684", 14, 4, None, "QFN 4x4", ""),
    "ESP32-E22": ("ESP32-E22", 41, None, None, "QFN 9x9", ""),
    "ESP32-H4HR2": ("ESP32-H4", 40, None, 2, "QFN 6x6", ""),
    "ESP32-H4HF4": ("ESP32-H4", 40, 4, None, "QFN 6x6", ""),
    "ESP32-H21HF4": ("ESP32-H21", 19, 4, None, "QFN 4x4", ""),
    "ESP32-H2FH2S": ("ESP32-H2", 19, 2, None, "QFN 4x4", ""),
    "ESP32-H2FH4S": ("ESP32-H2", 19, 4, None, "QFN 4x4", ""),
    "ESP32-D0WD-V3": ("ESP32", 34, None, None, "QFN 5x5", ""),
    "ESP32-D0WDRH2-V3": ("ESP32", 34, None, 2, "QFN 5x5", ""),
    "ESP32-U4WDH": ("ESP32", 34, 4, None, "QFN 5x5", ""),
    "ESP32-PICO-V3": ("ESP32-PICO", 31, 4, None, "LGA 7x7", ""),
    "ESP32-PICO-V3-02": ("ESP32-PICO", 29, 8, 2, "LGA 7x7", ""),
    "ESP32-PICO-D4": ("ESP32-PICO", 34, 4, None, "LGA 7x7", ""),
    "ESP32-S0WD": ("ESP32", 34, None, None, "QFN 5x5", ""),
    "ESP32-D0WDQ6-V3": ("ESP32", 34, None, None, "QFN 6x6", ""),
    "ESP32-D0WDQ6": ("ESP32", 34, None, None, "QFN 6x6", ""),
    "ESP32-D0WD": ("ESP32", 34, None, None, "QFN 5x5", ""),
}

# Extra names can select a document but do not establish an orderable variant.
ALIASES = {
    "ESP32-C2": "ESP8684", "ESP8684H2": "ESP8684", "ESP8684H4": "ESP8684",
    "ESP32-D0WDR2-V3": "ESP32", "ESP32-S2FH2": "ESP32-S2",
    "ESP32-S3R2": "ESP32-S3", "ESP32-S3R8V": "ESP32-S3",
    "ESP32-S31NRV8": "ESP32-S31", "ESP32-C3FH4AZ": "ESP32-C3",
    "ESP32-C61NF8R8LA": "ESP32-C61",
}
FAMILIES = sorted({row[0] for row in MODELS.values()})
PDFS = {
    family: "https://documentation.espressif.com/" + family.lower()
    + ("_series" if family == "ESP32-PICO" else "") + "_datasheet_en.pdf"
    for family in FAMILIES if family not in {"ESP32-H4", "ESP32-H21", "ESP32-E22"}
}


def document_key(model):
    name = model.strip().upper() if isinstance(model, str) else ""
    return MODELS[name][0] if name in MODELS else ALIASES.get(name, name)


def series(model):
    key = document_key(model)
    return {"ESP8684": "ESP32-C2", "ESP8685": "ESP32-C3", "ESP32-PICO": "ESP32",
            "ESP32-S3-PICO-1": "ESP32-S3"}.get(key, key)


def matches_title(text, key):
    return bool(re.search(r"(?<![A-Z0-9-])" + re.escape(key) + r"(?![A-Z0-9-])", text.upper()))


def select(query=""):
    if not isinstance(query, str) or len(query) > 80:
        raise ValueError("请填写系列或订购型号")
    name = query.strip().upper()
    items = []
    for mpn, (group, gpio, flash, ram, package, notice) in MODELS.items():
        if name and not (name == mpn or name == group or name == series(group)):
            continue
        items.append(dict(mpn=mpn, series=series(group), family=group, gpio_max=gpio, flash_mb=flash,
                          psram_mb=ram, package=package, notice=notice, manual=PDFS.get(group)))
    return dict(items=items, source=SOURCE, exact=name in MODELS,
                note="目录总量不代表可用 GPIO。未列出的订购型号可按厂商资料单独核验，不套用其他芯片。")


def describe(query):
    result = select(query)
    lines = ["乐鑫 SoC 目录 · GPIO 总数 / Flash / PSRAM（MB） / 封装"]
    for row in result["items"]:
        lines.append(" · ".join(filter(None, [row["mpn"], str(row["gpio_max"]), str(row["flash_mb"] or "—"),
                                str(row["psram_mb"] or "—"), row["package"],
                                row["notice"] or "", "可下载手册" if row["manual"] else "需导入手册"])))
    if not result["items"]:
        lines.append("本地目录未收录该型号，请用 /parts 回查并导入厂商资料。")
    return "\n".join(lines + [result["note"], SOURCE])
