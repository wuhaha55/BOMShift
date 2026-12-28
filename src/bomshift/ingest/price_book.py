"""Local CNY evidence and serial, interruptible replenishment."""
import csv
import json
import math
import os
import random
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bomshift.normalize.categories import normalize_category

CN = timezone(timedelta(hours=8))
STATIC = "LAST_TIER_STATIC_FALLBACK"
FIELDS = {
    "lcsc": "商品编号", "mpn": "型号", "brand": "品牌", "package": "封装",
    "category": "分类", "library_tier": "库类型", "price_basis": "价格口径",
    "last_tier_ref": "展示末档参考(非起订)", "stock": "库存", "moq": "最小起订量",
    "mpq": "最小包装量", "reel": "整盘", "params": "规格参数", "description": "描述",
    "datasheet_url": "数据手册", "fetched_at": "采集时间", "eol_status": "生命周期",
}
SCHEMA = """CREATE TABLE IF NOT EXISTS parts (
    lcsc TEXT PRIMARY KEY CHECK(lcsc=upper(lcsc)), mpn TEXT, brand TEXT, package TEXT,
    category TEXT, library_tier TEXT, price_tiers TEXT, price_basis TEXT, last_tier_ref TEXT,
    stock INTEGER, moq INTEGER, mpq INTEGER, reel INTEGER, params TEXT, description TEXT,
    datasheet_url TEXT, source_url TEXT, fetched_at TEXT, fail_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT, last_fail_at TEXT, eol_status TEXT,
    reference_sources TEXT, reference_currency TEXT, reference_fetched_at TEXT,
    CHECK(price_basis != 'LAST_TIER_STATIC_FALLBACK' OR price_tiers IS NULL))"""


def data_dir():
    value = os.getenv("BOMSHIFT_DATA_DIR", "").strip()
    return Path(value) if value else Path.home() / ".bomshift"


def _time(value=None):
    if value is None:
        return datetime.now(CN).replace(microsecond=0)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=CN)


@contextmanager
def _db(book_path):
    path = Path(book_path) if book_path else data_dir() / "price_book.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute(SCHEMA)
            columns = {r["name"] for r in db.execute("PRAGMA table_info(parts)")}
            for name in ("reference_sources", "reference_currency", "reference_fetched_at"):
                if name not in columns:
                    db.execute(f"ALTER TABLE parts ADD COLUMN {name} TEXT")
            if "eol_status" not in columns:
                from bomshift.ingest.quote_fetch import detect_eol_status

                db.execute("ALTER TABLE parts ADD COLUMN eol_status TEXT")
                db.create_function("detect_eol", 1, detect_eol_status)
                db.execute("UPDATE parts SET eol_status=detect_eol(description) WHERE description IS NOT NULL")
            yield db
    except sqlite3.Error as exc:
        raise OSError(f"行情库 {path}: {exc}") from exc


def _code(value):
    code = value.strip().upper()
    if not code:
        raise ValueError("缺少商品编号")
    return code


def _lifecycle(part):
    from bomshift.ingest.quote_fetch import detect_eol_status

    return part.get("eol_status") or detect_eol_status(part.get("description"))


def _save(db, part, now):
    row = {k: part.get(k) for k in (*FIELDS, "source_url")}
    row["eol_status"] = _lifecycle(part)
    row["lcsc"] = _code(row["lcsc"] or "")
    row["fetched_at"] = _time(row["fetched_at"] or now).isoformat()
    tiers = part.get("price_tiers")
    if row["price_basis"] == STATIC:
        tiers = None
    if isinstance(tiers, str):
        tiers = json.loads(tiers)
    row["price_tiers"] = json.dumps([[int(q), str(p)] for q, p in tiers]) if tiers else None
    if not row["price_basis"]:
        row["price_basis"] = "IMPORTED_LADDER" if tiers else "UNPRICED"
    updates = ",".join(f"{k}=excluded.{k}" for k in row if k not in ("lcsc", "eol_status"))
    # Explicit evidence wins. A description alone must not replace an existing status.
    updates += ",eol_status=coalesce(?,nullif(parts.eol_status,''),excluded.eol_status)"
    db.execute(f"INSERT INTO parts ({','.join(row)}) VALUES ({','.join('?' for _ in row)}) "
               f"ON CONFLICT(lcsc) DO UPDATE SET {updates},fail_count=0,last_error=NULL,last_fail_at=NULL",
               (*row.values(), part.get("eol_status") or None))


def upsert_part(lcsc, *, book_path=None, now=None, **fields):
    part = lcsc if isinstance(lcsc, dict) else dict(lcsc=lcsc, **fields)
    with _db(book_path) as db:
        _save(db, part, now)


