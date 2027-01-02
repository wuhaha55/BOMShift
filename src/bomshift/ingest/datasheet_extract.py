"""Anchored PDF extraction. Model output stays separate from engineering snapshots."""
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
import hashlib
from http.client import HTTPException
from io import BytesIO
import json
import os
from pathlib import Path
import re
import unicodedata

from bomshift.agent.orchestrator import OpenAICompatModel, unique_json_pairs
from bomshift.normalize import units
from bomshift.schemas import CatalogPart, Specs
from .basic_matcher import index, mirror_part
from .datasheet_codes import code_candidates
from .datasheet_prompt import PROMPT_VERSION, SYSTEM, USER
from .datasheet_tables import recover_tables

SCHEMA = "bomshift.datasheet_draft.v1"
DRAFT = "DATASHEET_AI_DRAFT"
_TEMPS = dict(temp_min_c="℃", temp_max_c="℃", tolerance_pct="%", voltage_rating_v="V")
_DIODE = dict(forward_voltage_v="V", current_rating_a="A", voltage_rating_v="V", power_rating_w="W")
FIELDS = {
    "resistor": dict(value_base="Ω", power_rating_w="W", tempco_ppm="ppm/℃", **_TEMPS),
    "mlcc_cap": dict(value_base="F", dielectric="", **_TEMPS),
    "inductor": dict(value_base="H", saturation_current_a="A", current_rating_a="A", dcr_ohm="Ω"),
    "diode": _DIODE, "led": _DIODE,
}
_PARSERS = {"Ω": units.parse_resistance, "F": units.parse_capacitance,
            "H": units.parse_inductance, "V": units.parse_voltage}
_PREFIX = {"": 0, "p": -12, "n": -9, "μ": -6, "u": -6, "m": -3, "k": 3, "K": 3, "M": 6, "G": 9}
_DIELECTRIC = re.compile(r"\b(?:X5R|X7R|X6S|X8R|C0G|NP0|Y5V|Z5U)\b")
_NUMBER = re.compile(r"(?<![\w.+-])([+-]?(?:\d+/\d+|(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?))"
                     r"(?![\d.])\s*(?:([pnuμmkKMG]?)(Ω|[Oo]hms?|F|H|V|W|A|%|ppm/°C|°C)(?!\w)|(?![a-zA-ZΩμ%°]))")
# Symbol-font Omega, plus/minus and degree signs in legacy PDF text layers.
_PUNCT = str.maketrans("‐‑‒–—−“”‘’\uf057\uf0b1\uf0b0", "------\"\"''Ω±°")


def _draft_fields(allowed):
    # FIELDS 也是人工评测模板的固定字段集。草稿另支持二极管和 LED 温度。
    if allowed == _DIODE:
        return dict(allowed, temp_min_c="℃", temp_max_c="℃")
    return allowed


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).translate(_PUNCT).split())


def _page_text(page):
    text = page.extract_text() or ""
    # Some product tables serialize a whole column of part numbers before any values.
    models = re.findall(r"(?m)^([A-Z]{2,}\d[A-Z0-9-]{6,})[ \t]*$", text)
    if len(models) >= 5 and re.search(r"Rated\s+Voltage", text, re.I):
        layout = page.extract_text(extraction_mode="layout")
        rows = [re.sub(r"[\x00-\x20]+", " ", line.strip()) for line in layout.splitlines()]
        aligned = {token for row in rows if "%" in row for token in row.split()}
        if aligned.issuperset(models):
            return "\n".join(rows)
    return text


def pdf_pages(raw):
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("请先安装 bomshift[extract]") from exc
    try:
        pages = [_page_text(p) for p in PdfReader(BytesIO(raw)).pages]
    except Exception as exc:
        raise ValueError("PDF 无法读取或提取文本") from exc
    if not any(page.strip() for page in pages):
        raise ValueError("NO_TEXT_LAYER: PDF 无文本层，仅支持对文本表格局部补读")
    return recover_tables(raw, pages)


def _invalid(token):
    raise ValueError(f"非法 JSON 常量 {token}")


def _json(raw):
    return json.loads(raw, object_pairs_hook=unique_json_pairs, parse_constant=_invalid)


