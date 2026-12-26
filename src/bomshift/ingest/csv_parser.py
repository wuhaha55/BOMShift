"""模式 B CSV / XLSX。两种输入共用表头、位号、单位和冲突检查。"""

import csv
import re
from collections import defaultdict
from pathlib import Path

from pydantic import Field

from bomshift.normalize.categories import normalize_category
from bomshift.normalize.units import UnitParseError, normalize_footprint, parse_specs
from bomshift.schemas import Contract, DecisionEnvelope, NormalizedPart, ParsedSpecs, Verdict


class ParsedBom(Contract):
    parts: tuple[NormalizedPart, ...]
    issues: tuple[DecisionEnvelope, ...]
    site_flags: dict[int, dict[str, bool]] = Field(default_factory=dict, exclude=True)
    candidates: dict[int, str] = Field(default_factory=dict)
    mpns: dict[int, str] = Field(default_factory=dict)
    # 坏行仍是配对组的成员，避免另一半被误放行。
    group_members: tuple[tuple[str | None, str, str], ...] = Field(default_factory=tuple)


_COLUMNS = {
    "ref": ("designator", "reference", "refdes", "位号", "元件位号"),
    "value": ("value", "comment", "值", "参数", "规格", "元件值", "注释"),
    "package": ("footprint", "package", "封装", "封装名称"),
    "lcsc": ("lcscpart#", "lcscpartnumber", "lcsc", "立创编号", "立创料号", "嘉立创料号", "立创商城编号", "商品编号"),
    "qty": ("quantity", "qty", "数量", "用量"),
    "applied": ("appliedlcsc",),
    "suggested": ("suggestedlcsc",),
    "candidate": ("candidatelcsc", "候选料号", "替代料号"),
    "mpn": ("mpn", "manufacturerpartnumber", "厂家型号", "制造商型号"),
    "dnp": ("dnp", "不贴装", "不装", "不焊接"),
    "populate": ("populate", "贴装", "是否贴装", "装配"),
    "category": ("category", "类别", "分类"),
    "lock": ("protectedlock", "锁定", "保护锁"),
    "reason": ("lockreason", "锁定原因"),
    "group": ("refgroup", "配对组", "分组"),
    "variant": ("variantid", "变体", "装配变体"),
}
_SITE_FLAGS = ("orientation_verified", "bottom_copper_verified", "high_capacitance")
for flag in _SITE_FLAGS:
    _COLUMNS[flag] = (flag.replace("_", ""),)
_ALIASES = {alias: key for key, names in _COLUMNS.items() for alias in names}
_PREFIX = {"R": "resistor", "C": "capacitor", "L": "inductor", "F": "fuse",
           "U": "ic", "D": "diode", "TVS": "tvs"}
_PASSIVES = {"resistor", "capacitor", "mlcc_cap", "inductor"}
_AMBIGUOUS = re.compile(r"(?<!\w)(?:TBD|0R\s*/\s*NC|(?:\d+(?:\.\d+)?|\.\d+)\s*M)(?=$|[\s,，;；/])", re.I)


def _flag(text: str) -> bool:
    if text.casefold() in {"1", "yes", "true", "y", "是"}:
        return True
    if text.casefold() in {"0", "no", "false", "n", "否"}:
        return False
    raise ValueError(f"无效布尔字段 {text!r}")


def _issue(line, ref, gate, reason, field, variant=None):
    return DecisionEnvelope(
        designator=ref or None, variant_id=variant, source_line=line,
        verdict=Verdict.INSUFFICIENT_EVIDENCE, insufficient_gates=(gate,),
        reasons=(f"{gate} CSV 第 {line} 行 {reason}",), missing_fields=(field,),
        next_action="请核对 CSV 原行与位号，补齐字段并消除冲突后重新导入。",
    )


def _part(row, ref, count, line, variant):
    if not re.fullmatch(r"[A-Z]+[A-Z0-9_.-]*", ref):
        raise ValueError("位号格式无效")
    qty = row.get("qty", "")
    if qty and not re.fullmatch(r"[1-9][0-9]*", qty):
        raise ValueError("数量须为正整数")
    if count > 1 and qty and int(qty) != count:
        raise ValueError("合并行数量与位号数不符")
    states = []
    if row.get("dnp"):
        states.append(True if row["dnp"].upper() in {"DNP", "不贴装"} else _flag(row["dnp"]))
    if row.get("populate"):
        states.append(False if row["populate"].upper() in {"POPULATE", "贴装"} else not _flag(row["populate"]))
    if not states:
        return _issue(line, ref, "G21", "未说明是否装配", "dnp", variant)
    if len(set(states)) > 1:
        raise ValueError("DNP 和 Populate 相互矛盾")
    raw = row.get("value")
    if not raw:
        return _issue(line, ref, "G21", "缺少 Value/Comment", "raw_value", variant)
    prefix = re.match(r"[A-Z]+", ref)[0]
    category = normalize_category(row.get("category") or _PREFIX.get(prefix))
    if _AMBIGUOUS.search(raw):
        raise UnitParseError(raw, "raw_value", line)
    specs = parse_specs(raw, category, line=line) if category in _PASSIVES else ParsedSpecs(category=category)
    package = normalize_footprint(row["package"], line=line) if row.get("package") else None
    origins = {k: "SOURCE_FILE" if v is not None else "UNKNOWN" for k, v in specs.model_dump().items()}
    if row.get("applied"):
        origins["source_lcsc:Applied_LCSC"] = "SOURCE_FILE"
        if row.get("lcsc") and row["lcsc"].upper() != row["applied"].upper():
            origins["original_lcsc:" + row["lcsc"]] = "SOURCE_FILE"
    lock = _flag(row["lock"]) if row.get("lock") else False
    if row.get("reason") and not lock:
        raise ValueError("有锁定原因但未声明锁定")
    return NormalizedPart(
        designator=ref, source_line=line, variant_id=variant, ref_group=row.get("group"),
        quantity=int(qty) if qty and count == 1 else 1, raw_value=raw,
        source_lcsc=(row.get("applied") or row.get("lcsc", "")).upper() or None, source_footprint=package,
        dnp=states[0], protected_lock=lock, lock_reason=row.get("reason"),
        parsed_specs=specs, field_provenance=origins,
    )


