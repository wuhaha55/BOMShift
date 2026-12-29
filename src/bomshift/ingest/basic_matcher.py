"""Offline candidate search only. Never authorizes writeback or reads mirror prices."""
import csv
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from email.utils import parsedate_to_datetime

from bomshift.schemas import CatalogPart, CatalogSnapshot, Specs
from functools import lru_cache
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from datetime import datetime, timezone
from shutil import copyfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from bomshift.normalize.categories import TIER1_AUTO, TIER2_MANUAL, classify_scan_category, normalize_category
from .passive_defaults import apply_defaults, default_fields
from .scan_components import footprint, matches, parse_component, requirements
from .csv_parser import _ALIASES, _flag
from .xlsx import read_sheet
from .supply_health import supply_health
from bomshift.normalize.units import parse_capacitance, parse_resistance, parse_voltage, passive_package, parse_specs, spec_tokens

DATA = Path(__file__).parents[1] / "data"
META = json.loads((DATA / "basic_ref_meta.json").read_text("utf8"))
CACHE = Path.home() / ".bomshift/basic_ref_parts.csv"
FIELDS = {"lcsc", "mfr", "package", "attributes", "stock", "datasheet", "basic", "preferred"}
EXTRA = {"rds(on)": "rds", "vf": "vf", "illuminationcolor": "color", "发光颜色": "color",
         "voltage-forward(vf)": "vf", "voltage-forward(vf@if)": "vf",
         "current": "amps", "电流": "amps", "currentrating": "amps", "dcr": "dcr",
         "manufacturer": "manufacturer", "brand": "manufacturer", "品牌": "manufacturer",
         "制造商": "manufacturer", "secondsource": "second_source", "第二来源": "second_source",
         "eol": "eol", "nrnd": "nrnd", "eolstatus": "lifecycle", "lifecycle": "lifecycle", "生命周期": "lifecycle",
         "mfr": "mpn", "locked": "lock", "lock": "lock", "ref": "ref",
         "voltage(v)": "volts", "voltagerating(v)": "volts", "voltage": "volts", "voltagerating": "volts", "耐压": "volts", "额定电压": "volts",
         "power(w)": "watts", "power": "watts", "功率": "watts", "power(watts)": "watts", "额定功率": "watts",
         "tolerance": "tol", "精度": "tol", "dielectric": "dielectric", "介质": "dielectric"}


def package(text):
    return passive_package(text) if not text.upper().startswith("L") else None


def power(text):
    match = re.fullmatch(r"(\d+/\d+|\d*\.?\d+)\s*(m?)[Ww]", text)
    if not match:
        raise ValueError("功率单位不明确")
    return Fraction(match[1]) / (1000 if match[2] else 1)


def tolerance(text):
    parsed = re.fullmatch(r"(?:±|\+/-)?(\d*\.?\d+)%", text)
    if not parsed:
        raise ValueError("无效精度")
    return Decimal(parsed[1])


def dielectric(text):
    return text.upper().replace("NP0", "C0G")


def specs(kind, value, options):
    """Exact value and all explicitly supplied requirements must parse."""
    number = (parse_resistance if kind == "R" else parse_capacitance)(value)
    requirements = {}
    for token in options:
        if token.endswith("%"):
            key, val = "tol", tolerance(token)
        elif token.endswith(("W", "w")) and kind == "R":
            key, val = "watts", power(token)
        elif token.endswith(("V", "v")):
            key, val = "volts", parse_voltage(token)
        elif kind == "C" and dielectric(token) in {"X5R", "X7R", "C0G", "Y5V", "Z5U"}:
            key, val = "dielectric", dielectric(token)
        else:
            raise ValueError("未知规格")
        if requirements.setdefault(key, val) != val:
            raise ValueError("规格冲突")
    return number, requirements


