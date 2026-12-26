"""Offline candidate search only. Never authorizes writeback or reads mirror prices."""
import csv
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from .csv_parser import _ALIASES, _flag
from .xlsx import read_sheet
from .supply_health import supply_health
from bomshift.normalize.units import parse_capacitance, parse_resistance, parse_voltage

DATA = Path(__file__).parents[1] / "data"
META = json.loads((DATA / "basic_ref_meta.json").read_text("utf8"))
CACHE = Path.home() / ".bomshift/basic_ref_parts.csv"
FIELDS = {"lcsc", "mfr", "package", "attributes", "stock", "datasheet", "basic", "preferred"}
EXTRA = {"manufacturer": "manufacturer", "brand": "manufacturer", "品牌": "manufacturer",
         "制造商": "manufacturer", "secondsource": "second_source", "第二来源": "second_source",
         "eol": "eol", "nrnd": "nrnd", "eolstatus": "lifecycle", "lifecycle": "lifecycle", "生命周期": "lifecycle",
         "mfr": "mpn", "locked": "lock", "lock": "lock", "ref": "ref",
         "voltage(v)": "volts", "voltagerating(v)": "volts", "voltage": "volts", "voltagerating": "volts", "耐压": "volts", "额定电压": "volts",
         "power(w)": "watts", "power": "watts", "功率": "watts", "power(watts)": "watts", "额定功率": "watts",
         "tolerance": "tol", "精度": "tol", "dielectric": "dielectric", "介质": "dielectric"}


def package(text):
    match = re.fullmatch(r"[RC]?-?(\d{4}|01005)(?:_(\d{4})Metric)?", text.strip(), re.I)
    if not match:
        return None
    metric = {"0201": "0603", "0402": "1005", "0603": "1608", "0805": "2012",
              "1206": "3216", "1210": "3225", "2010": "5025", "2512": "6332"}
    if match[2] and metric.get(match[1]) != match[2]:
        return None
    return match[1]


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
        elif kind == "C" and dielectric(token) in {"X5R", "X7R", "C0G", "Y5V"}:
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
        if dielectric(material) in {"X7R", "X5R", "C0G", "Y5V"}:
            return "C", a["Capacitance"], [a.get("Voltage Rating"), material, a.get("Tolerance")]
    return None


class Index:
    def __init__(self, raw):
        reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if not FIELDS.issubset(reader.fieldnames or []):
            raise ValueError("基础库表头不完整")
        self.codes = {}
        self.models = defaultdict(list)
        self.passives = defaultdict(list)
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
            self.codes[code] = item
            if row["mfr"]:
                self.models[row["mfr"].casefold()].append(item)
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
        for entries in self.passives.values():
            entries.sort(key=lambda pair: (pair[0]["tier"], -pair[0]["stock"]))


@lru_cache(maxsize=1)
def _load(path, mtime):
    return Index(path.read_bytes())


def index():
    path = CACHE if CACHE.exists() else DATA / "basic_ref_parts.csv"
    return _load(path, path.stat().st_mtime_ns)


class StaticOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def sync(url=META["source_url"], out=CACHE, sha256=None):
    link = urlsplit(url)
    if (link.scheme != "https" or not link.netloc.endswith(".github.io") or
            not link.path.endswith(".csv") or link.query or link.fragment):
        raise ValueError("仅支持 GitHub Pages 静态 HTTPS CSV")
    with build_opener(StaticOnly).open(url, timeout=30) as response:
        raw = response.read(16 * 1024 * 1024 + 1)
    digest = hashlib.sha256(raw).hexdigest()
    if len(raw) > 16 * 1024 * 1024 or (sha256 and digest != sha256.lower()):
        raise ValueError("镜像过大或 SHA-256 不符")
    db = Index(raw)
    if not db.passives:
        raise ValueError("镜像无可用阻容记录")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=out.parent, delete=False) as tmp:
        path = Path(tmp.name)
        tmp.write(raw)
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("缓存 SHA-256 校验失败")
        path.replace(out)
    finally:
        path.unlink(missing_ok=True)
    return dict(path=str(out), count=len(db.codes), sha256=digest)


