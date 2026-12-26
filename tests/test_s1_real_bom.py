from decimal import Decimal
from io import StringIO
import json
from pathlib import Path

import pytest

from bomshift.cli import main
from bomshift.ingest.csv_parser import parse_stream
from bomshift.normalize.units import UnitParseError, normalize_footprint, parse_specs


@pytest.mark.parametrize("raw", ["LQFP-48", "TQFP-44", "QFP-64", "MSOP-8", "SOT-223", "SOT-23-5",
                                 "SMD3225-4P", "Header-1x4", "Header-2x10", "0603_1608Metric"])
def test_packages(raw):
    pkg = normalize_footprint(raw)
    assert pkg.upper() == raw.upper().split("_")[0]
    assert normalize_footprint(pkg) == pkg


@pytest.mark.parametrize("token,watts", [("0.1W", ".1"), ("100mW", ".1"), ("1/10W", ".1"),
                                         ("1/8W", ".125"), ("1/4W", ".25")])
def test_power(token, watts):
    part = parse_specs("10K 1% " + token, "resistor")
    assert part.power_rating_w == Decimal(watts) and part.tolerance_pct == 1


def test_separators():
    assert parse_specs("100nF/25V", "capacitor").voltage_rating_v == 25
    for sep in ("/", ",", "，"):
        assert parse_specs(sep.join(["10uF", "16V", "X5R"]), "mlcc_cap") == parse_specs(
            "10uF 16V X5R", "mlcc_cap")


def test_ambiguous_still_blocked():
    for raw in ("Header-3x2", "SMD3225-0P", "QFP-0", "0603_2012Metric"):
        with pytest.raises(UnitParseError, match="G22"):
            normalize_footprint(raw)
    for raw in ("10K 16V 50V", "10K TBD", "10K NC", "10K 1/0W", "10K 1/8", "10K 1W 2W", "10K//25V"):
        with pytest.raises(UnitParseError, match="G22"):
            parse_specs(raw, "resistor")


def test_applied_priority():
    for old in ("", "C25804", "C99999"):
        bom = parse_stream(StringIO("Designator,Value,DNP,LCSC,Applied_LCSC,Suggested_LCSC,MPN\n"
                                    f"R1,10K,0,{old},C25804,C25804,OLD\n"))
        assert bom.parts[0].source_lcsc == "C25804" and not bom.candidates
        assert "Applied_LCSC" in str(bom.parts[0].field_provenance)
        if old != "C25804":
            assert not bom.mpns


def test_stm32_handoff(tmp_path, capsys):
    demo = Path(__file__).parents[1]/"examples/real_stm32_scan/bom.csv"
    a, b = tmp_path/"scan", tmp_path/"review"
    assert main(["scan", "--bom", str(demo), "--boards", "5", "--out", str(a), "--apply-suggested", "--json"]) == 0
    scan = json.loads(capsys.readouterr().out)
    assert main(["analyze", "--bom", str(a/"scan.csv"), "--qty", "5", "--out", str(b)]) == 0
    report = json.loads((b/"report.json").read_bytes())
    assert not report["input_issues"]
    rows = {p["designator"]: p for p in report["rows"]}
    assert len(rows) == 11 and rows["R2"]["parsed_specs"]["power_rating_w"] == "0.1"
    applied = {r["designator"]: r["suggested_lcsc"] for r in scan["rows"] if r["suggested_lcsc"]}
    assert len(applied) == 4
    assert all(rows[ref]["source_lcsc"] == code for ref, code in applied.items())
    batch = report["batches"][0]
    assert not batch["recommended_plan"] and not batch["totals"]
    assert all(d["designator"] not in applied for d in batch["decisions"]["用户候选"])
