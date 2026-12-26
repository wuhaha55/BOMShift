"""本机上传只在本次请求内解析。报价不构成替代关系，候选必须来自用户。"""
from base64 import b64decode
import csv
from datetime import datetime, timezone
from io import BytesIO, StringIO
from typing import Literal

from pydantic import ValidationError

from bomshift.gates.engine import Constraints, GateEngine
from bomshift.ingest.price_provider import overlay_prices
from bomshift.ingest.catalog_importer import parse_catalog
from bomshift.ingest.csv_parser import parse_stream
from bomshift.ingest.xlsx import read_sheet
from bomshift.report.analysis import AnalysisSpec, Project, with_bom_sites
from bomshift.schemas import CatalogSnapshot, Contract, Count, PositiveCount, SourceType
from bomshift.ui.presets import insufficient, metadata, missing_fees, sample


class Upload(Contract):
    format: Literal["csv", "xlsx"]
    base64: str

    def read(self):
        raw = b64decode(self.base64, validate=True)
        if not 0 < len(raw) <= 8 * 1024 * 1024:
            raise ValueError("请选择非空且不超过 8 MiB 的文件")
        return raw


class Custom(Contract):
    bom: Upload
    quote: Upload | None = None
    captured_at: str | None = None
    boards: PositiveCount
    mode: Literal["economic", "standard"]
    scope: Literal["subset", "board"]
    joints_per_board: Count | None = None
    catalog: CatalogSnapshot | None = None
    constraints: dict | None = None
    analysis: AnalysisSpec | None = None


def _bom(upload):
    raw = upload.read()
    if upload.format == "xlsx":
        return parse_stream(read_sheet(BytesIO(raw)))
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    return parse_stream(StringIO(text, newline=""))


def export_selection(project, result):
    first = result.get("first_assignments", {})
    return optimized_csv(project, result["recommended_plan"] | first, {ref: "FIRST_ASSIGN" for ref in first})


def optimized_csv(project, changes, modes=None):
    modes = modes or {}
    out = StringIO(newline="")
    writer = csv.writer(out)
    def emit(cells):
        writer.writerow("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                        for v in cells)

    # 未能解析的行不能从清单中消失。没有可执行方案时保留原始列和行。
    source = project.paths.get("bom")
    if source and project.bom.issues and not changes:
        stream = (read_sheet(source) if source.suffix.lower() == ".xlsx"
                  else source.open(encoding="utf-8-sig", newline=""))
        with stream:
            for row in csv.reader(stream, strict=True):
                emit(row)
        return out.getvalue()
    writer.writerow(["Designator", "Value", "Footprint", "LCSC Part #", "MPN", "Quantity", "DNP",
                     "Protected_Lock", "Lock_Reason", "Ref_Group", "Variant_ID", "Original_LCSC", "Source_Type",
                     "Applied_LCSC", "Assignment_Mode"])
    for p in project.parts:
        code = changes.get(p.designator, p.source_lcsc)
        part = project.gates.index.get(code)
        mpn = project.bom.mpns.get(p.source_line) if p.designator not in changes else None
        cells = [p.designator, p.raw_value, p.source_footprint, code, mpn or (part and part.mpn),
                         p.quantity, int(p.dnp), int(p.protected_lock), p.lock_reason, p.ref_group,
                         p.variant_id, p.source_lcsc, project.cost.catalog.source_type,
                         changes.get(p.designator), modes.get(p.designator, "REPLACE") if p.designator in changes else ""]
        emit(cells)
    return out.getvalue()


def custom_analyze(obj):
    try:
        s = Custom.model_validate(obj)
        bom = _bom(s.bom)
        cfg = Constraints.model_validate({"eval_clock": datetime.now(timezone.utc),
                                          **(s.constraints or {}), "boards": s.boards})
        if s.constraints is None:
            cfg = with_bom_sites(bom, cfg)
        if any(p.variant_id != cfg.variant_id for p in (*bom.parts, *bom.issues)):
            return insufficient(["variant_id"], "请按装配变体拆分 BOM，并在约束中指定 variant_id")
        changes = {p.designator: bom.candidates[p.source_line] for p in bom.parts if p.source_line in bom.candidates}
        if changes and s.analysis:
            raise ValueError("请仅使用候选料号列或 analysis.json 中的一种")
        spec = s.analysis or AnalysisSpec(title="自定义 BOM", quantities=(s.boards,),
                                          plans={"用户候选": changes} if changes else {})
        quote = None
        if s.quote:
            quote = parse_catalog(s.quote.read(), xlsx=s.quote.format == "xlsx", captured_at=s.captured_at)
        catalog = s.catalog or quote
        if catalog is None:
            # 仅让门禁检查原件与缺失证据，不载入任何案例物料或价格。
            catalog = CatalogSnapshot(snapshot_id="NO_QUOTE", parts=(), captured_at=cfg.eval_clock,
                                      currency="CNY", source_type=SourceType.USER_EXPORT_CSV)
        gates = GateEngine(catalog)
        if gates.rules.order_mode != s.mode:
            gates = gates.rebind(catalog, gates.rules.model_copy(update={
                "order_mode": s.mode, "snapshot_id": gates.rules.snapshot_id + "_" + s.mode}))
        project = Project.from_inputs(bom, cfg, spec, gates)
        if quote and s.catalog:
            project = project.with_catalog(overlay_prices(project.gates.catalog, quote, eval_clock=project.cfg.eval_clock))
    except ValidationError as exc:
        return insufficient([".".join(map(str, e["loc"])) or e["msg"] for e in exc.errors()])
    except ValueError as exc:
        return insufficient(["captured_at" if "时间" in str(exc) else "input"], str(exc))

    selection = s.model_dump(include={"boards", "mode", "scope", "joints_per_board"}) | {"case": "custom"}
    missing = set(missing_fees(s, project.cost.mode))
    if missing:
        return dict(selection=selection, **insufficient(missing))
    joints = s.joints_per_board if s.scope == "board" else None
    result = sample(project, s.boards, joints, details=True)
    meta = metadata(project, joints, curve=False)
    if not (quote or s.catalog):
        meta.update(source_type="NO_QUOTE", snapshots=[], fingerprints=[])
        missing.add("quote")
    for p in project.parts:
        if not p.dnp and p.source_lcsc not in project.gates.index:
            missing.add(f"{p.designator}.source_snapshot" if p.source_lcsc else f"{p.designator}.source_lcsc")
    for _, _, _, verdict, _, fields in result["checks"]:
        if verdict == "INSUFFICIENT_EVIDENCE":
            missing.update(fields)
    missing.update(result["missing_prices"])
    if not result["costs"] and not missing:
        missing.add("populated_bom")
    if missing:
        result.update(status="INSUFFICIENT_EVIDENCE", missing_fields=sorted(missing))
        if len(result["costs"]) < 2:
            result["savings_cny"] = None
    if result["selected"] in result["costs"] or "first_assignments" in result:
        result["optimized_csv"] = export_selection(project, result)
    result["warnings"].append(f"贴装费率 {gates.rules.snapshot_id} · {gates.rules.source_type}，仅供估算")
    return dict(selection=selection, result=result, meta=meta)
