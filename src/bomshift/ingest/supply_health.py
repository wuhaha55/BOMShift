"""Deterministic stress scenarios. No price forecasts or external requests."""
from collections import Counter
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from fractions import Fraction
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, model_validator

SCENARIOS = {"normal": ("常规", (1, 5, 20), 40), "peak": ("备货季", (2, 10, 30), 40),
             "shortage": ("紧缺期", (5, 20, 50), 35)}
STABILITY = {"ALREADY_BASIC": 100, "ALREADY_PREFERRED": 80, "CANDIDATE_FOUND": 60, "MANUAL_REVIEW": 30}
PENALTY = {"warn": 4, "high": 8, "critical": 15}
Market = Literal["normal", "peak", "shortage"]
Boards = Annotated[int, Field(strict=True, gt=0, le=100000000)]


class Notice(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True,
                              str_min_length=1, str_max_length=256)
    id: str
    lcsc: str | None = Field(None, pattern=r"^C[0-9]+$")
    keyword: str | None = None
    category: str | None = None
    severity: Literal["warn", "high", "critical"]
    title: str
    source_url: str
    published_at: str
    source_type: str

    @model_validator(mode="after")
    def check_source(self):
        if not (self.lcsc or self.keyword or self.category):
            raise ValueError("公告缺少匹配条件")
        HttpUrl(self.source_url)
        datetime.fromisoformat(self.published_at)
        return self


Notices = Annotated[list[Notice], Field(max_length=64)]


def _category(row):
    prefix = re.match("[A-Z]+", row["designator"].upper())
    inferred = {"U": "ic", "IC": "ic", "Y": "晶振", "X": "晶振", "J": "连接器",
                "P": "连接器", "CN": "连接器", "R": "电阻", "C": "电容"}
    return (row.get("category") or inferred.get(prefix[0] if prefix else "", "")).casefold()


def _matches(n, row, category):
    # Additional selectors narrow a match, never broaden a part-specific warning.
    codes = {str(row.get(key, "")).upper() for key in ("lcsc", "matched_lcsc", "suggested_lcsc")}
    if (n.lcsc and n.lcsc not in codes) or (n.category and n.category.casefold() != category):
        return False
    if n.keyword:
        words = {str(row.get(k, "")).casefold() for k in
                 ("designator", "value", "mpn", "matched_mfr", "suggested_mfr", "manufacturer")}
        if n.keyword.casefold() not in words | {category}:
            return False
    return True


def _life(record):
    for flag in ("EOL", "NRND"):
        if str(record.get(flag, record.get(flag.lower(), ""))).upper() in {"1", "TRUE", "YES", flag}:
            return flag
        if any(str(record.get(k, "")).upper() == flag for k in ("lifecycle", "eol_status", "status")):
            return flag
    return ""


def _mirror_date(stamp):
    if not stamp:
        return None
    try:
        start = datetime.fromisoformat(stamp)
    except ValueError:
        start = parsedate_to_datetime(stamp)
    if start.tzinfo:
        start = start.astimezone(timezone.utc)
    return start.date()


