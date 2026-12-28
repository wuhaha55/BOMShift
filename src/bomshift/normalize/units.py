"""严格解析单个规格或带明确类别的阻容感规格串。无法唯一解释时给出 G22。"""

import re
from decimal import Decimal, Inexact, localcontext
from typing import NoReturn

from bomshift.schemas import DecisionEnvelope, ParsedSpecs, Verdict

_NUMBER = r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)"
_RESISTOR = re.compile(rf"({_NUMBER})\s*([RrKkMm]?)(Ω|[Oo][Hh][Mm][Ss]?)?")
_RKM = re.compile(r"([0-9]+)([RrKkM])([0-9]+)(?:Ω)?")
_REACTIVE = re.compile(rf"({_NUMBER})\s*([pnuµμm]?)([FfHh])")
_VOLTAGE = re.compile(rf"({_NUMBER})\s*([mkK]?)[Vv]")
_TOLERANCE = re.compile(rf"(?:±|\+/-)?({_NUMBER})%")
_DIELECTRICS = {"C0G", "NP0", "X7R", "X5R", "Y5V", "Z5U"}
_EXPONENT = {"": 0, "R": 0, "r": 0, "k": 3, "K": 3, "M": 6, "m": -3,
             "u": -6, "µ": -6, "μ": -6, "n": -9, "p": -12}
_PASSIVE = re.compile(r"(?:[RCL]-?)?((?!0000)[0-9]{4}|01005)")
# LED 封装只在字面 LED 前缀后跟既有规格尺寸时归一，不推广到其它未知前缀。
_LED_PACKAGE = re.compile(r"LED[-_ ]?((?!0000)[0-9]{4}|01005)")
_IC = re.compile(r"(LQFP|TQFP|QFP|MSOP|SOT|SOP|SSOP|TSSOP|SOIC|QFN|DFN|DIP|BGA)[ -]?([1-9][0-9]*(?:-[1-9][0-9]*)?)")


class UnitParseError(ValueError):
    """失败包含可直接序列化的待核结果，不返回猜测值。"""

    def __init__(self, raw: object, field: str, line: int | None):
        reason = f"G22 无法唯一解析 {field} 原文 {raw!r}"
        self.decision = DecisionEnvelope(
            verdict=Verdict.INSUFFICIENT_EVIDENCE,
            insufficient_gates=("G22",),
            reasons=(reason,),
            source_line=line,
            missing_fields=(field,),
            next_action="请核对原始行、器件类别及数据手册，给出唯一且带单位的规格或明确封装名。",
        )
        super().__init__(reason)


def _fail(raw: object, field: str, line: int | None) -> NoReturn:
    raise UnitParseError(raw, field, line)


def _text(raw: str, field: str, line: int | None) -> str:
    if not isinstance(raw, str) or not raw.strip():
        _fail(raw, field, line)
    return raw.strip().replace("Ω", "Ω")


def _scaled(digits: str, prefix: str) -> Decimal:
    # 构造十进制科学记数值，避免乘法受调用者的精度上下文影响。
    return Decimal(f"{digits}e{_EXPONENT[prefix]}")


def parse_resistance(raw: str, *, line: int | None = None) -> Decimal:
    """返回 Ω。接受 0R、10K、10kΩ、4K7、10MΩ，裸 M/m 与无单位数字均不猜。"""
    text = _text(raw, "resistance", line)
    if match := _RKM.fullmatch(text):
        whole, mark, fraction = match.groups()
        return _scaled(f"{whole}.{fraction}", mark)
    if match := _RESISTOR.fullmatch(text):
        digits, mark, unit = match.groups()
        if (unit and mark not in {"R", "r"}) or (not unit and mark in {"R", "r", "K", "k"}):
            return _scaled(digits, mark)
    _fail(raw, "resistance", line)


def _reactive(raw: str, unit: str, line: int | None) -> Decimal:
    field = "capacitance" if unit == "F" else "inductance"
    text = _text(raw, field, line)
    if unit == "F" and re.fullmatch(r"[1-9][0-9][0-9]", text):
        # 电容三位码 (pF)。8、9 分别表示 ×0.01、×0.1。
        multiplier = int(text[-1])
        if multiplier >= 8:
            multiplier -= 10
        return Decimal(f"{text[:2]}e{multiplier - 12}")
    if match := _REACTIVE.fullmatch(text):
        digits, prefix, suffix = match.groups()
        value = _scaled(digits, prefix)
        if suffix.upper() == unit and value > 0:
            return value
    _fail(raw, field, line)


def parse_capacitance(raw: str, *, line: int | None = None) -> Decimal:
    """返回 F。只有在明确的电容上下文中才接受三位码。"""
    return _reactive(raw, "F", line)