def attributes(row):
    a = json.loads(row["attributes"])
    if not isinstance(a, dict):
        raise ValueError("无效属性")
    if not package(row["package"]):
        return None
    if "Resistance" in a:
        if (str(a.get("Number of Resistors", 1)) != "1" or
                re.search("array|network|阵列|排阻|4D03", a.get("Type", "") + row["mfr"], re.I)):
            return None
        return "R", a["Resistance"], [a.get("Power(Watts)"), a.get("Tolerance"),
                                      a.get("Voltage-Supply(Max)")]
    if "Capacitance" in a:
        material = a.get("Temperature Coefficient") or a.get("Dielectric", "")
        if dielectric(material) in {"X7R", "X5R", "C0G", "Y5V", "Z5U"}:
            return "C", a["Capacitance"], [a.get("Voltage Rating"), material, a.get("Tolerance")]
    return None


class Index:
    def __init__(self, raw):
        reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if not FIELDS.issubset(reader.fieldnames or []):
            raise ValueError("基础库表头不完整")
        self.records = {}
        self.codes = {}
        self.models = defaultdict(list)
        self.passives = defaultdict(list)
        self.components = defaultdict(list)
        for row in reader:
            if None in row or any(row.get(key) is None for key in FIELDS):
                raise ValueError("镜像字段不完整")
            code = "C" + row["lcsc"].removeprefix("C")
            if (not re.fullmatch("C[0-9]+", code) or
                    "1" not in (row["basic"], row["preferred"])):
                raise ValueError("料号或库类型无效")
            if code in self.codes:  # Mirror repeats assembly variants for the same part.
                continue
            item = dict(lcsc=code, mfr=row["mfr"], stock=int(row["stock"] or 0),
                        manufacturer=row.get("manufacturer", ""), stock_known=bool(row["stock"]),
                        tier="basic" if row["basic"] == "1" else "preferred",
                        datasheet_url=row["datasheet"] if row["datasheet"].startswith("https://") else "",
                        attrs_summary=row["package"])
            self.records[code] = row
            self.codes[code] = item
            if row["mfr"]:
                self.models[row["mfr"].casefold()].append(item)
            attrs = json.loads(row["attributes"])
            if not isinstance(attrs, dict):
                raise ValueError("无效属性")
            component = parse_component(row.get("subcategory"), attrs, item)
            if component:
                kind, limits = component
                pkg = footprint(row["package"])
                if pkg:
                    item["attrs_summary"] = " · ".join([row["package"], limits["family"], *map(str, attrs.values())])
                    self.components[kind, pkg].append((item, limits))
                continue
            parsed = attributes(row)
            if not parsed:
                continue
            kind, value, options = parsed
            opts = list(filter(None, options))
            item["attrs_summary"] = " · ".join([row["package"], value, *opts])
            try:
                number, limits = specs(kind, value, opts)
            except (ValueError, ZeroDivisionError):
                continue
            self.passives[kind, package(row["package"]), number].append((item, limits))
        for entries in (*self.passives.values(), *self.components.values()):
            entries.sort(key=lambda pair: (pair[0]["tier"], -pair[0]["stock"]))


@lru_cache(maxsize=1)
def _load(path, mtime):
    raw = path.read_bytes()
    db = Index(raw)
    if path != CACHE or hashlib.sha256(raw).hexdigest() == META["sha256"]:
        db.last_modified = META["last_modified"]
    else:
        stamp = path.with_suffix(".meta.json")
        info = json.loads(stamp.read_bytes()) if stamp.exists() else {}
        db.last_modified = info.get("last_modified") if info.get("sha256") == hashlib.sha256(raw).hexdigest() else None
    return db


def index():
    path = CACHE if CACHE.exists() else DATA / "basic_ref_parts.csv"
    return _load(path, path.stat().st_mtime_ns)


class StaticOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def data_status(max_age_days=7, now=None, extra_snapshots=()):
    """仅核对随包镜像，额外来源由调用方显式提供。"""
    if max_age_days < 0:
        raise ValueError("--max-age-days 不得小于 0")
    meta = json.loads((DATA / "basic_ref_meta.json").read_bytes())
    actual = hashlib.sha256((DATA / "basic_ref_parts.csv").read_bytes()).hexdigest()
    modified = parsedate_to_datetime(meta["last_modified"]).astimezone(timezone.utc)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    age = max(0, (now.astimezone(timezone.utc) - modified).days)
    return dict(basic_db=dict(last_modified=meta["last_modified"], sha256=meta["sha256"],
                              actual_sha256=actual, sha256_ok=actual == meta["sha256"],
                              age_days=age, max_age_days=max_age_days, stale=age > max_age_days),
                snapshots=[dict(source_type="BASIC_REF_DB", as_of=modified.isoformat()), *extra_snapshots])


def sync(url=META["source_url"], out=CACHE, sha256=None):
    link = urlsplit(url)
    if (link.scheme != "https" or link.username is not None or link.password is not None
            or not (link.hostname or "").endswith(".github.io") or link.port not in (None, 443) or
            not link.path.endswith(".csv") or link.query or link.fragment):
        raise ValueError("仅支持 GitHub Pages 静态 HTTPS CSV")
    with build_opener(StaticOnly).open(url, timeout=30) as response:
        modified = getattr(response, "headers", {}).get("Last-Modified")
        raw = response.read(16 * 1024 * 1024 + 1)
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > 16 * 1024 * 1024 or (sha256 and digest != sha256.lower()):
        raise ValueError("镜像过大或 SHA-256 不符")
    db = Index(raw)
    if not db.passives:
        raise ValueError("镜像无可用阻容记录")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    meta = out.with_suffix(".meta.json")
    with TemporaryDirectory(dir=out.parent, ignore_cleanup_errors=True) as folder:
        staged = Path(folder) / "new.csv"
        staged.write_bytes(raw)
        if hashlib.sha256(staged.read_bytes()).hexdigest() != digest:
            raise ValueError("缓存 SHA-256 校验失败")
        new_meta = Path(folder) / "new.meta.json"
        new_meta.write_text(json.dumps(dict(sha256=digest, last_modified=modified, source_url=url)), "utf8")
        previous = Path(folder) / "old.csv"
        if out.exists():
            copyfile(out, previous)
        staged.replace(out)
        try:
            new_meta.replace(meta)
        except OSError:
            if previous.exists():
                previous.replace(out)
            else:
                out.unlink()
            raise
        _load.cache_clear()
    return dict(path=str(out), count=len(db.codes), sha256=digest)


def merge_quote(db, quote_snapshot, *, allow_unpriced=()):
    """按本次报价建立独立视图。只有镜像已解析的规格可参与自动发现。"""
    from copy import copy
    from .price_provider import overlay_prices

    codes = {part.lcsc for part in quote_snapshot.parts}
    validated = overlay_prices(mirror_catalog(db, codes, typed=True), quote_snapshot, allow_unpriced=allow_unpriced)
    evidence = {part.lcsc: part for part in validated.parts}
    view = copy(db)
    view.quote_source = quote_snapshot.source_type
    view.quote_time = quote_snapshot.captured_at.isoformat()
    view.codes = db.codes.copy()
    for part in quote_snapshot.parts:
        original = db.codes.get(part.lcsc, {})
        view.codes[part.lcsc] = original | dict(
            lcsc=part.lcsc, mfr=part.mpn, manufacturer=part.manufacturer,
            tier=part.library_tier or original.get("tier"), stock=part.stock,
            stock_known=part.stock is not None, lifecycle=part.eol_status,
            datasheet_url=part.datasheet_ref or original.get("datasheet_url", ""),
            attrs_summary=original.get("attrs_summary", part.footprint or ""),
            category=evidence[part.lcsc].category, evidence=evidence[part.lcsc],
            data_source=view.quote_source, price_tiers=part.price_tiers)
    view.models = defaultdict(list)
    for item in view.codes.values():
        if item["mfr"]:
            view.models[item["mfr"].casefold()].append(item)

    def refresh(buckets):
        result = {}
        for key, entries in buckets.items():
            available = [(view.codes[item["lcsc"]], limits) for item, limits in entries]
            result[key] = sorted(
                ((item, limits) for item, limits in available
                 if item["tier"] in ("basic", "preferred") and item["stock_known"]),
                key=lambda pair: (pair[0]["tier"], -pair[0]["stock"]))
        return result

    view.passives = refresh(db.passives)
    view.components = refresh(db.components)
    return view