def _request(client, key, payload, timeout):
    conn = client.connection(client.host, client.port, timeout=timeout)
    try:
        conn.request("POST", client.path, json.dumps(payload).encode(),
                     {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status in (408, 429) or response.status >= 500:
            raise OSError(f"抽参服务 HTTP {response.status}")
        if response.status != 200:
            raise ValueError(f"抽参服务 HTTP {response.status}")
        return response.read()
    except HTTPException as exc:
        raise OSError("抽参服务响应异常") from exc
    finally:
        conn.close()


def _chunks(pages, budget):
    """Keep original page numbers. Repeat the last page when the next pair fits."""
    if budget < 1000:
        raise ValueError("器件提示过长，无法分页")
    block = {}
    size = 0
    for i, page in enumerate(pages, 1):
        header = len(f"=== PAGE {i} ===\n") + 1
        cost = header + len(page)
        if block and (len(block) == 6 or size + cost > budget):
            yield block
            last = i - 1
            size = len(block[last]) + len(f"=== PAGE {last} ===\n") + 1
            if size + cost <= budget:
                block = {last: block[last]}
            else:
                # 两页无法同时放下，用前页尾和后页首连接，完整正文仍分别发送。
                yield {last: block[last][-200:], i: page[:200]}
                block, size = {}, 0
        if cost <= budget:
            block[i] = page
            size += cost
            continue
        limit = budget - header
        start = 0
        while len(page) - start > limit:
            end = start + limit
            newline = page.rfind("\n", start + limit // 2, end)
            if newline >= 0:
                end = newline + 1
            yield {i: page[start:end]}
            start = end - 200
        block = {i: page[start:]}
        size = header + len(block[i])
    if block:
        yield block


def ask(lcsc, mpn, category, pages, timeout=120, *, selector=""):
    if timeout <= 0:
        raise ValueError("--timeout 必须为正数")
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL"):
        if not os.getenv(name, "").strip():
            raise ValueError(f"缺少环境变量 {name}")
    client = OpenAICompatModel(os.environ["OPENAI_MODEL"], os.environ["OPENAI_BASE_URL"])
    prefix = USER.format(lcsc=lcsc, mpn=mpn or "", category=category, pages="", selector=selector)
    for block in _chunks(pages, 30000 - len(prefix) - len(SYSTEM)):
        text = "\n".join(f"=== PAGE {i} ===\n{page}" for i, page in block.items())
        # Broken PDF fonts may emit raw controls that make copied JSON invalid.
        # Keep the original block for verification so substitutions cannot be evidence.
        text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "�", text.translate(_PUNCT))
        try:
            answer = _ask_block(client, prefix + text, timeout)
        except ValueError as exc:
            raise ValueError(f"第 {min(block)}–{max(block)} 页：{exc}") from exc
        yield client.model, {i: normalize(page) for i, page in block.items()}, answer


def _ask_block(client, user, timeout):
    payload = dict(model=client.model, temperature=0, response_format={"type": "json_object"},
                   messages=[dict(role="system", content=SYSTEM), dict(role="user", content=user)])
    for _ in range(2):
        try:
            raw = _request(client, os.environ["OPENAI_API_KEY"], payload, timeout)
        except OSError as exc:
            error = f"抽参网络请求失败：{type(exc).__name__} {exc}"
            continue
        error = "模型返回无效 JSON"
        try:
            content = _json(raw)["choices"][0]["message"]["content"]
            obj = _json(content)
            if (isinstance(obj, dict) and isinstance(obj.get("fields"), dict)
                    and isinstance(obj.get("conflicts", []), list) and isinstance(obj.get("notes", ""), str)):
                return obj
        except (TypeError, KeyError, IndexError, ValueError):
            continue
    raise ValueError(f"重试后仍失败：{error}")


def _numbers(quote, unit, *, table=False):
    bare = []
    pending = []
    end = 0
    explicit = False
    unit = normalize(unit)
    for match in _NUMBER.finditer(quote):
        if quote[end:match.start()].strip():
            pending.clear()
        end = match.end()
        digits, prefix, suffix = match.groups("")
        if suffix.lower() in ("ohm", "ohms"):
            suffix = "Ω"
        if suffix and suffix != unit:
            pending.clear()
            continue
        if prefix and unit not in ("Ω", "F", "H", "V", "W", "A"):
            continue
        try:
            if "/" in digits:
                value = Fraction(digits) * Fraction(10) ** _PREFIX[prefix]
            else:
                sign, coeff, exponent = Decimal(digits).as_tuple()
                value = Decimal((sign, coeff, exponent + _PREFIX[prefix]))
        except (ArithmeticError, ValueError):
            continue
        if suffix:
            # 表格末尾的单位适用于连续数字，如 VF 1.8 2.4 V。
            if table:
                yield from pending
                pending.clear()
            explicit = True
            yield value
        else:
            if table:
                pending.append(value)
            if not explicit:
                bare.append(value)
    # 仅在没有对应单位时兼容表格中的裸数，避免把封装号等当作额定值。
    if not explicit:
        yield from bare


_ORDERING = re.compile(r"\b(?:\d+(?:st|nd|rd|th)\s+codes?|ordering(?: information)?|part\s+numbering|how to order)\b"
                       r"|e\.g\.\s*:?\s*[a-z]\s*=|订货|编码规则|型号表示法", re.I)
_MAPPING = re.compile(r"(?<!°)\b[A-Z](?:\s*[=:]\s*|\s+)±?\s*\d+(?:\.\d+)?\s*%", re.I)
_CODE_LABEL = re.compile(r"\b(?:tolerance|dielectric|capacitance|voltage)\s+code\b", re.I)
_CODE_CELL = re.compile(r"\b(?:[A-Z]{1,2}(?:\s*[=:]\s*|\s+)|\d{3,4}\s*[=:]\s*)"
                        r"(?:±?\s*\d+(?:\.\d+)?\s*(?:%|V|[pnμu]?F|Ω)|[A-Z]\d[A-Z])")
_LIMITS = re.compile(r"(?P<min>\bmin\b|最小值)|(?P<typ>\btyp(?:ical)?\b|代表值|典型值)"
                     r"|(?P<max>\bmax\b|最大值)", re.I)
_SIZES = r"(?:01005|0201|0402|0603|0805|1206|1210|1812|2512)"
_PACKAGE = re.compile(rf"\b{_SIZES}\b")
_FAMILY = re.compile(rf"\b(?:CL\d{{2}}|CMI\d{{6}}[a-z]|MLF\d{{4}}|{_SIZES}[a-z]+\d)[a-z0-9]*", re.I)
# 连续的字母数字型号列，排除数值、单位和参数名。
_MODEL = r"(?:[A-Za-z]+[-_]?\d|\d+[A-Za-z]+[-_]?\d)[A-Za-z0-9_.-]*"
_COLUMNS = re.compile(rf"(?<![\w.-]){_MODEL}(?:\s+{_MODEL})+(?![\w.-])")


def _series_row(target, context):
    """Match standalone package or series tokens, never a sibling part number."""
    package = re.search(rf"(?:^|[-_])({_SIZES})(?!\d)", target)
    sizes = set(_PACKAGE.findall(context))
    if package and sizes and sizes != {package[1]}:
        return False
    models = {m.group().casefold() for m in _FAMILY.finditer(context)}
    if models and _FAMILY.match(target):
        return len(models) == 1 and target.startswith(next(iter(models)))
    if package and sizes:
        return True
    return None


def _limit_order(text):
    order = []
    for match in _LIMITS.finditer(text):
        # Bilingual headings repeat each label, e.g. "代表值 Typ."
        if not order or order[-1] != match.lastgroup:
            order.append(match.lastgroup)
    return order


def _typ_value(order, values, anchor, unit, key):
    if "typ" not in order or len(order) != len(set(order)):
        return None
    # A placeholder occupies a column. Never shift Max into an empty Typ.
    cells = re.split(r"(?<!\S)-+(?!\S)", anchor)
    if len(cells) > 1:
        values = []
        for i, cell in enumerate(cells):
            if i:
                values.append(None)
            values.extend(_numbers(cell, unit, table=True))
    if len(order) != len(values):
        # LED VF rows can omit the trailing Max entirely in the text layer.
        if not (key == "forward_voltage_v" and order == ["min", "typ", "max"] and len(values) == 2):
            return None
    return values[order.index("typ")]


def _ocr_inductor(key, header, anchor, target):
    """Match the entire part pattern including suffix. A triangle denotes one tolerance code."""
    columns = header.removeprefix("[OCR] ").split(" | ")
    cells = anchor.split(maxsplit=len(columns) - 1)
    if len(cells) != len(columns) or columns[-1] != "型号" or len(columns) < 4:
        return None
    model = "".join(cells[-1].split()).casefold()
    if model != target:
        pattern = re.fullmatch(r"([a-z0-9-]+)[△ɗ]([a-z0-9-]+)", model)
        if not pattern or not re.fullmatch(pattern[1] + "[a-z]" + pattern[2], target):
            return None
    if not re.fullmatch(r"(?:±\d+(?:\.\d+)?%)+", cells[1]):
        return None
    if any(not re.fullmatch(r"\d+(?:\.\d+)?", c) for c in cells[:1] + cells[2:-1]):
        return None
    # A merged DCR label applies to both its Max and Typ columns.
    choices = []
    for i, column in enumerate(columns):
        if key == "value_base" and i == 0:
            unit = re.fullmatch(r"\(([μunm]?H)\)", column)
        elif key == "dcr_ohm" and ("直流电阻" in column or (i and "直流电阻" in columns[i-1])):
            unit = re.fullmatch(r"(?:直流电阻\s*)?\(([mμ]?Ω)\) typ\.?", column, re.I)
        elif key == "current_rating_a":
            unit = re.fullmatch(r"额定电流\s*\(([mμ]?A)\)(?: max\.?)?", column)
        else:
            continue
        if unit:
            choices.append(next(_numbers(cells[i] + unit[1], unit[1][-1]), None))
    return choices[0] if len(choices) == 1 else None


def _inductor_value(key, header, anchor, target):
    """Resolve bare cells only when header units account for the data columns."""
    if header.startswith("[OCR] "):
        return _ocr_inductor(key, header, anchor, target)
    cells = anchor.split()
    if len(cells) < 2:
        return None
    if (key == "value_base" and (first := re.match(r"^(?:L\b[^(]*)?\(([μunm]?H)\)", header))
            and re.fullmatch(r"\d+(?:\.\d+)?", cells[0]) and _FAMILY.search(anchor)
            and re.match(r"±\d+%", cells[1])):
        # Some tables put the part number last and L first.
        return next(_numbers(cells[0] + first[1], "H"), None)
    columns = re.findall(r"\((%|[μunm]?H|[mμ]?Ω|[mμ]?A|[Mk]?Hz|m?V)\)|\b(Q)\b", header)
    units_by_col = [u or q for u, q in columns]
    if len(cells) - 1 != len(units_by_col):
        return None
    base = {"value_base": "H", "dcr_ohm": "Ω", "current_rating_a": "A"}.get(key)
    if not base or (base == "A" and not re.search(r"rated current|额定\s*电流", header, re.I)):
        return None
    indices = [i for i, u in enumerate(units_by_col) if u.endswith(base)]
    if len(indices) == 1:
        i = indices[0]
        return next(_numbers(cells[i+1] + units_by_col[i], base), None)
    return None


def _check_row(key, number, unit, anchor, header, page, target, named, metadata, series):
    # 防止仅截取 F=±1% 中的 ±1% 绕过编码规则。
    if unit == "%" and any(anchor in m.group() for m in _MAPPING.finditer(page)):
        return "AMBIGUOUS_QUOTE"

    columns = _COLUMNS.search(header) or _COLUMNS.search(anchor)
    if columns and series and _DIELECTRIC.search(columns.group()):
        columns = None  # "CL05 X7R" is one series and a dielectric, not two models.
    cols = columns.group().casefold().split() if columns else []
    limits = _limit_order(header) or _limit_order(anchor)
    if "typ" in limits:
        anchor = _LIMITS.sub(" ", anchor)
    if series:
        anchor = _PACKAGE.sub("", anchor)
    if key == "tempco_ppm":
        anchor = re.sub(r"PPM(?:/°C)?\b", "ppm/°C", anchor, flags=re.I)
    temperature = key in ("temp_min_c", "temp_max_c")
    interval = temperature and re.search(r"~|\bto\b|至", anchor, re.I)
    if interval:
        anchor = re.sub(r"~|\bto\b|至", " ", anchor, flags=re.I)
        anchor = re.sub(r"([+-])\s+(?=\d)", r"\1", anchor)
        # A reference temperature may precede the actual operating range.
        if _DIELECTRIC.search(anchor):
            anchor = re.sub(r"^.*% ", "", anchor)
    # In a Voltage / Tolerance row ("16 10%"), 16 is not a second percentage.
    shared = key != "value_base" or bool(columns or limits)
    if series and key == "tolerance_pct" and "Voltage Tolerance" in header:
        shared = False
    if series and key == "value_base" and re.search(r"Ω\s*[-~≤<>]|Resistance Range", anchor, re.I):
        return "AMBIGUOUS_QUOTE"
    values = list(_numbers(anchor, unit, table=shared))
    evidence = None
    if cols and cols.count(target) != 1:
        return "AMBIGUOUS_QUOTE"
    if interval:
        if len(values) != 2 or values[0] > values[1]:
            return "AMBIGUOUS_QUOTE"
        return None if number == values[0 if key == "temp_min_c" else 1] else "VALUE_NOT_IN_QUOTE"
    if ((series or named or header.startswith("[OCR] ")) and unit in ("H", "A", "Ω")
            and re.search(r"\([μunm]?H\)", header)):
        selected = _inductor_value(key, header, anchor, target)
        if selected is None:
            return "AMBIGUOUS_QUOTE"
        values = [selected]
        evidence = "OCR_TABLE" if header.startswith("[OCR] ") else "MODEL_COLUMN"
    elif cols and "typ" in limits:
        return "AMBIGUOUS_QUOTE"
    elif cols:
        if len(values) not in (1, len(cols)):
            return "AMBIGUOUS_QUOTE"
        if number != values[0 if len(values) == 1 else cols.index(target)]:
            return "VALUE_NOT_IN_QUOTE"
        evidence = "MODEL_COLUMN"
    elif "typ" in limits or (len(limits) >= 2 and len(values) >= 2):
        selected = _typ_value(limits, values, anchor, unit, key)
        if selected is None:
            return "AMBIGUOUS_QUOTE"
        values = [selected]
        evidence = "RANGE_TABLE"
    elif series and key == "voltage_rating_v" and re.search(r"Working Voltage", header, re.I):
        if re.search(r"Voltage.*Working Voltage", header, re.I):
            return "AMBIGUOUS_QUOTE"
        values = values[:1]
        evidence = "MODEL_COLUMN"
    elif (series and key == "voltage_rating_v" and "Voltage Tolerance" in header
          and "(Vdc)" in header and (v := re.search(r"\s(\d+(?:\.\d+)?)\s+±?\d+(?:\.\d+)?%", anchor))):
        values = [Decimal(v[1])]
        evidence = "MODEL_COLUMN"
    elif named and not series and len(values) >= 2:
        evidence = "MODEL_COLUMN"
    elif len(values) >= 2:
        return "AMBIGUOUS_QUOTE"
    elif series:
        # A package next to bare numbers (e.g. dimensions) isn't unit evidence.
        if (not any(m[3] for m in _NUMBER.finditer(anchor))
                and not re.search(rf"(?<!\w){re.escape(normalize(unit))}(?!\w)", header)):
            return "AMBIGUOUS_QUOTE"
        evidence = "MODEL_COLUMN"
    elif target and not named and sum(v == number for v in _numbers(page, unit)) >= 2:
        # A labelled VR rating can also occur as a test condition (VR = ...).
        rating = (key == "voltage_rating_v" and re.search(r"(?:Backward|Reverse) Voltage VR \d", anchor, re.I))
        if not rating or page.count(anchor) != 1:
            return "AMBIGUOUS_QUOTE"
    if number not in values:
        return "VALUE_NOT_IN_QUOTE"
    if evidence and metadata is not None:
        metadata["evidence"] = evidence
    return None


def _header_text(text):
    # Column labels may be split across PDF lines. Preserve spaces between numbers.
    return re.sub(r"(?<=[一-鿿]) (?=[一-鿿])| (?=\()", "", text)


def _category(allowed):
    return next((name for name, fields in FIELDS.items() if fields == allowed), None)


def _check_code(item, key, allowed, mpn, page, anchor, value, metadata):
    # Even when the model supplies the code, re-derive the field, position,
    # quote and converted value from the cited manual page.
    for field, decoded in code_candidates(mpn, _category(allowed), [page]):
        if (key != field or decoded["code"] != item.get("code")
                or normalize(decoded["quote"]) not in anchor):
            continue
        expected = decoded["value"] if key == "dielectric" else Decimal(decoded["value"])
        if expected != value:
            return "VALUE_NOT_IN_QUOTE"
        if metadata is not None:
            metadata.update(evidence="MPN_CODE", code=decoded["code"])
        return None
    return "AMBIGUOUS_QUOTE"


def validate(key, item, allowed, pages, mpn=None, block=None, *, metadata=None):
    allowed = _draft_fields(allowed)
    if key not in allowed or not isinstance(item, dict):
        return "UNIT_INVALID"
    page, quote = item.get("page"), item.get("quote")
    if (type(page) is not int or not 1 <= page <= len(pages) or not isinstance(quote, str)
            or len(quote) > 200 or not (anchor := normalize(quote)) or len(anchor) > 200
            or anchor not in pages[page-1] or (block is not None and anchor not in block.get(page, ""))):
        return "ANCHOR_NOT_FOUND"
    heading = ""
    header = item.get("header")
    if header is not None:
        if not isinstance(header, str) or not (heading := normalize(header)) or len(heading) > 200:
            return "ANCHOR_NOT_FOUND"
        sources = [pages[page-1]]
        if block is not None:
            sources.append(block.get(page, ""))
        for source in sources:
            before = _header_text(source[:source.find(anchor)])
            _, matched, gap = before.rpartition(_header_text(heading))
            if not matched:
                return "ANCHOR_NOT_FOUND"
            if _PACKAGE.search(heading) and _PACKAGE.search(gap):
                return "AMBIGUOUS_QUOTE"
        if metadata is not None:
            metadata["header"] = header
    target = normalize(mpn).casefold() if mpn else ""
    named = bool(target and re.search(rf"(?<![\w.-]){re.escape(target)}(?![\w.-])", anchor.casefold()))
    context = heading + " " + anchor
    coded = item.get("evidence") == "MPN_CODE"
    if not coded:
        if _MAPPING.search(context) or _ORDERING.search(context):
            return "AMBIGUOUS_QUOTE"
        source = pages[page-1]
        ordering = _ORDERING.search(source) or _CODE_LABEL.search(source)
        for cell in _CODE_CELL.finditer(source):
            if (ordering or "=" in cell[0]) and (anchor in cell[0] or cell[0] in anchor):
                return "AMBIGUOUS_QUOTE"
        series = _series_row(target, context)
        if series is False:
            return "AMBIGUOUS_QUOTE"
        if series and not heading:
            # A clipped row must not hide a directly preceding ordering label.
            before = pages[page-1].partition(anchor)[0].rstrip(" :.-")
            if any(m.end() == len(before) for m in _ORDERING.finditer(before)):
                return "AMBIGUOUS_QUOTE"
    if heading.startswith("[OCR] "):
        if heading + " " + anchor not in pages[page-1] and "型号" not in heading:
            return "ANCHOR_NOT_FOUND"
        if metadata is not None:
            metadata["evidence"] = "OCR_TABLE"
    unit, value = allowed[key], item.get("value")
    supplied_unit = item.get("unit", "")
    if key == "dielectric" and supplied_unit is None:
        supplied_unit = ""
    if not isinstance(value, str) or not isinstance(supplied_unit, str) or normalize(supplied_unit) != normalize(unit):
        return "UNIT_INVALID"
    if key == "dielectric":
        if not _DIELECTRIC.fullmatch(value):
            return "UNIT_INVALID"
        if coded:
            return _check_code(item, key, allowed, mpn, pages[page-1], anchor, value, metadata)
        codes = set(_DIELECTRIC.findall(anchor))
        if len(codes) >= 2:
            return "AMBIGUOUS_QUOTE"
        if value not in codes:
            return "VALUE_NOT_IN_QUOTE"
        return None
    try:
        number = getattr(Specs(**{key: value}, unit=unit if key == "value_base" else None), key)
    except ValueError:
        return "OUT_OF_RANGE"
    if unit in _PARSERS:
        if abs(number.adjusted()) > 100:
            return "OUT_OF_RANGE"
        try:
            if _PARSERS[unit](format(number, "f") + unit) != number:
                return "UNIT_INVALID"
        except ValueError:
            return "UNIT_INVALID"
    if coded:
        return _check_code(item, key, allowed, mpn, pages[page-1], anchor, number, metadata)
    return _check_row(key, number, unit, anchor, heading, pages[page-1], target, named, metadata, series)


def draft_digest(draft):
    data = {k: v for k, v in draft.items() if k != "draft_sha256"}
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _write(path, obj):
    text = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as stream:
        stream.write(text + "\n")


def _specs(fields):
    values = {k: v["value"] for k, v in fields.items() if v}
    if fields.get("value_base"):
        values["unit"] = fields["value_base"]["unit"]
    return Specs(**values)


def _ocr_candidates(pages, allowed, mpn, dielectric):
    """Read only adjacent rows of a recovered table with an unambiguous selector."""
    for page, text in enumerate(pages, 1):
        if "[OCR] " not in text:
            continue
        header = ""
        for row in text.splitlines():
            if row.startswith("[OCR] "):
                header = row
                continue
            if not header:
                continue
            if "型号" in header and allowed == FIELDS["inductor"] and mpn:
                for key in ("value_base", "dcr_ohm", "current_rating_a"):
                    value = _ocr_inductor(key, normalize(header), normalize(row), mpn.casefold())
                    if value is not None:
                        yield key, dict(value=str(value), unit=allowed[key], header=header, page=page, quote=row)
            elif "Operation Temperature Range" in header and dielectric:
                interval = re.fullmatch(r"(\w+) ([+-]?\d+)\s*~\s*([+-]?\d+)", normalize(row))
                if interval and interval[1] == dielectric:
                    for key, value in zip(("dielectric", "temp_min_c", "temp_max_c"), interval.groups()):
                        yield key, dict(value=value.lstrip("+"), unit=allowed[key], header=header, page=page, quote=row)
                header = ""


def _merge_answers(answers, allowed, pages, mpn, *, dielectric=None, tables=()):
    allowed = _draft_fields(allowed)
    candidates = {key: {} for key in allowed}
    decoded = {key: {} for key in allowed}
    disputed = set()
    rejected, notes = [], []

    def record(key, item, block):
        metadata = {}
        reason = validate(key, item, allowed, pages, mpn, block, metadata=metadata)
        if not reason and dielectric and key in ("temp_min_c", "temp_max_c"):
            # 其他介质行同样可能有合法页码和区间，不能把它的温度移给目标介质。
            codes = set(_DIELECTRIC.findall(normalize(item["quote"])))
            if codes and codes != {dielectric}:
                reason = "AMBIGUOUS_QUOTE"
        if reason:
            rejected.append(dict(field=key, reason=reason))
            return
        value = item["value"]
        token = value if key == "dielectric" else Decimal(value)
        table = decoded if metadata.get("evidence") == "MPN_CODE" else candidates
        table[key].setdefault(token, dict(value=value, unit=allowed[key], page=item["page"],
                                          quote=item["quote"], verified=True, **metadata))

    # Complete documented codes even when the model omits them. They still pass
    # the same independent page, conversion, type and range checks.
    for key, item in code_candidates(mpn, _category(allowed), pages):
        record(key, item, None)
    for key, item in tables:
        record(key, item, None)

    for model, block, answer in answers:
        if answer.get("notes"):
            notes.append(answer["notes"])
        for key, item in answer["fields"].items():
            if item is not None:
                record(key, item, block)
        for conflict in answer.get("conflicts", []):
            if (not isinstance(conflict, dict) or not isinstance(conflict.get("field"), str)
                    or conflict["field"] not in allowed or not isinstance(conflict.get("values"), list)):
                raise ValueError("无效冲突字段或列表")
            key = conflict["field"]
            for item in conflict["values"]:
                record(key, item, block)
            # Only a proven code vs. table discrepancy has a defined precedence.
            if not (decoded[key] and candidates[key]
                    and any(isinstance(v, dict) and v.get("evidence") == "MPN_CODE" for v in conflict["values"])):
                disputed.add(key)

    fields = dict.fromkeys(allowed)
    conflicts = []
    for key, by_value in candidates.items():
        if not by_value and key not in disputed:
            by_value = decoded[key]
        if key in disputed or len(by_value) > 1:
            conflicts.append(dict(field=key, reason="CONFLICT", values=list(by_value.values())))
        elif by_value:
            fields[key] = next(iter(by_value.values()))
    return model, fields, rejected, conflicts, "\n".join(notes)


def extract_part(lcsc, category, datasheet, out, *, mpn=None, footprint=None, quote=None, timeout=120):
    out, datasheet = Path(out), Path(datasheet)
    if out.exists():
        raise ValueError("拒绝覆盖已有草稿")
    if not re.fullmatch("C[0-9]+", lcsc) or category not in FIELDS:
        raise ValueError("无效 LCSC 或不支持的类别")
    raw = datasheet.read_bytes()
    pages = pdf_pages(raw)
    refs = []
    row = index().records.get(lcsc)
    if row:
        refs.append(mirror_part(lcsc, row, typed=True))
    if quote:
        refs.extend(p for p in quote.parts if p.lcsc == lcsc)
    ref = refs[0] if refs else None
    identity = dict(lcsc=lcsc, category=category, mpn=mpn or (ref.mpn if ref else None),
                    footprint=footprint or (ref.footprint if ref else None),
                    manufacturer=ref.manufacturer if ref else None)
    selector = ""
    dielectric = None
    if ref and ref.mpn == identity["mpn"] and ref.category == category:
        if category == "resistor" and ref.specs.value_base is not None:
            selector = (f"（仅用于温度系数分档，目录阻值 {ref.specs.value_base:f}Ω。"
                        "tempco_ppm 的 header 只抄封装小标题，quote 只抄匹配阻值的一行，不重复封装或其他档。"
                        "阻值和容差可按编码规则取。功率只能从 Type Power Rating 表取，电压只能从 Type Max. "
                        "Working Voltage 表取，这两项必须分别提供 header 和匹配封装的整行 quote。）")
        elif category == "mlcc_cap":
            # 镜像未收录的料号也可用同型号报价定位系列表，温度仍须通过 PDF 原文锚点。
            codes = {p.specs.dielectric for p in refs if p.mpn == ref.mpn
                     and p.category == category and p.specs.dielectric}
            if len(codes) == 1 and _DIELECTRIC.fullmatch(code := codes.pop()):
                dielectric = code
                selector = (f"（仅用于定位温度特性行，目录介质 {code}。查找 Operation Temperature Range"
                            f" 或工作温度范围列，按 {code} 整行抄录，保留参考温度、百分比和区间。"
                            "不得使用温度循环测试条件。）")
    model = identity["mpn"] or ""
    if category == "mlcc_cap" and not dielectric:
        codes = {v["value"] for key, v in code_candidates(model, category, pages) if key == "dielectric"}
        if len(codes) == 1:
            dielectric = codes.pop()
    if category == "mlcc_cap" and re.fullmatch(r"CL\d{2}[A-Z0-9]{11}", model):
        stem = model[:-1]
        if any(re.search(rf"(?m)^\d+\s+{stem}\s+", page) for page in pages):
            selector += f"（Product Lineup 省略包装尾码，目标行型号为 {stem}，该行可取带单位的容量、电压、公差）"
    answers = ask(lcsc, identity["mpn"], category, pages, timeout, selector=selector)
    model, fields, rejected, conflicts, notes = _merge_answers(
        answers, FIELDS[category], list(map(normalize, pages)), identity["mpn"], dielectric=dielectric,
        tables=_ocr_candidates(pages, FIELDS[category], model, dielectric))
    if fields.get("temp_min_c") and fields.get("temp_max_c"):
        if Decimal(fields["temp_min_c"]["value"]) > Decimal(fields["temp_max_c"]["value"]):
            for key in ("temp_min_c", "temp_max_c"):
                fields[key] = None
                rejected.append(dict(field=key, reason="OUT_OF_RANGE"))
    specs = _specs(fields)
    for part in refs:
        existing = part.model_dump(mode="json")
        for key, value in identity.items():
            if existing[key] not in (None, "unknown", value) and value:
                conflicts.append(dict(field=key, reason="CONFLICT", existing=existing[key], proposed=value))
        for key, value in specs.model_dump(exclude_none=True).items():
            prior = getattr(part.specs, key)
            if prior is not None and prior != value:
                conflicts.append(dict(field=key, reason="CONFLICT", existing=str(prior), proposed=str(value)))
    draft = dict(schema=SCHEMA, **identity, source_file=str(datasheet),
                 source_sha256=hashlib.sha256(raw).hexdigest(), model=model, prompt_version=PROMPT_VERSION,
                 extracted_at=datetime.now(timezone.utc).isoformat(), param_confidence=DRAFT,
                 fields=fields, conflicts=conflicts, rejected=rejected, notes=notes)
    draft["draft_sha256"] = draft_digest(draft)
    _write(out, draft)
    return draft


def accept_draft(draft_path, out_path, *, approved=False, manufacturer=None, eol_status=None, eol_source=None):
    if approved is not True:
        raise ValueError("未确认签核")
    draft = _json(Path(draft_path).read_bytes())
    if (not isinstance(draft, dict) or draft.get("schema") != SCHEMA
            or not isinstance(draft.get("category"), str) or draft.get("category") not in FIELDS
            or draft.get("prompt_version") != PROMPT_VERSION or draft.get("param_confidence") != DRAFT
            or draft.get("draft_sha256") != draft_digest(draft)):
        raise ValueError("草稿版本、状态或 SHA-256 校验失败")
    if draft.get("conflicts"):
        raise ValueError("CONFLICT: 请核对冲突后重新抽取")
    fields = draft.get("fields")
    allowed = FIELDS[draft["category"]]
    if not isinstance(fields, dict) or not allowed.keys() <= fields.keys() <= _draft_fields(allowed).keys():
        raise ValueError("草稿字段不完整")
    for item in fields.values():
        if item is not None and (not isinstance(item, dict) or item.get("verified") is not True
                                 or not {"value", "unit", "page", "quote"} <= item.keys()):
            raise ValueError("存在未验证字段")
    if not any(fields.values()):
        raise ValueError("无可签核规格")
    if manufacturer is not None and draft.get("manufacturer") and manufacturer != draft["manufacturer"]:
        raise ValueError("--manufacturer 与草稿制造商不符，拒绝覆盖")
    if (eol_status is None) != (eol_source is None):
        raise ValueError("人工签核生命周期需同时提供 --eol-status 和 --eol-source")
    part = CatalogPart(lcsc=draft.get("lcsc"), mpn=draft.get("mpn"), category=draft.get("category"),
                       manufacturer=draft.get("manufacturer") or manufacturer, footprint=draft.get("footprint"),
                       eol_status=eol_status, eol_source=eol_source,
                       datasheet_ref=f"{draft['source_file']}#sha256={draft['source_sha256']}",
                       specs=_specs(fields), param_confidence="DATASHEET_AI_ACCEPTED")
    _write(Path(out_path), part.model_dump(mode="json"))
    return part
