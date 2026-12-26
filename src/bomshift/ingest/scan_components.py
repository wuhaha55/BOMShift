"""扫雷专用参数桶。只比较 BOM 明示的要求，缺失或无法解释的要求不放行。"""
import re
from decimal import Decimal

from bomshift.normalize.units import passive_package

_FAMILIES = {
    "Inductors (SMD)": "inductor", "Ferrite Beads": "ferrite_bead",
    "LED Indication - Discrete": "led", "Schottky Diodes": "schottky",
    "Switching Diodes": "switching", "Diodes - General Purpose": "rectifier",
    "Fast Recovery / High Efficiency Diodes": "fast", "Bridge Rectifiers": "bridge",
    "Zener Diodes": "zener", "MOSFETs": "mosfet", "Bipolar (BJT)": "bjt",
}
_DIODE_TYPES = {
    "schottky": ("schottky", "肖特基"), "switching": ("switching", "开关"),
    "bridge": ("bridge rectifier", "整流桥"), "fast": ("fast recovery", "快恢复"),
    "rectifier": ("rectifier", "整流"), "zener": ("zener", "齐纳", "稳压"),
}
_FIELDS = {
    "inductor": {"H": "Inductance", "A": "Current Rating", "sat": "Saturation Current", "Ω": "DC Resistance(DCR)"},
    "ferrite_bead": {"Z": "Impedance @ Frequency", "A": "Current Rating", "Ω": "DC Resistance(DCR)"},
    "led": {"vf": "Voltage - Forward(Vf)", "A": "Test Current", "W": "Power(Watts)"},
    "diode": {"V": "Voltage - DC Reverse(Vr)", "A": "Current - Rectified",
              "vf": "Voltage - Forward(Vf@If)", "W": "Pd - Power Dissipation"},
    "zener": {"vz": "Zener Voltage(Nom)", "W": "Pd - Power Dissipation"},
    "esd": {"V": "Reverse Stand-Off Voltage (Vrwm)", "clamp": "Clamping Voltage",
            "F": "Junction Capacitance", "A": "Peak Pulse Current (Ipp)", "W": "Peak Pulse Power Dissipation (Ppp)"},
    "mosfet": {"V": "Drain to Source Voltage", "A": "Current - Continuous Drain(Id)",
               "Ω": "RDS(on)", "vgs": "Vgs", "W": "Pd - Power Dissipation"},
    "bjt": {"V": "Collector - Emitter Voltage VCEO", "A": "Current - Collector(Ic)",
            "W": "Pd - Power Dissipation"},
}
_FIELDS["tvs"] = _FIELDS["esd"]
_EXP = {"": 0, "p": -12, "n": -9, "u": -6, "µ": -6, "μ": -6, "m": -3, "k": 3, "M": 6, "G": 9}
_UNITS = {"sat": "A", "vgs": "V", "vf": "V", "vz": "V", "clamp": "V", "Z": "Ω"}
_PACKAGES = {}
for short, long in (("SMA", "DO-214AC"), ("SMB", "DO-214AA"), ("SMC", "DO-214AB")):
    for alias in (short, long, f"{short}({long})", f"{long}({short})"):
        _PACKAGES[alias] = short


def footprint(raw):
    name = raw.strip().upper()
    if name in _PACKAGES:
        return _PACKAGES[name]
    if re.fullmatch(r"(?:SOD|SOT)-?\d+[A-Z]*(?:-\d+L?)?|DFN\d+-\d+L?|ABS", name):
        return re.sub(r"^(SOD|SOT)-?", r"\1-", name)
    return passive_package(name) if not name.startswith(("R", "C")) else None


def quantity(text, unit):
    match = re.fullmatch(r"(\d*\.?\d+)([pnuµμmkMG]?)" + unit, text)
    if not match:
        raise ValueError(text)
    return Decimal(match[1] + "e" + str(_EXP[match[2]]))


def measurement(key, text):
    value, sep, condition = text.partition("@")
    unit = _UNITS.get(key, key)
    if key == "vgs":
        value = value.removeprefix("±")
    if key == "vf" and "~" in value:
        low, value = value.split("~")
        if quantity(low, unit) > quantity(value, unit):
            raise ValueError(text)
    result = {key: quantity(value, unit)}
    if key == "Z" or sep:
        target = {"Z": "Hz", "vf": "A", "Ω": "V"}.get(key)
        if not target:
            raise ValueError(text)
        result[key + "_at"] = quantity(condition, target)
    return result