def parse_inductance(raw: str, *, line: int | None = None) -> Decimal:
    """返回 H。"""
    return _reactive(raw, "H", line)


def parse_voltage(raw: str, *, line: int | None = None) -> Decimal:
    """返回额定耐压 V，禁止从网络名、工作电压或无单位数字推断。"""
    text = _text(raw, "voltage_rating_v", line)
    if match := _VOLTAGE.fullmatch(text):
        value = _scaled(*match.groups())
        if value > 0:
            return value
    _fail(raw, "voltage_rating_v", line)


_METRIC = {"0201": "0603", "0402": "1005", "0603": "1608", "0805": "2012",
           "1206": "3216", "1210": "3225", "2010": "5025", "2512": "6332"}


def passive_package(text: str) -> str | None:
    name, sep, suffix = text.strip().upper().partition("_")
    match = _PASSIVE.fullmatch(name)
    if not match or (sep and (_METRIC.get(match[1]) is None or suffix != _METRIC[match[1]] + "METRIC")):
        return None
    return match[1]


def normalize_footprint(raw: str, *, line: int | None = None) -> str:
    """只归一化名称，绝不据此判断焊盘、宽度或引脚兼容。"""
    text = _text(raw, "footprint", line).upper()
    if match := _LED_PACKAGE.fullmatch(text):
        return match[1]
    if package := passive_package(text):
        return package
    if re.fullmatch(
        r"HC-49S-SMD|SMD[1-9][0-9]*-[1-9][0-9]*P|HEADER-[12]X[1-9][0-9]*"
        r"|KEY-SMD_[1-9][0-9]*P|MC-306|HC-49S-[1-9][0-9]*P"
        r"|HDR-TH_[1-9][0-9]*P(?:-P[0-9]+(?:\.[0-9]+)?)?|TYPE-C-TH-[1-9][0-9]*PIN", text
    ):
        return text
    if match := _IC.fullmatch(text):
        return f"{match[1]}-{match[2]}"
    _fail(raw, "footprint", line)


_PARSERS = {
    "resistor": (parse_resistance, "Ω"),
    "capacitor": (parse_capacitance, "F"),
    "mlcc_cap": (parse_capacitance, "F"),
    "inductor": (parse_inductance, "H"),
}


def spec_tokens(raw: str, *, line: int | None = None) -> list[str]:
    text = _text(raw, "raw_value", line)
    # 分数功率与 +/- 公差内的斜杠属于单位表达式，不能拆分。
    text = text.replace("+/-", "±")
    text = re.sub(r"(?<!\d)/|/(?!\d+\s*[Ww]\b)", ",", text)
    fields = re.split(r"[,，;；]", text)
    if not all(field.strip() for field in fields):
        _fail(raw, "raw_value", line)
    text = " ".join(fields)
    text = re.sub(r"(?<=\d)\s+(?=(?:[pnuµμm]?[FfHh]|[mkK]?[Vv]|[KkMm]?Ω|m?[Ww]|%)(?:\s|$))", "", text)
    return text.split()


def parse_specs(raw: str, category: str, *, line: int | None = None) -> ParsedSpecs:
    """解析如 100nF 16V X7R ±10% 的完整字段。缺项保留 None，供 G21 检查。"""
    if category not in _PARSERS:
        _fail(raw, "category", line)
    parse_value, unit = _PARSERS[category]
    first, *rest = spec_tokens(raw, line=line)
    nominal = parse_value(first, line=line)
    extra = {}
    for token in rest:
        if _VOLTAGE.fullmatch(token):
            key, value = "voltage_rating_v", parse_voltage(token, line=line)
        elif unit == "Ω" and (match := re.fullmatch(rf"({_NUMBER})(m?)[Ww]", token)):
            key, value = "power_rating_w", _scaled(*match.groups())
            if value <= 0:
                _fail(raw, key, line)
        elif unit == "Ω" and (match := re.fullmatch(r"([1-9]\d*)/([1-9]\d*)[Ww]", token)):
            key = "power_rating_w"
            with localcontext() as ctx:
                ctx.traps[Inexact] = True
                try:
                    value = Decimal(match[1]) / Decimal(match[2])
                except Inexact:
                    _fail(raw, key, line)
        elif unit == "F" and token.upper() in _DIELECTRICS:
            key, value = "dielectric", token.upper()
        elif match := _TOLERANCE.fullmatch(token):
            key, value = "tolerance_pct", Decimal(match[1])
        else:
            _fail(raw, "raw_value", line)
        if key in extra:
            _fail(raw, key, line)
        extra[key] = value
    return ParsedSpecs(category=category, value_base=nominal, unit=unit, **extra)
