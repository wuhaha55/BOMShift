"""按完整分类名匹配，不从型号或描述猜测器件类型。"""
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
    "diode": ("二极管", "肖特基二极管", "开关二极管", "diodes"),
    "esd": ("静电保护",),
    "tvs": (), "ic": (), "fuse": (), "safety_cap": (), "medical": (), "automotive": (),
}
_LOOKUP = {name: kind for kind, aliases in _NAMES.items() for name in (kind, *aliases)}


def normalize_category(raw: str | None) -> str:
    key = " ".join(normalize("NFKC", raw or "").casefold().split())
    return _LOOKUP.get(key, "unknown")