def parse_csv(path: str | Path, *, encoding: str = "utf-8-sig") -> ParsedBom:
    """缺省 UTF-8/BOM。旧版导出可显式传入 encoding='gb18030'。"""
    source = Path(path)
    if source.suffix.lower() == ".xlsx":
        from bomshift.ingest.xlsx import read_sheet
        stream = read_sheet(source)
    else:
        stream = source.open(encoding=encoding, newline="")
    return parse_stream(stream)


def parse_stream(stream) -> ParsedBom:
    parts, issues, groups = [], [], []
    candidates, mpns, site_flags = {}, {}, {}
    seen = defaultdict(list)
    with stream:
        reader = csv.reader(stream, strict=True)
        try:
            header = next(reader, [])
            keys = [_ALIASES.get(re.sub(r"[\s_]+", "", name.casefold())) for name in header]
            if "ref" not in keys:
                return ParsedBom(parts=(), issues=(_issue(1, None, "G21", "缺位号列", "designator"),))
            if keys.count("ref") != 1:
                return ParsedBom(parts=(), issues=(_issue(1, None, "G22", "重复位号列", "designator"),))
            while True:
                line = reader.line_num + 1
                cells = next(reader, None)
                if cells is None:
                    break
                if not any(cell.strip() for cell in cells):
                    continue
                values = defaultdict(set)
                for key, cell in zip(keys, cells):
                    if key and cell.strip():
                        values[key].add(cell.strip())
                row = {key: next(iter(items)) for key, items in values.items() if len(items) == 1}
                variant = row.get("variant")
                if any(key in row for key in _SITE_FLAGS):
                    site_flags[line] = {key: _flag(row[key]) for key in _SITE_FLAGS if key in row}
                source = (row.get("applied") or row.get("lcsc", "")).upper()
                candidate = row.get("candidate") or row.get("suggested")
                if candidate and candidate.upper() != source:
                    candidates[line] = candidate.upper()
                if row.get("mpn") and source == row.get("lcsc", "").upper():
                    mpns[line] = row["mpn"]
                refs = re.split(r"[,;，、；\s]+", row.get("ref", "").upper())
                for ref in refs:
                    if ref:
                        seen[variant, ref].append(line)
                        for group in sorted(values["group"]):
                            groups.append((variant, group, ref))
                    if len(cells) != len(keys) or any(len(items) > 1 for items in values.values()):
                        issues.append(_issue(line, ref, "G22", "列数或同义列值冲突", "row", variant))
                    elif not ref:
                        issues.append(_issue(line, None, "G21", "位号为空", "designator", variant))
                    else:
                        try:
                            item = _part(row, ref, len(refs), line, variant)
                        except UnitParseError as exc:
                            item = _issue(line, ref, "G22", str(exc), exc.decision.missing_fields[0], variant)
                        except ValueError as exc:
                            item = _issue(line, ref, "G22", str(exc), "row", variant)
                        (parts if isinstance(item, NormalizedPart) else issues).append(item)
        except csv.Error as exc:
            # CSV 结构破损，无法确认后续是否存在重复位号。整份文件停止放行。
            return ParsedBom(parts=(), issues=(_issue(reader.line_num or 1, None, "G22", str(exc), "csv"),))
    for (variant, ref), lines in seen.items():
        if len(lines) > 1:
            for line in lines:
                issues.append(_issue(line, ref, "G22", f"{ref} 位号重复，涉及行 {lines}", "designator", variant))
    valid = [p for p in parts if len(seen[p.variant_id, p.designator]) == 1]
    if not valid and not issues:
        issues.append(_issue(1, None, "G21", "无 BOM 记录", "row"))
    return ParsedBom(site_flags=site_flags, parts=valid, issues=issues, group_members=groups, candidates=candidates, mpns=mpns)
