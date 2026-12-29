"""用户导出表 → 待核 CNY 目录。仅导入声明的值，不生成替代关系。"""
import csv
from datetime import datetime
from decimal import Decimal, Inexact, localcontext
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
import unicodedata

from bomshift.ingest.lifecycle import lifecycle_status
from bomshift.ingest.xlsx import read_sheet
from bomshift.normalize.categories import CAPS, PASSIVES, normalize_category
from bomshift.normalize.units import parse_capacitance, parse_inductance, parse_resistance, parse_voltage
from bomshift.schemas import CatalogPart, CatalogSnapshot, PriceTier, SourceType, Specs


def _key(text):
    return re.sub(r"[\s_()./#\-]+", "", unicodedata.normalize("NFKC", text).casefold())


_COLUMNS = {
    "lcsc": "商品编号|商品编号/LCSC|商品编码|立创编号|立创料号|物料编码|LCSC Part #|LCSC Part Number|LCSC ID|LCSC料号|LCSC编号",
    "mpn": "型号|型号/MPN|厂家型号|制造商型号|厂商型号|Manufacturer Part Number|Mfr Part #|Part Number",
    "manufacturer": "品牌|厂商|制造商|品牌名称|Brand|Mfr",
    "category": "分类|类别|器件类别|器件分类",
    "footprint": "封装|封装规格|封装形式|Package|Package Case",
    "stock": "库存|库存数量|可用库存|现货库存|Inventory|In Stock|Stock Qty|Stock Quantity",
    "moq": "最小起订量|起订量|最小购买量|Min Order Qty|Minimum Order Quantity",
    "mpq": "最小包装量|最小包装|包装倍数|Min Pack Qty|Minimum Pack Quantity|Order Multiple",
    "reel_qty": "整盘|整盘数量|整盘包装|整盘包装量|每盘数量|Reel|Reel Size|Qty per Reel|Reel Quantity",
    "library_tier": "库类型|库属性|物料类型|元件类型|物料库|基础/扩展库|基础库/扩展库|Library|Library Type|Basic/Extended|Part Class|Part Type|Tier",
    "price_tiers": "阶梯价|阶梯价格|价格梯度|阶梯价(元)|Tiered Price|Tiered Prices|Prices|Price Breaks",
    "price": "单价|价格|单价(元)|含税单价|单价(CNY)|Unit Price|Unit Price(CNY)|Price(CNY)",
    "captured_at": "采集时间|报价时间|快照时间",
    "currency": "币种|货币",
    "source_type": "来源类型|数据来源",
    "description": "描述|商品描述|产品描述",
    "productName": "商品名称",
    "productCycle": "商品生命周期",
    "operating_temperature": "工作温度|工作温度范围|Operating Temperature Range",
    "规格": "规格参数",
    "参数": "参数描述",
    "value": "标称值|阻值|容值|电感量|Resistance|Capacitance|Inductance",
    "power": "power_rating_w|功率|额定功率|Power(Watts)|Power Rating",
    "tolerance": "tolerance_pct|精度|容差|公差",
    "tempco": "tempco_ppm|温漂|温度系数|Temperature Coefficient",
    "voltage": "voltage_rating_v|额定耐压|额定电压|耐压|电压|Voltage Rating",
    "dielectric": "介质|介质类型",
    "datasheet_ref": "Datasheet|数据手册|规格书|手册链接|数据手册链接",
    "eol_status": "生命周期|Lifecycle|Life Cycle Status",
    "pin_count": "引脚数|引脚数量|Pins",
    "pin_map": "引脚图|引脚映射|Pin Mapping",
    "pin1_mark": "Pin1标记",
    "exposed_pad": "散热焊盘",
    "internal_shorts": "内部短接",
}
for field in ("pad_length_mm", "pad_width_mm", "pad_pitch_mm", "tape_length_mm", "tape_rotation_deg",
              "temp_min_c", "temp_max_c"):
    _COLUMNS[field] = field
_ALIASES = {_key(alias): field for field, text in _COLUMNS.items() for alias in [field, *text.split("|")]}
_LIBRARIES = {
    "basic": "basic", "basicpart": "basic", "基础": "basic", "基础库": "basic", "基础料": "basic",
    "extended": "extended", "extendedpart": "extended", "扩展": "extended", "扩展库": "extended",
    "扩展料": "extended", "私有库": "private_reel", "privatereel": "private_reel",
}
_LIMIT = 8 * 1024 * 1024
_FOREIGN = re.compile(r"USD|EUR|美元|欧元|[$＄€£₤₽₹]", re.I)


