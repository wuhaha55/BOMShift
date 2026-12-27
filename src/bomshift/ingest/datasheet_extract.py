"""Text-only PDF extraction. Model output stays separate from engineering snapshots."""
from datetime import datetime, timezone
from decimal import Decimal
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
_NUMBER = re.compile(r"(?<![\w.+-])([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)"
                     r"(?![\d.])\s*(?:([pnuμmkKMG]?)(Ω|[Oo]hms?|F|H|V|W|A|%|ppm/°C|°C)(?!\w)|(?![a-zA-ZΩμ%°]))")
_PUNCT = str.maketrans("‐‑‒–—−“”‘’", "------\"\"''")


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


def _request(client, key, payload):
    conn = client.connection(client.host, client.port, timeout=60)
    try:
        conn.request("POST", client.path, json.dumps(payload).encode(),
                     {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"抽参服务 HTTP {response.status}")
        return response.read()
    except HTTPException as exc:
        raise ValueError("抽参服务响应异常") from exc
    finally:
        conn.close()


def ask(lcsc, mpn, category, pages):
    for name in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL"):
        if not os.getenv(name, "").strip():
            raise ValueError(f"缺少环境变量 {name}")
    client = OpenAICompatModel(os.environ["OPENAI_MODEL"], os.environ["OPENAI_BASE_URL"])
    text = "\n".join(f"=== PAGE {i} ===\n{page}" for i, page in enumerate(pages, 1))
    user = USER.format(lcsc=lcsc, mpn=mpn or "", category=category, pages=text)
    payload = dict(model=client.model, temperature=0, response_format={"type": "json_object"},
                   messages=[dict(role="system", content=SYSTEM), dict(role="user", content=user)])
    for _ in range(2):
        raw = _request(client, os.environ["OPENAI_API_KEY"], payload)
        try:
            content = _json(raw)["choices"][0]["message"]["content"]
            obj = _json(content)
            if (isinstance(obj, dict) and isinstance(obj.get("fields"), dict)
                    and isinstance(obj.get("conflicts", []), list) and isinstance(obj.get("notes", ""), str)):
                return client.model, obj
        except (TypeError, KeyError, IndexError, ValueError):
            continue
    raise ValueError("模型两次返回无效 JSON")


def _contains(quote, number, unit):
    for digits, prefix, suffix in _NUMBER.findall(quote):
        if suffix.lower() in ("ohm", "ohms"):
            suffix = "Ω"
        if suffix and suffix != normalize(unit):
            continue
        if prefix and unit not in ("Ω", "F", "H", "V", "W", "A"):
            continue
        try:
            sign, coeff, exponent = Decimal(digits).as_tuple()
            if Decimal((sign, coeff, exponent + _PREFIX[prefix])) == number:
                return True
        except ArithmeticError:
            continue
    return False


def validate(key, item, allowed, pages):
    if key not in allowed or not isinstance(item, dict):
        return "UNIT_INVALID"
    page, quote = item.get("page"), item.get("quote")
    if (type(page) is not int or not 1 <= page <= len(pages) or not isinstance(quote, str)
            or len(quote) > 200 or not (anchor := normalize(quote)) or len(anchor) > 200
            or anchor not in pages[page-1]):
        return "ANCHOR_NOT_FOUND"
    unit, value = allowed[key], item.get("value")
    if (not isinstance(value, str) or not isinstance(item.get("unit", ""), str)
            or normalize(item.get("unit", "")) != normalize(unit)):
        return "UNIT_INVALID"
    if key == "dielectric":
        if not re.fullmatch("X[5678][A-Z]|C0G|NP0|Y5V|Z5U", value):
            return "UNIT_INVALID"
        if not re.search(r"\b" + value + r"\b", anchor):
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
    if not _contains(anchor, number, unit):
        return "VALUE_NOT_IN_QUOTE"
    return None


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


def extract_part(lcsc, category, datasheet, out, *, mpn=None, footprint=None, quote=None):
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
    model, answer = ask(lcsc, identity["mpn"], category, pages)
    allowed = FIELDS[category]
    pages = list(map(normalize, pages))
    fields = dict.fromkeys(allowed)
    rejected, conflicts = [], []
    for key, item in answer["fields"].items():
        if item is None:
            continue
        reason = validate(key, item, allowed, pages)
        if reason:
            rejected.append(dict(field=key, reason=reason))
        else:
            fields[key] = dict(value=item["value"], unit=allowed[key], page=item["page"],
                               quote=item["quote"], verified=True)
    for conflict in answer.get("conflicts", []):
        if not isinstance(conflict, dict) or conflict.get("field") not in allowed:
            raise ValueError("无效冲突字段")
        key = conflict["field"]
        fields[key] = None
        candidates = []
        if not isinstance(conflict.get("values"), list):
            raise ValueError("无效冲突列表")
        for item in conflict["values"]:
            reason = validate(key, item, allowed, pages)
            if reason:
                rejected.append(dict(field=key, reason=reason))
            else:
                candidates.append(item)
        conflicts.append(dict(field=key, reason="CONFLICT", values=candidates))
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
                 fields=fields, conflicts=conflicts, rejected=rejected, notes=answer.get("notes", ""))
    draft["draft_sha256"] = draft_digest(draft)
    _write(out, draft)
    return draft


def accept_draft(draft_path, out_path, *, approved=False):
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
    if not isinstance(fields, dict) or set(fields) != set(FIELDS.get(draft.get("category"), {})):
        raise ValueError("草稿字段不完整")
    for item in fields.values():
        if item is not None and (not isinstance(item, dict) or item.get("verified") is not True
                                 or not {"value", "unit", "page", "quote"} <= item.keys()):
            raise ValueError("存在未验证字段")
    if not any(fields.values()):
        raise ValueError("无可签核规格")
    part = CatalogPart(lcsc=draft.get("lcsc"), mpn=draft.get("mpn"), category=draft.get("category"),
                       manufacturer=draft.get("manufacturer"), footprint=draft.get("footprint"),
                       specs=_specs(fields), param_confidence="DATASHEET_AI_ACCEPTED")
    _write(Path(out_path), part.model_dump(mode="json"))
    return part
