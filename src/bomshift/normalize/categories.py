"""按完整分类名匹配，不从型号或描述猜测器件类型。"""
import re
from unicodedata import normalize

CAPS = {"mlcc_cap", "capacitor"}
PASSIVES = CAPS | {"resistor", "inductor"}
ICS = {"ic", "ldo", "buck", "mcu"}
DIODES = {"diode", "esd", "tvs"}

_NAMES = {
    "resistor": ("贴片电阻", "厚膜电阻", "薄膜电阻", "电阻", "resistors", "chip resistor",
                 "thick film resistor", "thin film resistor"),
    "mlcc_cap": ("贴片电容", "陶瓷电容", "多层陶瓷电容", "mlcc", "multilayer ceramic capacitors", "ceramic capacitor"),
    "capacitor": ("电容", "capacitors"),
    "inductor": ("贴片电感", "功率电感", "电感", "inductors", "chokes"),
    "ldo": ("线性稳压器", "线性稳压器(ldo)", "linear voltage regulators"),
    "buck": ("dc-dc", "降压", "开关稳压"),
    "mcu": ("单片机", "微控制器", "microcontrollers"),
    "led": ("发光二极管", "贴片led", "led indication - discrete"),
    "mosfet": ("mos", "场效应管", "mos管", "n-ch", "p-ch", "n-channel", "p-channel", "mosfets"),
    "bjt": ("transistor", "三极管", "npn", "pnp", "bipolar (bjt)"),
    "ferrite_bead": ("磁珠", "铁氧体磁珠", "ferrite bead", "ferrite beads"),
    "connector": ("端子", "排针", "排母", "xh", "jst", "header", "连接器", "connectors"),
    "crystal": ("晶振", "无源晶振", "石英晶体", "crystals"),
    "oscillator": ("有源晶振", "振荡器", "oscillators"),
    "optocoupler": ("光耦", "光电耦合器", "optocouplers"),
    "switch": ("按键", "轻触开关", "开关", "switches"),
    "diode": ("二极管", "diodes", "肖特基", "肖特基二极管", "schottky", "schottky diode", "schottky diodes",
              "齐纳", "齐纳二极管", "稳压二极管", "zener", "zener diode", "zener diodes", "rectifier",
              "整流二极管", "开关二极管", "switching diode", "switching diodes", "fast recovery", "快恢复二极管",
              "fast recovery diode", "bridge rectifier", "bridge rectifiers", "整流桥"),
    "esd": ("静电保护",),
    "tvs": (), "ic": (), "fuse": (), "safety_cap": (), "medical": (), "automotive": (),
}
_LOOKUP = {name: kind for kind, aliases in _NAMES.items() for name in (kind, *aliases)}


def normalize_category(raw: str | None) -> str:
    key = " ".join(normalize("NFKC", raw or "").casefold().split())
    return _LOOKUP.get(key, "unknown")


TIER1_AUTO = {"resistor", "mlcc_cap", "capacitor", "inductor", "ferrite_bead", "diode", "esd", "tvs",
              "led", "mosfet", "bjt", "transistor"}
TIER2_MANUAL = {"connector", "crystal", "oscillator", "optocoupler", "switch", "ic", "ldo", "buck",
                "mcu", "fuse", "safety_cap", "medical", "automotive"}
_PREFIXES = {
    "R": "resistor", "C": "mlcc_cap", "L": "inductor", "FB": "ferrite_bead", "LED": "led",
    "D": "diode", "TVS": "tvs", "ESD": "esd", "Q": "transistor", "J": "connector", "CN": "connector",
    "P": "connector", "Y": "crystal", "X": "crystal", "SW": "switch", "K": "switch", "U": "ic",
    "OK": "optocoupler", "OPT": "optocoupler", "F": "fuse",
}


def classify_scan_category(raw_category, ref="", value=""):
    """仅扫雷使用位号推断。显式未知类别不能回退到前缀。"""
    if raw_category and raw_category.strip():
        return normalize_category(raw_category)
    prefix = re.fullmatch(r"([A-Z]+)\d+[A-Z]?", ref.upper())
    kind = _PREFIXES.get(prefix[1], "unknown") if prefix else "unknown"
    if kind == "transistor":
        mos = re.search(r"\b(?:MOS(?:FET)?|[NP]-CH(?:ANNEL)?)\b", value, re.I)
        bjt = re.search(r"\b(?:BJT|NPN|PNP)\b", value, re.I)
        if bool(mos) != bool(bjt):
            return "mosfet" if mos else "bjt"
    return kind
