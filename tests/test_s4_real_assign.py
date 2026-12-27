"""真实镜像身份，合成报价与物理证据，仅用于门禁回归。"""
import csv
from datetime import datetime
import json

import pytest

from bomshift.cli import main
from bomshift.report.analysis import Project
from test_v2_features import ROOT, CASE1, CASE2

BOM = ROOT / "examples/real_stm32_scan/bom.csv"
QUOTE = ROOT / "tests/fixtures/real_stm32_first_assign_quotes.csv"


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, tzinfo=tz)
    monkeypatch.setattr("bomshift.report.analysis.datetime", Clock)

    def execute(boards, oriented=False, missing=False, voltage=False, unknown=False, complete=False):
        with BOM.open(encoding="utf8") as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            ref = row["Designator"]
            if complete:
                row["Value"] = {"R3": "4.7K 1% 0.125W", "C2": "100nF 50V X7R ±10%",
                                "C3": "1uF 16V X7R ±10%"}.get(ref, row["Value"])
            row["orientation_verified"] = "1" if oriented and ref in ("C2", "C3") else ""
            row["候选料号"] = ""
            if ref == "C2" and voltage:
                row.update(Value="100nF 100V X7R", 候选料号="C14663")
            if ref == "R2" and unknown:
                row.update(LCSC="C99999", 候选料号="C25804")
        bom = tmp_path/"bom.csv"
        with bom.open("w", encoding="utf8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        quote = tmp_path/"quote.csv"
        text = QUOTE.read_text("utf-8-sig")
        quote.write_text(text.replace(",0,-55,125", ",0,,", 1) if missing else text, encoding="utf8")
        out = tmp_path/"result"
        assert main(["run", "--bom", str(bom), "--quote", str(quote), "--boards", str(boards),
                     "--out", str(out), "--json"]) == 0
        result = json.loads(capsys.readouterr().out)
        batch = json.loads((out/"report.json").read_bytes())["batches"][0]
        assert batch["savings_cny"] is None and batch["recommended_plan"] == {}
        with (out/"optimized_bom.csv").open(encoding="utf8") as stream:
            exported = {r["Designator"]: r for r in csv.DictReader(stream)}
        ds = {d["designator"]: d for d in batch["decisions"]["用户候选"]}
        return ds, exported, result, out
    return execute


def test_review(run):
    ds, rows, summary, out = run(5)
    assert summary["first_assignments"] == {} and summary["status"] == "INSUFFICIENT_EVIDENCE"
    assert summary["avoidable_feeder_fee_upper_bound_cny"] == "20.00"  # 仅 R2 满足最小要求集
    assert set(ds) == {"R2", "R3", "C2", "C3"}
    missing = {"R3": {"tolerance_pct", "power_rating_w"}, "C2": {"tolerance_pct"},
               "C3": {"dielectric", "tolerance_pct"}}
    for ref, d in ds.items():
        assert d["assignment_mode"] == "FIRST_ASSIGN"
        assert d["verdict"] == ("CONDITIONAL_REVIEW" if ref == "R2" else "INSUFFICIENT_EVIDENCE")
        assert set(d["missing_fields"]) == missing.get(ref, set())
        assert d["review_gates"] == (["G16"] if ref.startswith("R") else ["G12", "G16"])
        assert not rows[ref]["Applied_LCSC"] and not rows[ref]["Assignment_Mode"]
    notes = (out/"missing_evidence_checklist.md").read_text("utf8")
    assert all("specs.dielectric" not in line for line in notes.splitlines() if "C25804" in line or "C17673" in line)
    for name in ("report.md", "report.html"):
        report = (out/name).read_text("utf8")
        assert "首次指派" in report and "可避开换料费上限" in report


@pytest.mark.parametrize("oriented", [False, True])
def test_apply(run, oriented):
    ds, rows, summary, _ = run(10, oriented=oriented, complete=True)
    expected = {"R2": "C25804", "R3": "C17673"}
    if oriented:
        expected.update(C2="C14663", C3="C28323")
    assert summary["first_assignments"] == expected and summary["status"] == "FIRST_ASSIGN"
    for ref, code in expected.items():
        d = ds[ref]
        assert d["assignment_mode"] == "FIRST_ASSIGN" and d["verdict"] == "APPROVED_CANDIDATE"
        assert d["benefit"] is None and d["group_savings_cny"] is None
        assert rows[ref]["Applied_LCSC"] == rows[ref]["LCSC Part #"] == code
        assert rows[ref]["Assignment_Mode"] == "FIRST_ASSIGN"


def test_reject(run):
    ds, rows, summary, _ = run(10, voltage=True)
    assert ds["C2"]["verdict"] == "REJECTED" and "G01" in ds["C2"]["rejected_gates"]
    assert rows["C2"]["Applied_LCSC"] == "" and summary["status"] == "INSUFFICIENT_EVIDENCE"


def test_missing(run):
    ds, rows, _, out = run(10, missing=True)
    d = ds["C2"]
    assert d["assignment_mode"] == "FIRST_ASSIGN" and d["verdict"] == "INSUFFICIENT_EVIDENCE"
    for field in ("candidate.temp_min_c", "candidate.temp_max_c"):
        assert field in d["missing_fields"] and field in (out/"missing_evidence_checklist.md").read_text("utf8")
    assert not rows["C2"]["Applied_LCSC"]


def test_unknown_source(run):
    ds, _, _, _ = run(10, unknown=True)
    assert "assignment_mode" not in ds["R2"] and "source_snapshot" in ds["R2"]["missing_fields"]


def test_existing_cases():
    assert Project(CASE1).analyze()["frontier"]["strict_switches"] == [581]
    batch = Project(CASE2).analyze()["batches"][0]
    assert batch["verdict_counts"]["REJECTED"] == 4 and batch["verdict_counts"]["INSUFFICIENT_EVIDENCE"] == 1
