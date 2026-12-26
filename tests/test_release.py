"""第七阶段封版。只使用脱敏样本与标准工作簿。"""

import csv
import json
from pathlib import Path

from openpyxl import Workbook
import pytest

from bomshift.ingest.csv_parser import parse_csv
from bomshift.report.analysis import Project, digest
from bomshift.report.renderer import render


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "examples"


def workbook():
    book = Workbook()
    with (CASES / "case2_trap_rejection/bom.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.reader(stream):
            book.active.append(row)
    return book


def test_xlsx_full_case_and_original_hash(tmp_path):
    folder = CASES / "case2_trap_rejection"
    target = tmp_path / "bom.xlsx"
    book = workbook()
    book.active["E2"] = True
    book.active["F2"] = 1
    book.save(target)
    original = digest(target)
    project = Project(target, snapshot=folder / "catalog_demo_v1.json",
                      constraints=folder / "constraints.json", spec=folder / "analysis.json")
    baseline = Project(folder / "bom.csv")
    assert project.bom == baseline.bom
    data = project.analyze([5])
    assert data["batches"] == baseline.analyze([5])["batches"]
    assert data["source_sha256"]["bom"] == original == digest(target)


def test_xlsx_ambiguity_and_duplicate_at_source_row(tmp_path):
    target = tmp_path / "bom.xlsx"
    book = workbook()
    book.active["B2"] = "10M"
    book.active["A4"] = "C2"
    book.save(target)
    issues = parse_csv(target).issues
    assert [d.source_line for d in issues] == [2, 3, 4]
    assert all(d.insufficient_gates == ("G22",) for d in issues)


@pytest.mark.parametrize("case", ["formula", "hidden", "merged", "multiple", "decimal", "invalid"])
def test_xlsx_fail_closed(tmp_path, case):
    path = tmp_path / "bom.xlsx"
    book = workbook()
    if case == "formula":
        book.active["B2"] = "=1+1"
    elif case == "hidden":
        book.active.row_dimensions[3].hidden = True
    elif case == "merged":
        book.active.merge_cells("B2:B3")
    elif case == "multiple":
        book.create_sheet("variant")
    elif case == "decimal":
        book.active["B2"] = 0.125
    book.save(path)
    if case == "invalid":
        path.write_bytes(b"missing")
    with pytest.raises(ValueError):
        parse_csv(path)


def test_redacted_field_board():
    root = CASES / "field_board"
    meta = json.loads((root / "provenance.json").read_bytes())
    assert digest(root / "bom.csv") == meta["export_sha256"]
    assert meta["matched_refs"] == 36 and meta["exported_refs"] == 9
    project = Project(root / "bom.csv")
    data = project.analyze()
    batch, = data["batches"]
    assert not batch["recommended_plan"] and not batch["totals"] and not data["eco"]
    assert batch["verdict_counts"] == {"INSUFFICIENT_EVIDENCE": 9}
    ds = batch["decisions"]["缺证测试"]
    first = [d for d in ds if d.get("assignment_mode") == "FIRST_ASSIGN"]
    assert len(first) == 7 and not batch["first_assignments"]
    assert all("source_lcsc" not in d["missing_fields"] and
               {"candidate.pin_count", "candidate.pin_map", "candidate.eol_status"} <= set(d["missing_fields"])
               for d in first)
    assert sum("raw_value" in d["missing_fields"] for d in ds) == 2
    assert all(d["snapshot_ids"] and d["checked_gates"] for d in ds)
    assert all("DEMO_SYNTHETIC" in view for view in render(data))