def candidates(db, row, ref, original=None):
    category = classify_scan_category(row["category"], ref, row["value"])
    if category not in ("resistor", "mlcc_cap", "capacitor"):
        limits = requirements(category, row)
        pkg = footprint(row["package"])
        if original:
            if original.footprint and footprint(original.footprint) != pkg:
                return
            for key, rating in (("A", original.specs.current_rating_a), ("V", original.specs.voltage_rating_v),
                                ("W", original.specs.power_rating_w)):
                if rating is not None:
                    limits[key] = max(limits.get(key, rating), rating)
        for item, attrs in db.components.get((category, pkg), []):
            if item["stock"] > 0 and matches(attrs, limits):
                yield item
        return
    kind = "R" if category == "resistor" else "C"
    if (not re.fullmatch(kind + "[0-9]+", ref) or
            re.search("4D03|阵列|排阻|array|network", row["mpn"] + row["package"], re.I)):
        return
    pkg = package(row["package"])
    if not pkg or row["package"].upper().startswith("C" if kind == "R" else "R"):
        raise ValueError(f"封装不明确或不兼容：{row['package']}")
    # 自动建议必须先通过分析端的完整规格解析，包括重复参数与精确功率检查。
    parse_specs(row["value"], "resistor" if kind == "R" else "mlcc_cap")
    value, *options = spec_tokens(row["value"])
    for key, suffix in (("volts", "V"), ("watts", "W"), ("tol", "%"), ("dielectric", "")):
        field = row[key]
        if field:
            options.append(field + suffix if re.fullmatch(r"\d*\.?\d+", field) else field)
    number, limits = specs(kind, value, options)
    if original:
        spec = original.specs
        if original.footprint and package(original.footprint) != pkg:
            return
        if spec.value_base is not None and spec.value_base != number:
            return
        if spec.dielectric:
            medium = dielectric(spec.dielectric)
            if limits.setdefault("dielectric", medium) != medium:
                return
        for key, rating in (("volts", spec.voltage_rating_v), ("watts", spec.power_rating_w),
                            ("tol", spec.tolerance_pct)):
            if rating is not None:
                stricter = min if key == "tol" else max
                limits[key] = stricter(limits.get(key, rating), rating)
    for item, attrs in db.passives.get((kind, pkg, number), []):
        if item["stock"] <= 0:
            continue
        if all(k in attrs and (attrs[k] == v if k == "dielectric" else
                              attrs[k] <= v if k == "tol" else attrs[k] >= v)
               for k, v in limits.items()):
            yield item


