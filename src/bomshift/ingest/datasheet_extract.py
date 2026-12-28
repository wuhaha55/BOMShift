"""Text-only PDF extraction. Model output stays separate from engineering snapshots."""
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
from .datasheet_prompt import PROMPT_VERSION, SYSTEM, USER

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
_PUNCT = str.maketrans("‐‑‒–—−“”‘’", "------\"\"''")


def _draft_fields(allowed):
    # FIELDS 也是人工评测模板的固定字段集。v3 草稿另支持二极管和 LED 温度。
    if allowed == _DIODE:
        return dict(allowed, temp_min_c="℃", temp_max_c="℃")
    return allowed


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).translate(_PUNCT).split())


def pdf_pages(raw):
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("请先安装 bomshift[extract]") from exc
    try:
        pages = [p.extract_text() or "" for p in PdfReader(BytesIO(raw)).pages]
    except Exception as exc:
        raise ValueError("PDF 无法读取或提取文本") from exc
    if not any(page.strip() for page in pages):
        raise ValueError("NO_TEXT_LAYER: PDF 无文本层，不支持 OCR")
    return pages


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


def ask(lcsc, mpn, category, pages, timeout=120):
    if timeout <= 0:
        raise ValueError("--timeout 必须为正数")
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL"):
        if not os.getenv(name, "").strip():
            raise ValueError(f"缺少环境变量 {name}")
    client = OpenAICompatModel(os.environ["OPENAI_MODEL"], os.environ["OPENAI_BASE_URL"])
    prefix = USER.format(lcsc=lcsc, mpn=mpn or "", category=category, pages="")
    for block in _chunks(pages, 30000 - len(prefix) - len(SYSTEM)):
        text = "\n".join(f"=== PAGE {i} ===\n{page}" for i, page in block.items())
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


def _contains(quote, number, unit):
    return number in _numbers(quote, unit)


_ORDERING = re.compile(r"\b(?:\d+(?:st|nd|rd|th)\s+codes?|ordering|part\s+numbering)\b"
                       r"|e\.g\.\s*:?\s*[a-z]\s*=|订货|编码规则", re.I)
_MAPPING = re.compile(r"\b[A-Z]\s*=\s*±?\s*\d+(?:\.\d+)?\s*%", re.I)
_LIMITS = re.compile(r"\b(?:min|typ|max)\b|最小值|代表值|典型值|最大值", re.I)
# 连续的字母数字型号列，排除数值、单位和参数名。
_MODEL = r"(?:[A-Za-z]+[-_]?\d|\d+[A-Za-z]+[-_]?\d)[A-Za-z0-9_.-]*"
_COLUMNS = re.compile(rf"(?<![\w.-]){_MODEL}(?:\s+{_MODEL})+(?![\w.-])")


def _check_row(key, number, unit, anchor, header, page, target, named, metadata):
    # 防止仅截取 F=±1% 中的 ±1% 绕过编码规则。
    if not named and unit == "%" and any(anchor in m.group() for m in _MAPPING.finditer(page)):
        return "AMBIGUOUS_QUOTE"

    columns = _COLUMNS.search(header) or _COLUMNS.search(anchor)
    cols = columns.group().casefold().split() if columns else []
    limits = _LIMITS.search(header) or _LIMITS.search(anchor)
    temperature = key in ("temp_min_c", "temp_max_c")
    interval = temperature and re.search(r"~|\bto\b|至", anchor, re.I)
    if interval:
        anchor = re.sub(r"~|\bto\b|至", " ", anchor, flags=re.I)
        anchor = re.sub(r"([+-])\s+(?=\d)", r"\1", anchor)
    values = list(_numbers(anchor, unit, table=key != "value_base" or bool(columns or limits)))
    evidence = None
    if cols and cols.count(target) != 1:
        return "AMBIGUOUS_QUOTE"
    if interval:
        if len(values) != 2 or values[0] > values[1]:
            return "AMBIGUOUS_QUOTE"
        return None if number == values[0 if key == "temp_min_c" else 1] else "VALUE_NOT_IN_QUOTE"
    if cols:
        if len(values) not in (1, len(cols)):
            return "AMBIGUOUS_QUOTE"
        if number != values[0 if len(values) == 1 else cols.index(target)]:
            return "VALUE_NOT_IN_QUOTE"
        evidence = "MODEL_COLUMN"
    elif limits and 2 <= len(values) <= 3:
        evidence = "RANGE_TABLE"
    elif named and len(values) >= 2:
        evidence = "MODEL_COLUMN"
    elif len(values) >= 2:
        return "AMBIGUOUS_QUOTE"
    elif target and not named and sum(v == number for v in _numbers(page, unit)) >= 2:
        return "AMBIGUOUS_QUOTE"
    if number not in values:
        return "VALUE_NOT_IN_QUOTE"
    if evidence and metadata is not None:
        metadata["evidence"] = evidence
    return None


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
            if not 0 <= source.find(heading) < source.find(anchor):
                return "ANCHOR_NOT_FOUND"
        if metadata is not None:
            metadata["header"] = header
    target = normalize(mpn).casefold() if mpn else ""
    named = bool(target and re.search(rf"(?<![\w.-]){re.escape(target)}(?![\w.-])", anchor.casefold()))
    context = heading + " " + anchor
    if _MAPPING.search(context) or (not named and _ORDERING.search(context)):
        return "AMBIGUOUS_QUOTE"
    unit, value = allowed[key], item.get("value")
    if (not isinstance(value, str) or not isinstance(item.get("unit", ""), str)
            or normalize(item.get("unit", "")) != normalize(unit)):
        return "UNIT_INVALID"
    if key == "dielectric":
        if not _DIELECTRIC.fullmatch(value):
            return "UNIT_INVALID"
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
    return _check_row(key, number, unit, anchor, heading, pages[page-1], target, named, metadata)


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


def _merge_answers(answers, allowed, pages, mpn):
    allowed = _draft_fields(allowed)
    candidates = {key: {} for key in allowed}
    disputed = set()
    rejected, notes = [], []

    def record(key, item, block):
        metadata = {}
        reason = validate(key, item, allowed, pages, mpn, block, metadata=metadata)
        if reason:
            rejected.append(dict(field=key, reason=reason))
            return
        value = item["value"]
        token = value if key == "dielectric" else Decimal(value)
        candidates[key].setdefault(token, dict(value=value, unit=allowed[key], page=item["page"],
                                               quote=item["quote"], verified=True, **metadata))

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
            disputed.add(key)
            for item in conflict["values"]:
                record(key, item, block)

    fields = dict.fromkeys(allowed)
    conflicts = []
    for key, by_value in candidates.items():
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
    answers = ask(lcsc, identity["mpn"], category, pages, timeout)
    model, fields, rejected, conflicts, notes = _merge_answers(
        answers, FIELDS[category], list(map(normalize, pages)), identity["mpn"])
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


def accept_draft(draft_path, out_path, *, approved=False, manufacturer=None):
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
    part = CatalogPart(lcsc=draft.get("lcsc"), mpn=draft.get("mpn"), category=draft.get("category"),
                       manufacturer=draft.get("manufacturer") or manufacturer, footprint=draft.get("footprint"),
                       specs=_specs(fields), param_confidence="DATASHEET_AI_ACCEPTED")
    _write(Path(out_path), part.model_dump(mode="json"))
    return part