def candidates(db, row, ref):
    kind = ref[:1]
    pkg = package(row["package"])
    allowed = {"R": ("resistor", "电阻"), "C": ("mlcc_cap", "capacitor", "电容", "mlcc")}
    if (not pkg or not re.fullmatch("[RC][0-9]+", ref) or
            re.search("4D03|阵列|排阻", row["mpn"], re.I) or
            row["category"] and row["category"].lower() not in allowed[kind] or
            row["package"].upper().startswith("C" if kind == "R" else "R")):
        return
    text = re.sub(r"(?<=\d)\s+(?=(?:m?W|V|[pnuµμ]?F|[kK]?Ω|%)(?:\s|$))", "", row["value"])
    value, *options = re.split(r"[\s,，;]+", text)
    for key, suffix in (("volts", "V"), ("watts", "W"), ("tol", "%"), ("dielectric", "")):
        field = row[key]
        if field:
            options.append(field + suffix if re.fullmatch(r"\d*\.?\d+", field) else field)
    number, limits = specs(kind, value, options)
    for item, attrs in db.passives.get((kind, pkg, number), []):
        if item["stock"] <= 0:
            continue
        if all(k in attrs and (attrs[k] == v if k == "dielectric" else
                              attrs[k] <= v if k == "tol" else attrs[k] >= v)
               for k, v in limits.items()):
            yield item