def match(db, row, ref, locked, dnp, duplicate=False):
    category = classify_scan_category(row["category"], ref, row["value"])
    scope = "auto" if category in TIER1_AUTO else "manual" if category in TIER2_MANUAL else "unsupported"
    result = dict(category=category, match_scope=scope, designator=ref, value=row["value"], footprint=row["package"], lcsc=row["lcsc"],
                  locked=locked, reason_code="OK", status="MANUAL_REVIEW", warnings=[], suggested_lcsc="",
                  suggested_mfr="", suggested_tier="", stock=None, datasheet_url="", attrs_summary="")
    warnings = result["warnings"]
    if dnp:
        result.update(status="DNP", reason_code="DNP")
        warnings.append("不贴装")
        return result
    if duplicate:
        result["reason_code"] = "AMBIGUOUS"
        warnings.append("重复位号，需人工核对")
        return result
    if scope == "unsupported":
        result["reason_code"] = "UNSUPPORTED_CATEGORY"
        warnings.append("未识别类别，不提供自动候选")
        if not hasattr(db, "quote_source"):
            return result
    if scope == "manual":
        result["reason_code"] = "MANUAL_REVIEW"
        warnings.append("仅查库别与手册，请人工核对")
    if category == "tvs":
        warnings.append("TVS 属 G18 安全保护类别，门禁分析将保持锁定，仅供人工参考")
    if locked:
        warnings.append("锁定位号，不替换")
    model = row["mpn"] or row["value"]
    models = db.models.get(model.casefold(), [])
    item = db.codes.get(row["lcsc"].upper()) if row["lcsc"] else models[0] if len(models) == 1 else None
    quoted = item if item and "data_source" in item else None
    if scope == "unsupported" and not quoted:
        return result
    if item and row["mpn"] and item["mfr"].casefold() != row["mpn"].casefold():
        result["reason_code"] = "AMBIGUOUS"
        warnings.append("型号与料号不一致")
        return result
    if quoted:
        result.update(library_tier=item["tier"], data_source=item["data_source"],
                      lifecycle=item["lifecycle"], stock=item["stock"], datasheet_url=item["datasheet_url"],
                      manufacturer=item["manufacturer"], matched_lcsc=item["lcsc"], matched_mfr=item["mfr"])
        warnings.append("原料信息来自用户报价")
        if scope == "unsupported" or (scope == "manual" and item["lcsc"] not in db.records):
            return result
        if item["tier"] not in ("basic", "preferred"):
            if scope != "auto":
                return result
            if item["category"] not in ("unknown", category):
                result["reason_code"] = "AMBIGUOUS"
                warnings.append("报价与 BOM 类别不一致，请人工核对")
                return result
            item, models = None, []
    if item:
        result.update(status="ALREADY_" + item["tier"].upper(), matched_lcsc=item["lcsc"],
                      matched_mfr=item["mfr"])
        warnings.append("仅确认库别，核对封装与引脚")
    elif models:
        result["reason_code"] = "AMBIGUOUS"
        warnings.append("型号对应多个料号或与原编号冲突")
    elif result["reason_code"] == "OK" and not locked:
        try:
            item = next(candidates(db, row, ref, quoted["evidence"] if quoted else None), None)
        except (ValueError, ZeroDivisionError) as exc:
            result["reason_code"] = ("UNPARSED_VALUE" if category in ("resistor", "capacitor", "mlcc_cap")
                                     else "NO_BASIC_MATCH")
            warnings.append(str(exc))
            return result
        if item:
            result.update(status="CANDIDATE_FOUND", suggested_lcsc=item["lcsc"],
                          suggested_mfr=item["mfr"], suggested_tier=item["tier"])
            warnings.extend(item.get("parse_notes", []))
            warnings.append("仅供参考，核对规格、封装和国内报价")
    if item:
        if quoted and item is not quoted:
            result.update(suggested_stock=item["stock"], suggested_datasheet_url=item["datasheet_url"])
            return result
        if "data_source" in item:
            result.update(data_source=item["data_source"], lifecycle=item["lifecycle"], library_tier=item["tier"])
        result["manufacturer"] = item["manufacturer"]
        for key in ("stock", "datasheet_url", "attrs_summary"):
            result[key] = item[key]
        if not item["stock_known"]:
            result["stock"] = None
        if item["tier"] == "preferred":
            warnings.append("国内 SMT 请核实是否免换料费")
    elif result["reason_code"] == "OK":
        result["reason_code"] = "NO_BASIC_MATCH"
        if not locked:
            warnings.append("镜像无满足封装、规格及库存要求的候选")
    return result