def _column(header):
    header = unicodedata.normalize("NFKC", header)
    if _FOREIGN.search(header):
        return None
    key = _key(header)
    if key in _ALIASES:
        return _ALIASES[key]
    key = re.sub(r"人民币|cny|rmb|元|¥", "", key)
    if match := re.fullmatch(r"([1-9]\d*)\+(?:单价|价格|price|unitprice)?", key):
        return int(match[1])
    return _ALIASES.get(key)


def _price_header(header):
    key = _column(header)
    return key in ("price", "price_tiers") or isinstance(key, int)


def _count(value):
    if not value:
        return None
    if not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", value):
        raise ValueError("数量须为明确的整数")
    return int(value.replace(",", ""))


def _prices(tiers, unit):
    if tiers and unit:
        raise ValueError("单价与阶梯价同时有值，请明确唯一报价口径")
    if not (tiers or unit):
        return None
    prices = []
    text = tiers or unit
    if not tiers and not re.search("[:：]", text):
        text = "1+:" + text
    for token in re.split(r"[;；\r\n]+", text.rstrip(";； \r\n\t")):
        match = re.fullmatch(r"\s*(?:([1-9]\d*)\s*(?:\+|-\s*([1-9]\d*))|(?:>=|≥)\s*([1-9]\d*))"
                             r"\s*[:：]\s*[¥￥]?\s*"
                             r"((?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?)\s*", token)
        if not match:
            raise ValueError("阶梯价请用 1+:单价、1-99:单价 或 >=100:单价，分号或换行分档")
        prices.append(PriceTier(min_qty=int(match[1] or match[3]), max_qty=int(match[2]) if match[2] else None,
                                unit_price=match[4]))
    return tuple(prices)


def _pins(text):
    def unique(pairs):
        pins = {key.strip(): value for key, value in pairs}
        if not pins or len(pins) != len(pairs):
            raise ValueError("引脚映射为空或有重复键")
        return pins

    if not text:
        return None
    try:
        pins = json.loads(text, object_pairs_hook=unique)
    except RecursionError:
        raise ValueError("引脚映射层级异常") from None
    if not isinstance(pins, dict) or not all(isinstance(v, str) for v in pins.values()):
        raise ValueError("引脚图需要明确的 JSON 字符串映射")
    return pins


_NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
_NOMINAL = {
    "resistor": (rf"{_NUMBER}\s*(?:[kKmM]?(?:Ω|[Oo]hms?)|[RrKk])", parse_resistance, "Ω"),
    "capacitor": (rf"{_NUMBER}\s*[pnuµμm]?[Ff]", parse_capacitance, "F"),
    "inductor": (rf"{_NUMBER}\s*[pnuµμm]?[Hh]", parse_inductance, "H"),
}


def _power(token):
    value = re.sub(r"\s+", "", token[:-1])
    if value.endswith("m"):
        return Decimal(value[:-1] + "e-3")
    if "/" not in value:
        return Decimal(value)
    numerator, denominator = map(Decimal, value.split("/"))
    # Never round an inexact fraction into a gate rating.
    with localcontext() as ctx:
        ctx.traps[Inexact] = True
        try:
            return numerator / denominator
        except ArithmeticError:
            return None


def _magnitude(token):
    return Decimal(re.search(_NUMBER, token)[0])


def _extract(fields, key, description, pattern, parse):
    """Explicit columns win. Conflicting alternatives and ranges stay unknown."""
    if key in fields:
        raw = fields[key]
        if not re.fullmatch(pattern, raw):
            raise ValueError(f"{key} 参数需明确单位")
        return parse(raw)
    tokens = re.finditer(r"(?<![A-Za-z0-9_.+~～–—/±−-])(?:" + pattern + r")(?![A-Za-z0-9_.~～–—/−-])", description)
    values = {parse(m[0]) for m in tokens}
    return values.pop() if len(values) == 1 else None


def _temperature_range(fields):
    # 仅接受有标签且单位明确的工作温度。储存、回流焊、温循条件不作额定值。
    raw = [fields["operating_temperature"]] if "operating_temperature" in fields else []
    for key in ("规格", "参数", "description"):
        for item in re.split(r"[;；]", fields.get(key, "")):
            match = re.fullmatch(r"\s*(?:工作温度(?:范围)?|Operating Temperature(?: Range)?)\s*[=:：]\s*(.*)",
                                 item, re.I)
            if match:
                raw.append(match[1])
    ranges = set()
    for item in raw:
        item = unicodedata.normalize("NFKC", item).replace("−", "-")
        match = re.fullmatch(rf"\s*([+-]?{_NUMBER})\s*(?:°C)?\s*(?:~|至|to)\s*([+-]?{_NUMBER})\s*°C\s*",
                             item, re.I)
        if not match or Decimal(match[1]) >= Decimal(match[2]):
            return {}
        ranges.add((Decimal(match[1]), Decimal(match[2])))
    if len(ranges) != 1:
        return {}
    low, high = ranges.pop()
    return {"temp_min_c": low, "temp_max_c": high}