def match(db, row, ref, locked, dnp):
    result = dict(designator=ref, value=row["value"], footprint=row["package"], lcsc=row["lcsc"],
                  locked=locked, status="MANUAL_REVIEW", warnings=[], suggested_lcsc="",
                  suggested_mfr="", suggested_tier="", stock=None, datasheet_url="", attrs_summary="")
    warnings = result["warnings"]
    if dnp:
        result["status"] = "DNP"
        return result
    if locked:
        warnings.append("锁定位号，不替换")
    model = row["mpn"] or row["value"]
    models = db.models.get(model.casefold(), [])
    item = db.codes.get(row["lcsc"].upper()) if row["lcsc"] else models[0] if len(models) == 1 else None
    if item and row["mpn"] and item["mfr"].casefold() != row["mpn"].casefold():
        warnings.append("型号与料号不一致")
        return result
    if item:
        result.update(status="ALREADY_" + item["tier"].upper(), matched_lcsc=item["lcsc"],
                      matched_mfr=item["mfr"])
        warnings.append("仅确认库别，核对封装与引脚")
    elif not locked and not models:
        try:
            item = next(candidates(db, row, ref), None)
        except (ValueError, ZeroDivisionError):
            item = None
        if item:
            result.update(status="CANDIDATE_FOUND", suggested_lcsc=item["lcsc"],
                          suggested_mfr=item["mfr"], suggested_tier=item["tier"])
            warnings.append("仅供参考，核对规格、封装和国内报价")
    if item:
        result["manufacturer"] = item["manufacturer"]
        for key in ("stock", "datasheet_url", "attrs_summary"):
            result[key] = item[key]
        if not item["stock_known"]:
            result["stock"] = None
        if item["tier"] == "preferred":
            warnings.append("国内 SMT 请核实是否免换料费")
    elif not locked:
        warnings.append("未确认唯一匹配，请人工核对")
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
        raise ValueError("需要唯一位号列")
    if meta is None:
        meta = META if db is None and not CACHE.exists() else {}
    db = db or index()
    output = StringIO(newline="")
    writer = csv.writer(output)

    def emit(cells):
        writer.writerow("'" + x if x.lstrip().startswith(("=", "+", "-", "@")) else x for x in cells)

    emit(header + ["Suggested_LCSC", "Suggested_MPN", "Suggested_Tier", "Match_Status", "Verify_Note"]
         + (["Applied_LCSC"] if apply_suggested else []) + ["Supply_Risk", "Stock_Coverage", "Market_Notice"])
    exports = []
    rows, unique, retained, seen = [], set(), set(), set()
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue
        if len(cells) != len(keys):
            raise ValueError("BOM 列数不符")
        row = defaultdict(str)
        for k, v in zip(keys, cells):
            if k and v.strip() and row.setdefault(k, v.strip()) != v.strip():
                raise ValueError("同义列冲突")
        dnp = row["dnp"].upper() in {"DNP", "不贴装"} or _flag(row["dnp"] or "0")
        if row["populate"]:
            skip = row["populate"].upper() not in {"POPULATE", "贴装"} and not _flag(row["populate"])
            if row["dnp"] and skip != dnp:
                raise ValueError("装配标记冲突")
            dnp = skip
        if row["value"].upper() in {"DNP", "DNI", "不贴装", "不焊接"}:
            dnp = True
        locked = bool(row["reason"] or row["group"]) or _flag(row["lock"] or "0")
        refs = re.split(r"[,;，、；\s]+", row["ref"].upper())
        if len(refs) > 1 and row["qty"] and int(row["qty"]) != len(refs):
            raise ValueError("数量与位号数不符")
        for ref in refs:
            if not ref or ref in seen:
                raise ValueError("空白或重复位号")
            seen.add(ref)
            r = match(db, row, ref, locked, dnp)
            r.update(qty_per_board=1 if len(refs) > 1 or dnp else int(row["qty"] or 1),
                     category=row["category"], mpn=row["mpn"], lifecycle=row["lifecycle"],
                     eol=row["eol"], nrnd=row["nrnd"],
                     second_source=row["second_source"].casefold() not in ("", "0", "no", "false", "否"),
                     manufacturer=row["manufacturer"] or r.get("manufacturer", ""))
            rows.append(r)
            if len(rows) > 20000:
                raise ValueError("请分批扫描，每次最多 20000 个位号")
            identity = row["lcsc"].upper() or row["mpn"].upper()
            if r["suggested_tier"] == "basic":
                unique.add(identity or ("candidate", r["suggested_lcsc"]))
            elif not dnp and identity:
                # A locked or unmatched placement keeps the original feeder in use.
                retained.add(identity)
            original = cells.copy()
            original[keys.index("ref")] = ref
            if len(refs) > 1 and row["qty"]:
                original[keys.index("qty")] = "1"
            exports.append(original + [r["suggested_lcsc"], r["suggested_mfr"], r["suggested_tier"],
                             r["status"], "；".join(r["warnings"])]
                 + ([r["suggested_lcsc"] or row["lcsc"]] if apply_suggested else []))
    if not rows:
        raise ValueError("空 BOM")
    health = supply_health(rows, boards, market, notices, meta, eval_date)
    risks = {risk["designator"]: risk for risk in health["row_risks"]}
    for r, fields in zip(rows, exports):
        risk = risks.get(r["designator"])
        if not risk:
            emit(fields + ["DNP", "", ""])
        else:
            coverage = risk["coverage"]
            emit(fields + [risk["level"], "" if coverage is None else str(coverage),
                           "；".join(risk["notices"])])
    unique -= retained
    counts = [r["status"] for r in rows]
    summary = dict(populated_lines=len(rows)-counts.count("DNP"),
                   already_basic_lines=counts.count("ALREADY_BASIC"),
                   already_preferred_lines=counts.count("ALREADY_PREFERRED"),
                   replaceable_unique_parts=len(unique), est_feeder_saving_cny=20*len(unique),
                   manual_review_lines=counts.count("MANUAL_REVIEW"))
    return dict(source="BASIC_REF_DB", supply_health=health, rows=rows, summary=summary, csv=output.getvalue(),
                note="若原件均为扩展料时的换料费上限（未含实时单价差）；优先对齐嘉立创基础库，优选库不计节省。")
