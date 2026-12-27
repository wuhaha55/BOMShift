"""Only declared BOM requirements count for first assignment."""
import csv
from datetime import datetime
import json

import pytest

from bomshift.cli import main
from test_s4_real_assign import QUOTE


@pytest.mark.parametrize("ref,value,missing,gates", [
    ("R1", "10K", {"power_rating_w", "tolerance_pct"}, {"G02", "G03"}),
    ("R1", "10K 1%", {"power_rating_w"}, {"G02"}),
    ("R1", "10K 0.1W", {"tolerance_pct"}, {"G03"}),
    ("R1", "10K 1% 0.1W", set(), set()),
    ("C1", "100nF", {"voltage_rating_v", "dielectric", "tolerance_pct"}, {"G01", "G03", "G04"}),
    ("C1", "100nF 50V X7R", {"tolerance_pct"}, {"G03"}),
    ("C1", "100nF 50V ±10%", {"dielectric"}, {"G04"}),
    ("C1", "100nF X7R ±10%", {"voltage_rating_v"}, {"G01"}),
    ("C1", "100nF 50V X7R ±10%", set(), set()),
])
def test_minimum(tmp_path, monkeypatch, ref, value, missing, gates):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, tzinfo=tz)

    monkeypatch.setattr("bomshift.report.analysis.datetime", Clock)
    bom, out = tmp_path/"bom.csv", tmp_path/"result"
    header = "Designator,Value,Footprint,LCSC,MPN,DNP"
    row = f"{ref},{value},0603,,,0"
    if ref == "C1" and not missing:
        header += ",orientation_verified"
        row += ",1"
    bom.write_text(f"{header}\n{row}\n", encoding="utf8")
    assert main(["run", "--bom", str(bom), "--quote", str(QUOTE), "--boards", "10",
                 "--out", str(out), "--json"]) == 0
    batch = json.loads((out/"report.json").read_bytes())["batches"][0]
    decision, = batch["decisions"]["用户候选"]
    assert decision["assignment_mode"] == "FIRST_ASSIGN"
    assert decision["verdict"] == ("INSUFFICIENT_EVIDENCE" if missing else "APPROVED_CANDIDATE")
    assert set(decision["missing_fields"]) == missing
    assert set(decision["insufficient_gates"]) == (gates | {"G21"} if missing else set())
    with (out/"optimized_bom.csv").open(encoding="utf8") as stream:
        exported, = csv.DictReader(stream)
    assert exported["Applied_LCSC"] == ("" if missing else {"R1": "C25804", "C1": "C14663"}[ref])