def catalog_specs(fields, category):
    text = " ".join(fields.get(k, "") for k in ("description", "productName", "规格", "参数"))
    text = re.sub(r"\s*([~～–—−-])\s*", r"\1", text)
    if category in CAPS and "tempco" in fields and re.fullmatch(
            r"X7R|X5R|C0G|NP0|Y5V|Z5U", fields["tempco"], re.I):
        fields = fields.copy()
        fields.setdefault("dielectric", fields.pop("tempco").upper())
    data = _temperature_range(fields)
    if category in PASSIVES:
        pattern, parser, unit = _NOMINAL["capacitor" if category in CAPS else category]
        nominal = _extract(fields, "value", text, pattern, parser)
        if nominal is not None:
            data.update(value_base=nominal, unit=unit)
    # An IC's input or output voltage is not a voltage rating.
    passive = text if category in PASSIVES else ""
    data["voltage_rating_v"] = _extract(fields, "voltage", passive, rf"{_NUMBER}\s*[mkK]?[Vv]", parse_voltage)
    data["power_rating_w"] = _extract(fields, "power", passive, rf"(?:\d+/\d+\s*W|{_NUMBER}\s*m?W)", _power)
    data["tolerance_pct"] = _extract(fields, "tolerance", passive, rf"(?:±|\+/-)?\s*{_NUMBER}\s*%", _magnitude)
    data["tempco_ppm"] = _extract(fields, "tempco", passive, rf"(?:±|\+/-)?\s*{_NUMBER}\s*ppm/(?:℃|°C|K)", _magnitude)
    data["dielectric"] = _extract(
        fields, "dielectric", text if category in CAPS else "", r"(?i:X7R|X5R|C0G|NP0|Y5V|Z5U)", str.upper
    ) if not fields.get("dielectric") else fields["dielectric"].upper()
    for key in ("temp_min_c", "temp_max_c"):
        if fields.get(key):
            data[key] = fields[key]
    return Specs(**data)


def _part(fields):
    get = fields.get
    lib = _key(get("library_tier", ""))
    if lib and lib not in _LIBRARIES:
        raise ValueError("库类型不明确")
    if get("currency", "CNY").upper() not in {"CNY", "RMB", "人民币", "元"}:
        raise ValueError("仅支持人民币报价")
    description = " ".join(get(k, "") for k in ("description", "productName"))
    status = lifecycle_status(get("productCycle"), description, declared=get("eol_status"))
    required = {"voltage", "pin_map", "eol_status", "datasheet_ref"}
    category = normalize_category(get("category"))
    if category in CAPS or category == "unknown":
        required.add("dielectric")
    count = len(required.intersection(fields))
    confidence = ("FIELDS_PRESENT_PENDING_VERIFY" if count == len(required) else
                  "PARTIAL_PENDING_VERIFY" if count else "PENDING_VERIFY")
    breaks = sorted(k for k in fields if isinstance(k, int))
    if breaks:
        if get("price_tiers") or get("price"):
            raise ValueError("多列阶梯价与其他报价同时有值")
        fields["price_tiers"] = ";".join(f"{qty}+:{fields[qty]}" for qty in breaks)
    pads = {k: get("pad_" + k) for k in ("length_mm", "width_mm", "pitch_mm")}
    return CatalogPart(
        pads=pads if any(pads.values()) else None, tape_length_mm=get("tape_length_mm"),
        tape_rotation_deg=get("tape_rotation_deg"),
        lcsc=get("lcsc", "").upper(), mpn=get("mpn"), manufacturer=get("manufacturer"),
        category=category, footprint=get("footprint"),
        library_tier=_LIBRARIES.get(lib), price_tiers=_prices(get("price_tiers"), get("price")),
        specs=catalog_specs(fields, category),
        datasheet_ref=get("datasheet_ref"), eol_status=status,
        pin1_mark=get("pin1_mark"), exposed_pad=get("exposed_pad"),
        internal_shorts=json.loads(get("internal_shorts")) if get("internal_shorts") else None,
        pin_map=_pins(get("pin_map")), param_confidence=confidence,
        **{name: _count(get(name)) for name in ("stock", "moq", "mpq", "reel_qty", "pin_count")})


def _timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError("报价时间应为带时区的 ISO 8601 日期时间") from None
    if stamp.utcoffset() is None:
        raise ValueError("报价时间必须包含时区")
    return stamp