def scan_basic(raw, *, xlsx=False, apply_suggested=False, db=None,
               boards=5, market="normal", notices=None, meta=None, eval_date=None):
    if xlsx:
        stream = read_sheet(BytesIO(raw))
    else:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("gb18030")
        stream = StringIO(text, newline="")
    reader = csv.reader(stream, strict=True)
    header = next(reader, [])
    aliases = {**_ALIASES, **EXTRA}
    keys = [aliases.get(re.sub(r"[\s_]+", "", name.casefold())) for name in header]
    if keys.count("ref") != 1:
        raise ValueError("第 1 行 Designator：需要唯一位号列")
    db = db or index()
    if meta is None:
        meta = {"last_modified": getattr(db, "last_modified", None)}
    output = StringIO(newline="")
    writer = csv.writer(output)

    def emit(cells):
        writer.writerow("'" + x if x.lstrip().startswith(("=", "+", "-", "@")) else x for x in cells)

    if keys.count("applied") > 1:
        raise ValueError("第 1 行：需要唯一 Applied_LCSC 列")
    applied = apply_suggested or "applied" in keys
    extra = ["Suggested_LCSC", "Suggested_MPN", "Suggested_Tier", "Match_Status", "Verify_Note",
             "Reason_Code", "Category", "Match_Scope"] + (["Applied_LCSC"] if applied else [])
    extra += ["Supply_Risk", "Stock_Coverage", "Market_Notice", "Stock_Source", "As_Of"]
    keep = [i for i, name in enumerate(header) if name not in extra and keys[i] not in ("applied", "suggested", "category")]
    emit([header[i] for i in keep] + extra)
    exports, pending, seen = [], [], Counter()
    rows, unique, retained = [], set(), set()
    count = 0
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue
        if len(cells) != len(keys):
            raise ValueError(f"第 {reader.line_num} 行：BOM 列数不符，应为 {len(keys)} 列")
        row = defaultdict(str)
        for k, v in zip(keys, cells):
            if k and v.strip() and row.setdefault(k, v.strip()) != v.strip():
                raise ValueError(f"第 {reader.line_num} 行 {k}：同义列冲突")
        if row["applied"]:
            if row["applied"].upper() != row["lcsc"].upper():
                row["mpn"] = row["manufacturer"] = ""
            row["lcsc"] = row["applied"]
        column = "DNP"
        try:
            dnp = row["dnp"].upper() in {"DNP", "不贴装"} or _flag(row["dnp"] or "0")
            if row["populate"]:
                column = "Populate"
                skip = row["populate"].upper() not in {"POPULATE", "贴装"} and not _flag(row["populate"])
                if row["dnp"] and skip != dnp:
                    raise ValueError("装配标记冲突")
                dnp = skip
            if row["value"].upper() in {"DNP", "DNI", "不贴装", "不焊接"}:
                dnp = True
            column = "Protected_Lock"
            locked = bool(row["reason"] or row["group"]) or _flag(row["lock"] or "0")
            column = "Quantity"
            qty = int(row["qty"] or 1)
            if qty < 1 and not dnp:
                raise ValueError("装配数量应为正整数")
            refs = re.split(r"[,;，、；\s]+", row["ref"].upper())
            if len(refs) > 1 and row["qty"] and qty != len(refs):
                raise ValueError("数量与位号数不符")
        except ValueError as exc:
            raise ValueError(f"第 {reader.line_num} 行 {column}：{exc}") from exc
        if not all(refs):
            raise ValueError(f"第 {reader.line_num} 行 Designator：位号不能为空")
        seen.update(refs)
        pending.append((cells, row, refs, locked, dnp, qty))
        count += len(refs)
        if count > 20000:
            raise ValueError("请分批扫描，每次最多 20000 个位号")
    for cells, row, refs, locked, dnp, qty in pending:
        for ref in refs:
            r = match(db, row, ref, locked, dnp, seen[ref] > 1)
            if not dnp and not (row["dnp"] or row["populate"]):
                r["warnings"].append("缺少 DNP/Populate，需确认是否装配")
                if r["reason_code"] == "OK":
                    r["reason_code"] = "MISSING_DNP"
            r["verify_note"] = "原值 " + row["value"] + "；" + "；".join(r["warnings"])
            r.update(qty_per_board=1 if len(refs) > 1 or dnp else qty,
                     mpn=row["mpn"], lifecycle=r.get("lifecycle") or row["lifecycle"],
                     eol=row["eol"], nrnd=row["nrnd"],
                     second_source=row["second_source"].casefold() not in ("", "0", "no", "false", "否"),
                     manufacturer=row["manufacturer"] or r.get("manufacturer", ""))
            rows.append(r)
            identity = row["lcsc"].upper() or row["mpn"].upper()
            if r["suggested_tier"] == "basic" and r["category"] != "tvs":
                unique.add(identity or ("candidate", r["suggested_lcsc"]))
            elif not dnp and identity:
                # A locked or unmatched placement keeps the original feeder in use.
                retained.add(identity)
            original = cells.copy()
            original[keys.index("ref")] = ref
            if len(refs) > 1 and row["qty"]:
                original[keys.index("qty")] = "1"
            current = row["applied"]
            if apply_suggested and r["category"] != "tvs":
                current = r["suggested_lcsc"] or row["lcsc"]
            exports.append([original[i] for i in keep] + [r["suggested_lcsc"], r["suggested_mfr"],
                           r["suggested_tier"], r["status"], r["verify_note"], r["reason_code"],
                           r["category"], r["match_scope"]]
                           + ([current] if applied else []))
    if not rows:
        raise ValueError("空 BOM")
    health = supply_health(rows, boards, market, notices, meta, eval_date)
    source = "BASIC_REF_DB"
    if hasattr(db, "quote_source"):
        source += "+" + db.quote_source
        health.update(stock_source=source, quote_captured_at=db.quote_time,
                      stock_note="报价命中项使用报价库存，缺失留空；其余为镜像参考库存，仅供情景推演。")
    risks = iter(health["row_risks"])
    provenance = [health["stock_source"], health["as_of"] or ""]
    for r, fields in zip(rows, exports):
        risk = None if r["status"] == "DNP" else next(risks)
        if not risk:
            emit(fields + ["DNP", "", ""] + provenance)
        else:
            coverage = risk["coverage"]
            emit(fields + [risk["level"], "" if coverage is None else str(coverage),
                           "；".join(risk["notices"])] + provenance)
    unique -= retained
    counts = [r["status"] for r in rows]
    summary = dict(populated_lines=len(rows)-counts.count("DNP"),
                   already_basic_lines=counts.count("ALREADY_BASIC"),
                   already_preferred_lines=counts.count("ALREADY_PREFERRED"),
                   replaceable_unique_parts=len(unique), est_feeder_saving_cny=20*len(unique),
                   manual_review_lines=counts.count("MANUAL_REVIEW"))
    return dict(source=source, supply_health=health, rows=rows, summary=summary, csv=output.getvalue(),
                note="自动匹配覆盖单颗电阻/MLCC 及有明确规格的常用器件，人工核对和未覆盖项不自动替换。"
                     "若原件均为扩展料时的换料费上限（未含实时单价差）；优先对齐嘉立创基础库，优选库不计节省。")


