"""Case 3 限定的离线 BOM + JSON 网表副本复验。没有 EDA 工程写接口。"""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from bomshift.ingest.csv_parser import parse_csv
from bomshift.report.analysis import Project, digest


def _read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        columns = reader.fieldnames or []
        required = {"Designator", "LCSC Part #", "MPN", "DNP", "Footprint", "Value"}
        if not required.issubset(columns) or len(columns) != len(set(columns)):
            raise ValueError("副本验证要求标准英文列名和明确的 DNP")
        rows = list(reader)
    if len(rows) != len({r["Designator"] for r in rows}):
        raise ValueError("副本中位号重复")
    return columns, rows


def _netlist(path, refs):
    data = json.loads(path.read_bytes())
    endpoints = [pin for pins in data["nets"].values() for pin in pins]
    if len(set(endpoints)) != len(endpoints) or {p.rsplit(".", 1)[0] for p in endpoints} != refs:
        raise ValueError("网表连接重复或位号集合不匹配")
    return data


def _write_copy(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify_copy(project: Project, boards: int, copy_dir: Path, *, apply: bool = False):
    """仅对重新分析得到的整组同封装推荐修改料号和 MPN，绝不接受外部补丁。"""
    if apply is not True:
        raise ValueError("离线 L2 必须显式传入 --apply")
    if "netlist" not in project.paths or project.bom.issues:
        raise ValueError("须提供完整 BOM 与 netlist.json")
    project.check_inputs()
    batch, _ = project.batch(boards)
    chosen = batch["recommended_plan"]
    if not chosen or batch["eco"]:
        raise ValueError("没有可写回的同封装建议，L3 ECO 仅供人工评估")
    evidence = {d["designator"]: d for d in batch["evidence"]}
    columns, rows = _read(project.paths["bom"])
    refs = {row["Designator"] for row in rows}
    if set(project.rows) != refs or len(rows) != len(project.parts):
        raise ValueError("仅支持单变体且每行一个位号")
    nets = _netlist(project.paths["netlist"], refs)
    expected = [dict(row) for row in rows]
    patches = []
    for row in expected:
        ref = row["Designator"]
        if ref not in chosen:
            continue
        decision = evidence[ref]
        target = project.gates.index[chosen[ref]]
        if (decision["verdict"] != "APPROVED_CANDIDATE" or decision["eco_only"]
                or target.lcsc != decision["candidate_lcsc"] or project.rows[ref].dnp):
            raise ValueError(f"{ref} 不满足 L2 条件")
        for field, value in (("LCSC Part #", target.lcsc), ("MPN", target.mpn)):
            if row[field] != value:
                patches.append(dict(designator=ref, field=field, before=row[field], after=value))
                row[field] = value
    source = {key: project.paths[key].read_bytes() for key in ("bom", "netlist")}
    project.check_inputs()
    token = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run = Path(copy_dir) / ".bomshift_work" / f"{token}_{project.hashes['bom'][:12]}"
    copy = run / "copy"
    copy.mkdir(parents=True, exist_ok=False)
    files = {"bom": copy / "bom.csv", "netlist": copy / "netlist.json"}
    for key, file in files.items():
        file.write_bytes(source[key])
        if digest(file) != project.hashes[key]:
            raise ValueError("副本 SHA-256 不一致，未启动写回")
    _save(run / "patch.json", patches)
    record = dict(mode="B", level="L2", source_type=project.cost.catalog.source_type.value,
                  boards=boards, source_sha256=project.hashes, changed=sorted(chosen),
                  directory=str(run), drc="SKIPPED_OFFLINE", status="VERIFIED")
    try:
        _write_copy(files["bom"], columns, [row.copy() for row in expected])
        new_columns, actual = _read(files["bom"])
        reopened = parse_csv(files["bom"])
        if new_columns != columns or actual != expected or reopened.issues:
            raise ValueError("副本重开后发现清单外字段、位号或 DNP 变化")
        if {p.designator: p.dnp for p in reopened.parts} != {p.designator: p.dnp for p in project.parts}:
            raise ValueError("位号或 DNP 复验失败")
        if _netlist(files["netlist"], refs) != nets or digest(files["netlist"]) != project.hashes["netlist"]:
            raise ValueError("网表复验失败")
        project.check_inputs()
    except Exception as exc:
        record.update(status="ROLLED_BACK", failure=str(exc))
        for key, file in files.items():
            if file.exists():
                (run / ("failed_" + file.name)).write_bytes(file.read_bytes())
            file.write_bytes(source[key])
            if digest(file) != project.hashes[key]:
                raise RuntimeError("回滚复验失败") from exc
    record["copy_sha256"] = {key: digest(file) for key, file in files.items()}
    _save(run / "verification.json", record)
    return record
