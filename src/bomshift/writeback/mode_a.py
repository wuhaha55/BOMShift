"""模式 A 导出、受控写入与重开复验。"""

from pathlib import Path
from pydantic import Field, StrictBool

from bomshift.gates.context import Constraints
from bomshift.ingest.lceda_bridge import LcedaBridge
from bomshift.normalize.units import normalize_footprint, parse_specs
from bomshift.report.analysis import Project
from bomshift.schemas import CatalogSnapshot, Contract, Lcsc, Text, Verdict
from bomshift.writeback.audit import PROPS, bom_csv, capture, compare, dnp, expected_state, refs
from bomshift.writeback.sandbox import Sandbox, fingerprint, manifest, save


class Plan(Contract):
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    constraints: Constraints
    catalog: CatalogSnapshot
    replacements: dict[Text, Lcsc] = Field(min_length=1)
    allow_brand_change: StrictBool = False
    values: dict[Text, Text] = Field(default_factory=dict)


def _approve(state, plan, run):
    if plan.constraints.variant_id or plan.values.keys() - plan.replacements.keys():
        raise ValueError("仅支持当前单一装配变体，Value 必须属于已委托位号")
    sch, pcb = refs(state.sch), refs(state.pcb)
    codes = set(plan.replacements.values())
    for ref in plan.replacements:
        if ref not in sch or ref not in pcb:
            raise ValueError(f"{ref} 不在原理图与 PCB 交集中")
        row, board = sch[ref], pcb[ref]
        if dnp(row) or dnp(board):
            raise ValueError(f"G19 REJECTED {ref} DNP")
        for side in (row, board):
            for key, value in side["other"].items():
                if (key.strip().casefold() in {"protectedlock", "protected lock", "保护锁", "锁定"}
                        and str(value).strip().casefold() not in {"0", "no", "false", "否"}):
                    raise ValueError(f"G18 REJECTED {ref} 已锁定")
        if any(row.get(k) != board.get(k) or not row.get(k)
               for k in ("fields", "footprintId", "footprint", "manufacturer", "supplier")):
            raise ValueError(f"{ref} 原理图与 PCB 前值不一致")
        codes.add(row["fields"]["LCSC Part #"])
    # 同一物料的全部位号共同参与损耗、MOQ、库存与上料去重。
    folder = run / "evaluation"
    folder.mkdir()
    bom_csv(folder / "bom.csv", [r for r in state.sch if r["fields"]["LCSC Part #"] in codes])
    save(folder / "catalog.json", plan.catalog.model_dump(mode="json", exclude_none=True))
    save(folder / "constraints.json", plan.constraints.model_dump(mode="json", exclude_none=True))
    save(folder / "replacements.json", plan.replacements)
    project = Project(folder / "bom.csv", snapshot=folder / "catalog.json")
    batch, _ = project.batch(plan.constraints.boards)
    save(folder / "decision.json", batch)
    decisions = batch["decisions"]["候选"]
    if any(d["eco_only"] for d in decisions):
        save(run / "ECO_PROPOSAL.json", dict(level="L3", automatic_writeback=False,
             changes=plan.replacements, decisions=decisions,
             checklist=["人工复核封装、引脚与焊盘", "核对改版预算", "人工改板后重查 ERC/DRC 与网表"]))
        raise ValueError("G10 跨封装仅生成 L3 ECO 提案")
    evidence = {d["designator"]: d for d in batch["evidence"]}
    if (project.bom.issues or batch["recommended_plan"] != plan.replacements
            or evidence.keys() != plan.replacements.keys()
            or any(d["verdict"] != Verdict.APPROVED_CANDIDATE or d["eco_only"]
                   or d["candidate_lcsc"] != plan.replacements[ref] for ref, d in evidence.items())):
        raise ValueError(f"整组未通过 L2 门禁 {batch['verdict_counts']}，详见 evaluation/decision.json")
    patch = []
    for ref, code in sorted(plan.replacements.items()):
        row = sch[ref]
        fields = row["fields"]
        old, new = (project.gates.index[c] for c in (fields["LCSC Part #"], code))
        component = state.netlist["components"][row["unique"]]
        if set(component.get("pinInfoMap") or {}) != set(old.pin_map or {}):
            raise ValueError(f"G08 {ref} 工程引脚与原件快照不一致")
        if any(component["props"].get(prop) != fields[key] for key, prop in PROPS.items()):
            raise ValueError(f"{ref} 工程网表前值不一致")
        if (not new.mpn or old.mpn != fields["MPN"] or not old.mpn or row["supplier"] != "LCSC"
                or old.manufacturer != row["manufacturer"]
                or (new.manufacturer != old.manufacturer and not plan.allow_brand_change)):
            raise ValueError(f"{ref} 供应商、制造商或原件 MPN 无法在白名单内保持一致")
        if normalize_footprint(row["footprint"]) != normalize_footprint(new.footprint):
            raise ValueError("L2 禁止改封装")
        changes = {"LCSC Part #": new.lcsc, "MPN": new.mpn}
        if new.category in {"resistor", "capacitor", "mlcc_cap", "inductor"}:
            parsed = parse_specs(fields["Value"], new.category)
            if parsed.value_base != new.specs.value_base or parsed.unit != new.specs.unit:
                raise ValueError("L2 禁止保留与候选规格不符的 Value")
        if ref in plan.values:
            value = plan.values[ref]
            parsed = parse_specs(value, new.category)
            if (parsed != parse_specs(fields["Value"], old.category)
                    or parsed.value_base != new.specs.value_base or parsed.unit != new.specs.unit):
                raise ValueError("Value 只允许等价单位表达")
            changes["Value"] = value
        for key, value in changes.items():
            if fields[key] != value:
                edit = dict(designator=ref, field=key, before=fields[key], after=value)
                if new.manufacturer != old.manufacturer:
                    edit.update(brand_changed=True, old_brand=old.manufacturer, new_brand=new.manufacturer)
                patch.append(edit)
    return patch