def mirror_part(code, row, *, typed=False):
    """只读取镜像身份与可解析的结构属性。库存仍仅在 scan.json 展示。"""
    from .catalog_importer import catalog_specs

    attrs = json.loads(row["attributes"])
    passive = attributes(row)
    category = "unknown"
    if passive and passive[0] == "R" and row.get("subcategory") == "Chip Resistor - Surface Mount":
        category = "resistor"
    elif passive and passive[0] == "C" and row.get("subcategory") == "Multilayer Ceramic Capacitors MLCC - SMD/SMT":
        category = "mlcc_cap"
    specs, pins = {}, {}
    if category != "unknown":
        fields = {"tolerance": "Tolerance"}
        voltages = ("Voltage Rating", "Voltage", "Voltage-Supply(Max)")
        fields["voltage"] = next((k for k in voltages if attrs.get(k)), "Voltage Rating")
        if category == "resistor":
            fields.update(value="Resistance", power="Power(Watts)", tempco="Temperature Coefficient")
        else:
            fields.update(value="Capacitance", tempco="Temperature Coefficient")
        for key, name in fields.items():
            if isinstance(attrs.get(name), str):
                try:
                    parsed = catalog_specs({key: attrs[name]}, category)
                except ValueError:
                    continue  # 不支持的范围或单位留空，其余独立字段仍可使用。
                specs.update(parsed.model_dump(exclude_none=True))
    elif typed and row.get("subcategory") == "Inductors (SMD)" and row.get("joints") == "2":
        component = parse_component(row["subcategory"], attrs, {})
        if component and passive_package(row["package"]):
            category = "inductor"
            specs.update(value_base=component[1]["H"], unit="H")
    if category != "unknown":
        temp = re.fullmatch(r"([+-]?\d+)(?:℃|°C)\s*~\s*([+-]?\d+)(?:℃|°C)",
                            attrs.get("Operating Temperature") or "")
        if temp and int(temp[1]) < int(temp[2]):
            specs.update(temp_min_c=int(temp[1]), temp_max_c=int(temp[2]))
        if typed and (joints := row.get("joints") or "").isdigit() and int(joints) > 0:
            pins = dict(pin_count=int(joints))
        elif row.get("joints") == "2":
            pins = dict(pin_count=2, pin_map={"1": "PASSIVE", "2": "PASSIVE"},
                        pin1_mark="NONPOLAR", exposed_pad="NONE", internal_shorts=[])
    if typed and category == "unknown":
        component = parse_component(row.get("subcategory"), attrs, {})
        category = component[0] if component else {
            "Crystals": "crystal",
            "Voltage Regulators - Linear, Low Drop Out (LDO) Regulators": "ldo",
        }.get(row.get("subcategory"), normalize_category(row.get("subcategory")))
    part = CatalogPart(lcsc=code, mpn=row["mfr"], manufacturer=row["manufacturer"],
                       footprint=row["package"] or None, category=category, specs=Specs(**specs),
                       datasheet_ref=row["datasheet"] or None, param_confidence="BASIC_REF_DB_PENDING_VERIFY", **pins)
    return apply_defaults(part) if typed else part