def parse_component(subcategory, attrs, item):
    family = _FAMILIES.get(subcategory)
    if subcategory == "ESD And Surge Protection (TVS/ESD)":
        family = str(attrs.get("Type")).lower()
        if family not in ("esd", "tvs"):
            return None
    if not family:
        return None
    kind = "diode" if family in _DIODE_TYPES else family
    parsed = {"family": family}
    issues = item["parse_notes"] = []
    if kind in ("mosfet", "bjt"):
        polarity = str(attrs.get("Type" if kind == "mosfet" else "type")).upper()
        allowed = ("N-CHANNEL", "P-CHANNEL") if kind == "mosfet" else ("NPN", "PNP")
        number = str(attrs.get("Number", "")).strip().upper()
        if polarity not in allowed or (number and number not in ("1", "1 " + polarity, "1X" + polarity)):
            issues.append("极性或单管结构不明确")
            return None
        parsed["polarity"] = polarity
    if kind == "led":
        parsed["color"] = attrs.get("Illumination Color", "").casefold()
    for key, label in _FIELDS["zener" if family == "zener" else kind].items():
        raw = attrs.get(label)
        try:
            parsed.update(measurement(key, str(raw)))
        except ValueError:
            issues.append(f"{label} 缺失或格式不明确")
    required = {"inductor": "H", "ferrite_bead": "Z", "led": "vf", "zener": "vz"}.get(family, "V")
    if required not in parsed:
        return None
    return kind, parsed


_COLORS = {"红": "red", "绿": "green", "白": "white", "黄": "yellow", "蓝": "blue",
           "red": "red", "green": "green", "white": "white", "yellow": "yellow", "blue": "blue"}
_LABELS = {"vf": "vf", "vr": "V", "vds": "V", "vceo": "V", "vrwm": "V", "vgs": "vgs", "isat": "sat",
           "id": "A", "ic": "A", "ipp": "A", "pd": "W", "ppp": "W", "dcr": "Ω", "rds(on)": "Ω",
           "clamp": "clamp", "vz": "vz"}


def requirements(kind, row):
    text = row["value"]
    family = kind
    if kind == "diode":
        label = (row["category"] + " " + text).lower().replace("bridge rectifier", "整流桥")
        families = [k for k, names in _DIODE_TYPES.items() if any(
            name in label if not name.isascii() else re.search(r"\b" + name + r"\b", label) for name in names)]
        if len(families) != 1:
            raise ValueError("需唯一二极管子类型")
        family = families[0]
        for name in _DIODE_TYPES[family]:
            text = re.sub(r"\b" + name + r"\b" if name.isascii() else name, " ", text, flags=re.I)
    if family not in _FIELDS and family not in _DIODE_TYPES:
        raise ValueError("需明确管型与极性")
    limits = {"family": family}
    if kind in ("mosfet", "bjt"):
        text = row["category"] + " " + text
    for k, suffix in (("volts", "V"), ("watts", "W"), ("amps", "A"), ("dcr", "Ω")):
        if row[k]:
            text += " " + row[k] + (suffix if re.fullmatch(r"\d*\.?\d+", row[k]) else "")
    if kind == "mosfet" and row["rds"]:
        text += " RDS(on)=" + row["rds"]
    if kind in ("led", "diode") and row["vf"]:
        text += " Vf=" + row["vf"]
    if kind == "led" and row["color"]:
        limits["color"] = _COLORS.get(row["color"].casefold(), row["color"].casefold())
    allowed = _FIELDS["zener" if family == "zener" else kind]
    for token in re.split(r"[\s,，;]+", text.strip()):
        word = token.casefold()
        if not token or word in (kind, "diode", "二极管", "mos", "三极管", "transistor"):
            continue
        if word in ("n-ch", "p-ch", "n-channel", "p-channel", "npn", "pnp"):
            value = word.upper().replace("-CH", "-CHANNEL") if word.endswith("-ch") else word.upper()
            fields = {"polarity": value}
        elif kind == "led" and word in _COLORS:
            fields = {"color": _COLORS[word]}
        else:
            label, eq, raw = token.rpartition("=")
            key = _LABELS.get(label.lower()) if eq else raw.split("@")[0][-1:]
            if not eq and key == "V":
                key = {"led": "vf", "zener": "vz"}.get(family, key)
            if kind == "ferrite_bead" and key == "Ω" and "@" in raw:
                key = "Z"
            if key not in allowed:
                raise ValueError("未识别规格 " + token)
            fields = measurement(key, raw)
        for k, v in fields.items():
            if limits.setdefault(k, v) != v:
                raise ValueError("规格冲突 " + k)
    required = {"inductor": ("H",), "ferrite_bead": ("Z",), "zener": ("vz",),
                "mosfet": ("polarity", "V", "A"), "bjt": ("polarity", "V", "A"),
                "led": ("vf", "A"), "tvs": ("V",), "esd": ("V",)}.get(family, ("V", "A"))
    if not all(k in limits for k in required):
        raise ValueError("关键参数不足：" + "、".join(required))
    return limits


def matches(attrs, limits):
    for key, value in limits.items():
        # 条件额定值只在测试点相同时可比较，不能把缺失的测试点当成任意条件。
        if key in ("Ω", "vf") and attrs.get(key + "_at") != limits.get(key + "_at"):
            return False
        if key not in attrs:
            return False
        if key in ("Ω", "vf", "F", "clamp"):
            if attrs[key] > value:
                return False
        elif key in ("A", "V", "sat", "vgs", "W"):
            if attrs[key] < value:
                return False
        elif attrs[key] != value:
            return False
    return True
