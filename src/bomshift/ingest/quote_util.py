"""Quote timestamps, display values and the shared CNY CSV contract."""
import re
from datetime import datetime, timedelta, timezone

from bomshift.ingest.lifecycle import detect_eol_status
from bomshift.schemas import PriceTier

CN = timezone(timedelta(hours=8))
STATIC = "LAST_TIER_STATIC_FALLBACK"
RENDERED = "RENDERED_LADDER"
USD_REFERENCE = "USD_LADDER_REFERENCE"
IMPORTED_LADDER = "IMPORTED_LADDER"
IMPORTED_UNIT = "IMPORTED_UNIT"
UNPRICED = "UNPRICED"
UNKNOWN = "UNKNOWN"

# Keep the exported column order independent of SQLite schema/migration order.
CSV_FIELDS = {
    "lcsc": "商品编号", "mpn": "型号", "brand": "品牌", "package": "封装", "category": "分类",
    "unit": "单价(元)", "price_tiers": "阶梯价", "price_basis": "价格口径", "last_tier_ref": "展示末档参考(非起订)",
    "currency": "币种", "stock": "库存", "moq": "最小起订量", "mpq": "最小包装量", "reel": "整盘",
    "library_tier": "库类型", "fetched_at": "采集时间", "description": "描述", "params": "规格参数",
    "datasheet_url": "数据手册", "eol_status": "生命周期",
}
COLUMNS = list(CSV_FIELDS.values())
FIELDS = {k: v for k, v in CSV_FIELDS.items() if k not in ("unit", "price_tiers", "currency")}


def summarize_basis(modes):
    distinct = set(modes)
    return "MIXED" if len(distinct) > 1 else next(iter(distinct), "NONE")


def quote_time(value=None):
    if value is None:
        return datetime.now(CN).replace(microsecond=0)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=CN)


def now_cn():
    return quote_time().isoformat()


def require_cny(currency):
    if currency.upper() not in {"CNY", "RMB", "人民币", "元"}:
        raise ValueError("仅支持人民币报价")


def display_price(value, symbols):
    text = str(value).translate(str.maketrans("", "", symbols + ",")).strip()
    return text if re.fullmatch(r"\d+(?:\.\d+)?", text) else None


def parse_count(text):
    if re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", text):
        return int(text.replace(",", ""))
    return None


def parse_prices(tiers, unit):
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


def part_lifecycle(part):
    return part.get("eol_status") or detect_eol_status(part.get("description"))


def csv_row(part):
    row = {v: part.get(k) for k, v in FIELDS.items()}
    row["生命周期"] = part_lifecycle(part) or ""
    # Static display prices must stay out of both payable price columns.
    tiers = [] if part["price_basis"] == STATIC else part["price_tiers"] or []
    row.update({"币种": "CNY", "单价(元)": "", "阶梯价": ";".join(f"{q}+:{p}" for q, p in tiers)})
    return row


def part_from_csv(row):
    require_cny((row.get("币种") or "CNY").strip())
    part = {k: (row.get(v) or "").strip() or None for k, v in FIELDS.items()}
    for k in ("stock", "moq", "mpq", "reel"):
        if part[k]:
            part[k] = int(part[k].replace(",", ""))
    if part["price_basis"] != STATIC:
        unit = (row.get("单价(元)") or "").strip()
        tiers = parse_prices((row.get("阶梯价") or "").strip(), unit) or ()
        if any(t.max_qty is not None for t in tiers):
            raise ValueError("请使用 N+:单价 格式，不能丢弃数量上限")
        part["price_tiers"] = [[t.min_qty, str(t.unit_price)] for t in tiers]
        if unit and not part["price_basis"]:
            part["price_basis"] = IMPORTED_UNIT
    return part