def scan_catalog(result):
    db = index()
    codes = {row[key].upper() for row in result["rows"]
             for key in ("lcsc", "matched_lcsc", "suggested_lcsc") if row.get(key)}
    # 用户指定的候选与 Applied 覆盖前的原料号也应可追溯。
    for row in csv.DictReader(StringIO(result["csv"])):
        for name, value in row.items():
            if _ALIASES.get(re.sub(r"[\s_]+", "", name.casefold())) in ("lcsc", "candidate"):
                codes.add(value.strip().upper())
    return mirror_catalog(db, codes, typed="+" in result["source"])


def mirror_catalog(db, codes, *, typed):
    if not db.last_modified:
        raise ValueError("缓存缺少可信 Last-Modified，请重新同步镜像")
    parts = [mirror_part(code, db.records[code], typed=typed) for code in sorted(codes & db.records.keys())
             if db.records[code]["mfr"] and db.records[code].get("manufacturer")]
    # 清单展示快照标识，区分原始镜像和带同封装参考值的版本。
    snapshot_id = "BASIC_REF_DB"
    if any(default_fields(part) for part in parts):
        snapshot_id += "+STD_DEFAULT（默认值仅供同封装参考，核对数据手册前勿用于跨封装判定）"
    return CatalogSnapshot(snapshot_id=snapshot_id, source_type="BASIC_REF_DB", currency="CNY",
                           captured_at=parsedate_to_datetime(db.last_modified), parts=parts)