def upsert_reference(lcsc, data, *, book_path=None, now=None):
    payload = {key: data.get(key) or [] for key in ("sources", "errors")}
    currency = "USD" if payload["sources"] else None
    stamp = _time(now).isoformat()
    with _db(book_path) as db:
        db.execute("""INSERT INTO parts(lcsc,reference_sources,reference_currency,reference_fetched_at)
                      VALUES (?,?,?,?) ON CONFLICT(lcsc) DO UPDATE SET
                      reference_sources=excluded.reference_sources,
                      reference_currency=excluded.reference_currency,
                      reference_fetched_at=excluded.reference_fetched_at""",
                   (_code(lcsc), json.dumps(payload, ensure_ascii=False), currency, stamp))


def cached_reference(row, now, *, book_only=False):
    if not row or not row["reference_sources"] or not row["reference_fetched_at"]:
        return None
    stamp = row["reference_fetched_at"]
    try:
        if not book_only and not is_fresh({"fetched_at": stamp}, 24, now):
            return None
        payload = json.loads(row["reference_sources"])
        return dict(sources=payload["sources"], errors=payload["errors"],
                    currency=row["reference_currency"], fetched_at=stamp)
    except (ValueError, KeyError, TypeError):
        return None


def record_failure(lcsc, error, *, book_path=None, now=None):
    with _db(book_path) as db:
        db.execute("""INSERT INTO parts(lcsc,fail_count,last_error,last_fail_at) VALUES (?,1,?,?)
                      ON CONFLICT(lcsc) DO UPDATE SET fail_count=fail_count+1,
                      last_error=excluded.last_error,last_fail_at=excluded.last_fail_at""",
                   (_code(lcsc), str(error), _time(now).isoformat()))


def _decode(record):
    row = dict(record)
    row["eol_status"] = _lifecycle(row)
    if row["price_tiers"]:
        row["price_tiers"] = json.loads(row["price_tiers"])
    return row


def get_part(lcsc, *, book_path=None):
    with _db(book_path) as db:
        row = db.execute("SELECT * FROM parts WHERE lcsc=?", (_code(lcsc),)).fetchone()
        return _decode(row) if row else None


def is_fresh(row, max_age_hours, now=None):
    if not row or not row["fetched_at"]:
        return False
    age = (_time(now) - _time(row["fetched_at"])).total_seconds()
    return max_age_hours is None or (max_age_hours > 0 and 0 <= age <= max_age_hours * 3600)


def _all(book_path):
    with _db(book_path) as db:
        return {r["lcsc"]: _decode(r) for r in db.execute("SELECT * FROM parts ORDER BY lcsc")}


def seed_groups(seed="common"):
    from bomshift.ingest.basic_matcher import index

    if seed != "common":
        raise ValueError("仅支持 common 种子池")
    mirror = index()
    aliases = {
        "Chip Resistor - Surface Mount": "resistor",
        "Multilayer Ceramic Capacitors MLCC - SMD/SMT": "mlcc_cap",
        "Inductors (SMD)": "inductor", "bead": "ferrite_bead",
        "Fast Recovery / High Efficiency Diodes": "diode", "Diodes - General Purpose": "diode",
        "ESD And Surge Protection (TVS/ESD)": "esd",
    }
    groups = {k: [] for k in ("basic", "resistor", "mlcc_cap", "inductor", "ferrite_bead",
                              "diode", "led", "mosfet", "bjt", "esd", "tvs")}
    for code, item in mirror.codes.items():
        if item["tier"] == "basic":
            groups["basic"].append(code)
        elif item["tier"] == "preferred":
            name = item.get("category") or mirror.records[code].get("subcategory")
            category = aliases.get(name, normalize_category(name))
            if category in groups:
                groups[category].append(code)
    return list(groups.values())


def seed_codes(seed="common"):
    return [code for group in seed_groups(seed) for code in group]


def stats(max_age_hours=72, seed="common", now=None, *, book_path=None):
    rows = _all(book_path)
    seeds = set(seed_codes(seed))
    valid = {c for c, r in rows.items() if r["fetched_at"]}
    covered = len(seeds & valid)
    now = _time(now)
    fresh = sum(is_fresh(r, max_age_hours, now) for r in rows.values())
    return dict(total=len(rows), priced=sum(bool(r["price_tiers"]) for r in rows.values()),
                static_fallback=sum(r["price_basis"] == STATIC for r in rows.values()),
                fresh=fresh, stale=len(valid)-fresh, failed=sum(bool(r["fail_count"]) for r in rows.values()),
                seed_total=len(seeds), seed_covered=covered,
                coverage_pct=round(100 * covered / len(seeds), 2) if seeds else 0)


