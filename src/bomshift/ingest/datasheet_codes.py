"""Decode only ordering layouts and conversions documented on the same PDF page."""
from decimal import Decimal
import re
import unicodedata


_ORDER = re.compile(r"\b(?:how to order|part numbering|ordering code)\b|型号表示法|编码规则", re.I)
_DIGITS = re.compile(
    r"(?:the )?first two digits are significant;? third digit denotes number of zeros"
    r"|2 significant digits plus number of zeros"
    r"|头两位数字为有效数 *字,第三位数字为 *0 *的个 *数", re.I)
_MAPPING = {
    "dielectric": (r"(?:[A-Z][0-9][A-Z]|NP0)", ""),
    "tolerance_pct": (r"\d+(?:\.\d+)?", "%"),
    "voltage_rating_v": (r"\d+(?:\.\d+)?", "V"),
}


def _mapped(field, code, section):
    """The same code letter can have different meanings in adjacent columns."""
    number, unit = _MAPPING[field]
    sign = "±?" if unit == "%" else ""
    pattern = rf"(?<!\w){code}(?:\s*[=:]\s*|\s+){sign}\s*({number})\s*{unit}(?!\w)"
    for match in re.finditer(pattern, section):
        yield field, code, match[1], unit, match[0].strip()


def _digits(code, section, unit):
    rule = _DIGITS.search(section)
    if not rule or not re.fullmatch(r"[0-9]{3}", code):
        return
    quote = section[:rule.end()] if rule.end() <= 200 else rule[0]
    # Superscript exponents are often flattened ("10×102"). Use the manual's
    # prose rule for the multiplier, never interpret the printed example as 102.
    amount = Decimal(code[:2]).scaleb(int(code[2]) - (12 if unit == "F" else 0))
    field = "value_base" if unit == "F" else "voltage_rating_v"
    yield field, code, format(amount.normalize(), "f"), unit, quote


def _mlcc_columns(mpn, page):
    """Consecutive size, dielectric, capacitance, tolerance, voltage and suffix columns."""
    model = re.fullmatch(r"([0-9]{4})([A-Z]{1,2})([0-9]{3})([A-Z])([0-9]{3})([A-Z])([A-Z])", mpn)
    if not model:
        return
    size, dielectric, capacitance, tolerance, voltage, terminal, package = model.groups()
    sections = []
    for heading in ("Size Code", "Dielectric Code", "Nominal Capacitance", "Capacitance Tolerance",
                    "Rated Voltage", "Terminal Material Styles", "Package Styles"):
        pos = page.casefold().find(heading.casefold())
        if pos < 0:
            return
        sections.append(page[:pos])
        page = page[pos:]
    _, sizes, media, values, tolerances, ratings, terminals = sections
    if not (re.search(rf"\b{size}\b", sizes) and re.search(rf"\b{terminal}\b", terminals)
            and re.search(rf"\b{package}\b", page)):
        return
    # The dielectric code is variable-width. Verify the entire token in its
    # own column before trusting the offsets of the remaining segments.
    matches = list(_mapped("dielectric", dielectric, media))
    if not matches:
        return
    yield from matches
    yield from _mapped("tolerance_pct", tolerance, tolerances)
    # Some manuals specify the pF scale in the adjacent capacitance tolerance note.
    if re.search(r"pF\b", values + tolerances) and not re.search(r"[nμum]F\b", values):
        yield from _digits(capacitance, values, "F")
    if re.search(r"\bV\b", ratings):
        yield from _digits(voltage, ratings, "V")


def _mlcc_numbered(mpn, page):
    """Infer segment widths from the numbered example, not a substring match."""
    sample = re.search(r"Part Numbering(?: System)? ((?:[A-Z0-9]+ ){4,24}?)(?=1 2 3 4\b)", page)
    if not sample or not re.fullmatch(r"[A-Z0-9]+", mpn):
        return
    widths = [len(token) for token in sample[1].split()]
    labels = " ".join(str(i) for i in range(1, len(widths) + 1))
    if sum(widths) != len(mpn) or not re.match(labels + r"\b", page[sample.end():]):
        return
    parts = {}
    for index, length in enumerate(widths, 1):
        parts[index], mpn = mpn[:length], mpn[length:]
    sections = {}
    for section in re.split(r"(?<!\S)(?=\d+\. [A-Z])", page[sample.end():]):
        if match := re.match(r"(\d{1,2})\. ([A-Z ]+?) CODE\b", section):
            if match[2] in sections:
                return
            sections[match[2]] = (parts.get(int(match[1])), section)
    for name in ("SERIES", "SIZE"):
        code, section = sections.get(name, (None, ""))
        if not code or not re.search(rf"\b{code}\s*=", section):
            return
    for name, field in (("DIELECTRIC", "dielectric"), ("TOLERANCE", "tolerance_pct"),
                        ("RATED VOLTAGE", "voltage_rating_v")):
        code, section = sections.get(name, (None, ""))
        if code:
            yield from _mapped(field, code, section)
    code, section = sections.get("CAPACITANCE", (None, ""))
    if code and re.search(r"pF\b", section) and not re.search(r"[nμum]F\b", section):
        yield from _digits(code, section, "F")


def _resistor(mpn, page):
    if not re.fullmatch(r"[0-9]{4}[A-Z0-9]{2}[A-Z][0-9]{4}[A-Z0-9]{3}", mpn):
        return
    if not re.search(r"Part No\. includes 14 codes\b", page, re.I):
        return
    layout = re.search(r"1st~4th codes: Part name\.(.*?)5th~6th codes: Power rating\."
                       r"(.*?)7th code: Tolerance\.(.*?)8th~11th codes: Resistance Value\.", page, re.I)
    if not layout or not re.search(rf"\b{mpn[:4]}\b", layout[1]) or not re.search(rf"\b{mpn[4:6]}\b", layout[2]):
        return
    mappings = list(_mapped("tolerance_pct", mpn[6], layout[3]))
    yield from mappings
    # The ≥5% series uses a different encoding. Don't apply the precision rule to it.
    if len(mappings) != 1 or Decimal(mappings[0][2]) > 2:
        return
    rule = re.search(r"≤2% series, 8th~10th codes are significant figures of the resistance,? "
                     r"and 11th code is the power of ten", page[layout.end():], re.I)
    if rule:
        code = mpn[7:11]
        if "11th codes listed" in page and not re.search(rf"\b{code[-1]}\s*=\s*10{code[-1]}\b", page):
            return
        yield "value_base", code, str(int(code[:3]) * 10 ** int(code[3])), "Ω", rule[0]


def code_candidates(mpn, category, pages):
    """Yield candidates for regular field and anchor checks, never catalog values."""
    if not mpn or category not in ("mlcc_cap", "resistor"):
        return
    for number, text in enumerate(pages, 1):
        page = " ".join(unicodedata.normalize("NFKC", text).split())
        if category == "resistor":
            decoders = (_resistor,)
        elif _ORDER.search(page):
            decoders = (_mlcc_columns, _mlcc_numbered)
        else:
            continue
        for decode in decoders:
            for key, code, value, unit, quote in decode(mpn, page):
                yield key, dict(value=value, unit=unit, page=number, quote=quote, evidence="MPN_CODE", code=code)