def supply_health(rows, boards=5, market="normal", notices=None, meta=None, eval_date=None):
    boards = TypeAdapter(Boards).validate_python(boards)
    if market not in SCENARIOS:
        raise ValueError("未知市场情景")
    label, thresholds, partial = SCENARIOS[market]
    notices = TypeAdapter(Notices).validate_python([] if notices is None else notices)
    if len({n.id for n in notices}) != len(notices):
        raise ValueError("公告编号重复")
    meta = meta or {}
    mirror = _mirror_date(meta.get("last_modified"))
    today = mirror if eval_date is None else eval_date
    if isinstance(today, str):
        today = date.fromisoformat(today)
    if isinstance(today, datetime):
        today = today.date()
    age = max(0, (today - mirror).days) if mirror else None
    populated = [r for r in rows if r["status"] != "DNP"]
    count = len(populated)
    brands = Counter()
    stock_points = stable = unknown = low = key_count = single = manual = obsolete = 0
    hits, risks = {}, []
    for row in populated:
        ref, status = row["designator"], row["status"]
        category = _category(row)
        critical = category in {"ic", "mcu", "pmic", "晶振", "crystal", "oscillator", "连接器", "connector"}
        notes = []
        bad = False
        qty = int(row.get("qty_per_board", 1))
        if qty < 1:
            raise ValueError("每板数量须为正整数")
        stock = row.get("stock")
        coverage = None
        if stock is None:
            unknown += 1
            notes.append("库存未核实")
            stock_points += 50
        else:
            coverage = Fraction(stock, qty * boards)
            band = sum(coverage >= t for t in thresholds)
            stock_points += (0, partial, 75, 100)[band]
            if band < 3:
                low += 1
                bad = band == 0
                notes.append("库存低于情景安全线")
        pending = critical and status == "MANUAL_REVIEW"
        stable += STABILITY[status] * (3 if pending and market != "normal" else 4)
        if pending:
            manual += 1
            notes.append("交期待核实")
        if critical:
            key_count += 1
            if not row.get("second_source"):
                single += 1
                notes.append("第二来源未核实")
        brand_name = (row.get("manufacturer") or row.get("brand") or "").strip()
        if brand_name:
            brands[brand_name.casefold()] += 1
        code = row.get("matched_lcsc") or row.get("lcsc") or row.get("suggested_lcsc")
        life = _life(row) or _life(meta) or _life(meta.get("parts", {}).get(code, {}))
        if life:
            obsolete += 1
            bad = True
            notes.append(life)
        titles = []
        for n in notices:
            if _matches(n, row, category):
                if n.id not in hits:
                    hits[n.id] = dict(**n.model_dump(exclude_none=True), designators=[])
                hits[n.id]["designators"].append(ref)
                bad |= n.severity != "warn"
                titles.append(f"{n.title} [{n.source_type}]")
                notes.append("模拟公告" if n.source_type == "DEMO_SYNTHETIC" else "公告命中")
        risks.append(dict(designator=ref, coverage=float(coverage) if coverage is not None else None,
                          level="bad" if bad else "warn" if notes else "ok",
                          note=" · ".join(dict.fromkeys(notes)), notices=titles))

    known = sum(brands.values())
    share = Fraction(max(brands.values()), known) if known else None
    # Concentration costs up to 10 points above 50%; unverified sources cost 10 or 14.
    brand_loss = max(0, 20 * share - 10) if known else 5
    source_loss = Fraction(single * (14 if market == "shortage" else 10), key_count or 1)
    age_loss = 3 if age is None or age > 30 else 0
    notice_loss = sum(PENALTY[n["severity"]] for n in hits.values())
    life_loss = 8 * obsolete
    dimensions = {}

    def dimension(key, name, points, maximum, reason):
        score = int(max(0, points) + Fraction(1, 2)) if count else 0
        dimensions[key] = dict(name=name, score=score, max=maximum, reason=reason if count else "无装配位号")

    dimension("stock", "库存覆盖", Fraction(stock_points*35, 100*(count or 1)), 35,
              f"{low} 个低于安全线，{unknown} 个库存未知按 50% 计")
    dimension("stability", "库属性与交期", Fraction(stable*30, 400*(count or 1)), 30,
              f"{manual} 个关键位号待核交期，备货季与紧缺期按 75% 计")
    brand = f"已识别 {known} 个位号，最大厂商占 {float(share):.0%}" if known else "厂商未知，扣 5 分"
    dimension("sources", "品牌与单源", 20-brand_loss-source_loss, 20,
              f"{brand}，{single}/{key_count} 个关键位号无第二来源证据")
    dimension("market", "时效与公告", 15-age_loss-life_loss-notice_loss, 15,
              f"账龄扣 {age_loss}，停产或不推荐新设计扣 {life_loss}，公告扣 {notice_loss}，最低 0 分")
    score = sum(d["score"] for d in dimensions.values())
    grade = "A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55 else "D"
    demo = sum(n["source_type"] == "DEMO_SYNTHETIC" for n in hits.values())
    warnings = [f"{n} {text}" for n, text in (
        (obsolete, "项 EOL / NRND"), (demo, "项模拟公告命中"), (len(hits)-demo, "项外部公告命中"),
        (low, "颗库存覆盖偏低"), (manual, "颗需核实交期"), (unknown, "颗库存未核实"),
        (single, "颗需核实第二来源")) if n]
    if age_loss:
        warnings.insert(0, "镜像账龄未知" if age is None else "镜像超过 30 天，请刷新")
    if not count:
        warnings = ["无装配位号"]
    return dict(score=score, grade=grade, scenario=market, scenario_label=label, boards=boards,
                dimensions=dimensions, top_warnings=warnings[:3], matched_notices=list(hits.values()),
                row_risks=risks, last_modified=meta.get("last_modified"), age_days=age,
                eval_date=today.isoformat() if today else None, thresholds=thresholds,
                stock_source="BASIC_REF_DB", as_of=mirror.isoformat() if mirror else None,
                stock_note="镜像参考库存，非国内实时库存/价格，未导入真实报价前仅供情景推演")