def import_csv(path, *, book_path=None):
    from bomshift.ingest.catalog_importer import _prices

    count = 0
    stamp = datetime.fromtimestamp(Path(path).stat().st_mtime, CN).replace(microsecond=0)
    with Path(path).open(encoding="utf-8-sig", newline="") as stream, _db(book_path) as db:
        reader = csv.DictReader(stream, strict=True)
        if "商品编号" not in (reader.fieldnames or []):
            raise ValueError("缺少商品编号列")
        for row in reader:
            if (row.get("币种") or "CNY").strip().upper() not in {"CNY", "RMB", "人民币", "元"}:
                raise ValueError("仅支持人民币报价")
            part = {k: (row.get(v) or "").strip() or None for k, v in FIELDS.items()}
            for k in ("stock", "moq", "mpq", "reel"):
                if part[k]:
                    part[k] = int(part[k].replace(",", ""))
            if part["price_basis"] != STATIC:
                unit = (row.get("单价(元)") or "").strip()
                tiers = _prices((row.get("阶梯价") or "").strip(), unit) or ()
                if any(t.max_qty is not None for t in tiers):
                    raise ValueError("请使用 N+:单价 格式，不能丢弃数量上限")
                part["price_tiers"] = [[t.min_qty, str(t.unit_price)] for t in tiers]
                if unit and not part["price_basis"]:
                    part["price_basis"] = "IMPORTED_UNIT"
            _save(db, part, stamp)
            count += 1
    return count


def csv_row(part):
    row = {v: part.get(k) for k, v in FIELDS.items()}
    row["生命周期"] = _lifecycle(part) or ""
    tiers = [] if part["price_basis"] == STATIC else part["price_tiers"] or []
    row.update({"币种": "CNY", "单价(元)": "", "阶梯价": ";".join(f"{q}+:{p}" for q, p in tiers)})
    return row


def write_csv(out, rows):
    from bomshift.ingest.quote_fetch import COLUMNS

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    # parse_catalog accepts one snapshot time. Never make older evidence appear newer.
    stamp = min((_time(r["采集时间"]) for r in rows), default=None)
    with out.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row | {"采集时间": stamp.isoformat()})


def export_csv(out, *, codes=None, max_age_hours=None, now=None, book_path=None):
    parts = _all(book_path)
    keys = parts if codes is None else dict.fromkeys(map(_code, codes))
    now = _time(now)
    rows = [csv_row(parts[c]) for c in keys if is_fresh(parts.get(c), max_age_hours, now)]
    write_csv(out, rows)
    return len(rows)


@contextmanager
def refresh_lock():
    path = data_dir() / "price_book.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if time.time() - path.stat().st_mtime >= 7200:
            path.unlink()
    except FileNotFoundError:
        pass
    try:
        lock = path.open("x")
    except FileExistsError as exc:
        raise ValueError(f"已有补库任务，锁文件 {path}") from exc
    try:
        with lock:
            lock.write(str(os.getpid()))
        yield path
    finally:
        path.unlink(missing_ok=True)


def _backoff(row, now):
    if not row or not row["fail_count"] or not row["last_fail_at"]:
        return False
    hours = min(24, 2 ** min(5, row["fail_count"] - 1))
    return now - _time(row["last_fail_at"]) < timedelta(hours=hours)


def refresh(*, limit=10, delay=3., jitter=2., max_age_hours=72, seed="common", ladder="auto",
            timeout=30., getter=None, sleep=None, ladder_getter=None, now=None, book_path=None):
    from bomshift.ingest import quote_fetch as qf

    if limit < 1 or timeout <= 0 or any(not math.isfinite(x) or x < 0
                                      for x in (delay, jitter, max_age_hours, timeout)):
        raise ValueError("limit、timeout 须为正数，间隔、抖动和有效期须非负且有限")
    with refresh_lock() as lock:
        rows = _all(book_path)
        start = _time(now)
        candidates = []
        skipped = 0
        for group in seed_groups(seed):
            eligible = []
            for code in group:
                row = rows.get(code)
                if is_fresh(row, max_age_hours, start):
                    continue
                if _backoff(row, start):
                    skipped += 1
                else:
                    eligible.append(code)
            random.shuffle(eligible)
            candidates.extend(eligible)
        pace = qf.Pace(max(delay, 1.5), jitter=jitter, stop_on_429=True)
        client = getter or qf.HttpGetter(timeout)
        requested = []
        failed = []
        modes = set()
        stop = None
        for code in candidates[:limit]:
            lock.touch(exist_ok=True)
            requested.append(code)
            result = qf.fetch_quotes(codes=[code], out=None, refresh=True, pace=pace, timeout=timeout,
                                     getter=client, sleep=sleep, now=now, ladder=ladder,
                                     ladder_getter=ladder_getter, book_path=book_path)
            if result["ok"]:
                modes.add(result["price_basis"])
            else:
                failure = result["failed"][0]
                failed.append(failure)
                if failure["reason"] in qf.BLOCK_REASONS:
                    stop = failure["reason"]
                    break
        counts = stats(max_age_hours, seed, now, book_path=book_path)
        return dict(requested=requested, ok=len(requested)-len(failed), failed=failed,
                    stopped_reason=stop, skipped_backoff=skipped, seed_total=counts["seed_total"],
                    coverage_pct=counts["coverage_pct"],
                    price_basis="MIXED" if len(modes) > 1 else next(iter(modes), "NONE"))