def execute(project: Path, copy_dir: Path, *, plan=None, apply=False, bridge=None):
    if (plan is None and apply is not False) or (plan is not None and apply is not True):
        raise ValueError("写回必须同时提供 --plan 与 --apply")
    if plan is not None:
        plan = Plan.model_validate_json(Path(plan).read_bytes())
    bridge = bridge or LcedaBridge()
    version = bridge.doctor()
    box = Sandbox(project, copy_dir, plan.source_sha256 if plan else None)
    record = dict(mode="A", version=version, run=str(box.run), source_sha256=box.sha,
                  project_sha256=box.files[box.project.name], status="PENDING")
    try:
        box.check()
        if plan is None:
            before = bridge.visit(box.project)
            capture(box.run / "before", before)
            status = "EXPORTED"
        else:
            record.update(source_type=plan.catalog.source_type.value, snapshot=plan.catalog.snapshot_id)
            save(box.run / "plan.json", plan.model_dump(mode="json", exclude_none=True))
            expected = None

            def prepare(state):
                nonlocal expected
                capture(box.run / "before", state)
                edits = _approve(state, plan, box.run)
                brands = [e for e in edits if e.get("brand_changed") and e["field"] == "LCSC Part #"]
                if brands:
                    record.update(brand_changed=True, brand_changes=brands,
                                  manual_review="请人工核对制造商字段，客户端仅写回料号、MPN 和等价 Value。")
                expected = expected_state(state, edits)
                save(box.run / "patch.json", edits)
                box.check()
                return [{k: e[k] for k in ("designator", "field", "before", "after")} for e in edits]

            before = bridge.visit(box.project, prepare)
            if expected is None:
                raise ValueError("没有已批准的补丁")
            # 写前即固定预期值，禁止从回执或可变文件重建授权。
            saved = manifest(box.copy)
            after = bridge.visit(box.project)
            capture(box.run / "after", after)
            record.update(compare(expected, after))
            if record["differences"]:
                raise ValueError("独立复验发现差异")
            current = manifest(box.copy)
            for name in current.keys() | saved.keys():
                if name.lower().endswith((".esch2", ".epcb2", ".epan2")) and current.get(name) != saved.get(name):
                    raise ValueError(f"重开时工程文档被改写 {name}")
            status = "VERIFIED"
        box.check()
        files = manifest(box.copy)
        if any(files.get(k) != box.files.get(k) for k in files.keys() | box.files.keys()
               if k.lower().endswith(".evar")):
            raise ValueError("装配变体发生变化")
        record.update(status=status, copy_sha256=fingerprint(files), source_unchanged=True,
                      designators=len(before.sch), erc=len(before.erc), drc=len(before.drc))
        save(box.run / "verification.json", record)
    except (Exception, KeyboardInterrupt) as exc:
        record.update(error=f"{type(exc).__name__} {exc}", status="ROLLBACK_FAILED")
        try:
            box.rollback()
            record.update(status="ROLLED_BACK", copy_sha256=box.sha)
        except Exception as failure:
            record.update(rollback_error=str(failure))
        try:
            record.update(source_unchanged=manifest(box.root) == box.files)
        except Exception:
            record.update(source_unchanged=False)
        save(box.run / "verification.json", record)
    return record