def _parse(stream, raw, source, captured_at):
    reader = csv.reader(stream, strict=True)
    header = next(reader, [])
    keys = [_column(h) for h in header]
    recognized = [k for k in keys if k]
    if len(set(recognized)) != len(recognized):
        raise ValueError("表头重复或别名冲突")
    if not {"lcsc", "mpn", "manufacturer"} <= set(keys) or not any(map(_price_header, header)):
        raise ValueError("需要商品编号、型号、品牌及人民币单价或阶梯价表头")
    stamp = _timestamp(captured_at) if captured_at else None
    parts = []
    demo = False
    for row in reader:
        if not any(c.strip() for c in row):
            continue
        if len(row) != len(header) or any("\0" in v or (k not in (None, "price", "price_tiers")
                                         and re.search(r"[\r\n]", v)) for k, v in zip(keys, row)):
            raise ValueError(f"第 {reader.line_num} 行列数异常或包含换行、空字符")
        fields = {k: v.strip() for k, v in zip(keys, row, strict=True)
                  if k and v.strip().casefold() not in {"", "-", "—", "--", "n/a", "暂无"}}
        label = fields.get("source_type")
        if label and label not in (source, SourceType.DEMO_SYNTHETIC):
            raise ValueError("来源冲突，导出表不可声明为官方或已核验快照")
        demo |= label == SourceType.DEMO_SYNTHETIC
        if "captured_at" in fields:
            actual = _timestamp(fields["captured_at"])
            if stamp and actual != stamp:
                raise ValueError("采集时间冲突，请按同一时点拆分报价")
            stamp = actual
        elif not captured_at:
            raise ValueError("缺少采集时间，请提供含时区的报价采集时间（命令行参数 --captured-at）")
        try:
            parts.append(_part(fields))
        except ValueError as exc:
            raise ValueError(f"第 {reader.line_num} 行报价无效，{exc}") from exc
    if not parts:
        raise ValueError("报价表没有数据行")
    if demo:
        source = SourceType.DEMO_SYNTHETIC
    identity = sha256(raw + stamp.isoformat().encode()).hexdigest()[:20]
    return CatalogSnapshot(snapshot_id=f"{source}_{identity}", source_type=source,
                           currency="CNY", captured_at=stamp, parts=tuple(parts))


def parse_catalog(raw: bytes, *, xlsx=False, captured_at=None) -> CatalogSnapshot:
    if not 0 < len(raw) <= _LIMIT:
        raise ValueError("报价文件应非空且不超过 8 MiB")
    source = SourceType.USER_EXPORT_CSV
    if xlsx:
        source = SourceType.USER_EXPORT_XLSX
        stream = read_sheet(BytesIO(raw), price_header=_price_header, ignore_header=_FOREIGN.search)
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
        stream = StringIO(text.removeprefix("\ufeff"), newline="")
    try:
        return _parse(stream, raw, source, captured_at)
    except csv.Error as exc:
        raise ValueError("报价 CSV 格式无效") from exc


def import_catalog(path, *, captured_at=None) -> CatalogSnapshot:
    path = Path(path)
    if path.suffix.lower() not in {".csv", ".xlsx"}:
        raise ValueError("仅支持 CSV 和 XLSX")
    with path.open("rb") as stream:
        return parse_catalog(stream.read(_LIMIT + 1), xlsx=path.suffix.lower() == ".xlsx", captured_at=captured_at)


def checklist(snapshot):
    lines = ["# 缺证清单", "", f"{snapshot.source_type} · {snapshot.snapshot_id}",
             "", "PENDING_VERIFY · 仅供补证，未经核验不得用于生产。请按类别核对原厂数据手册和引脚图。", ""]
    for p in snapshot.parts:
        missing = [k for k in ("footprint", "stock", "moq", "mpq", "reel_qty", "library_tier",
                                "price_tiers", "pin_count", "pin_map", "datasheet_ref", "pads", "tape_rotation_deg", "tape_length_mm")
                   if getattr(p, k) is None]
        if p.category == "unknown":
            missing.append("category")
        if p.eol_status in (None, "UNKNOWN"):
            missing.append("eol_status")
        fields = ["value_base", "voltage_rating_v", "temp_min_c", "temp_max_c"]
        if p.category == "resistor":
            fields.extend(("power_rating_w", "tolerance_pct", "tempco_ppm"))
        else:
            fields.append("dielectric")
        missing.extend(f"specs.{k}" for k in fields if getattr(p.specs, k) is None)
        if missing:
            lines.append(f"- [ ] {p.lcsc}  核实适用项 " + "、".join(f"`{k}`" for k in missing))
    return "\n".join(lines) + "\n"


def export_catalog(snapshot, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise ValueError("请提供新的空目录，避免覆盖已有快照")
    for name, text in (("catalog.json", snapshot.model_dump_json(indent=2)),
                       ("missing_evidence_checklist.md", checklist(snapshot))):
        with (out / name).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
