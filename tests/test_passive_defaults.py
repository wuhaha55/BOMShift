"""P0-2: same-package estimates, never substitute temperature or commercial evidence."""
import csv
from decimal import Decimal
from datetime import datetime
import json

import pytest

from bomshift.cli import main
from bomshift.ingest.basic_matcher import index, mirror_catalog
from bomshift.ingest.price_provider import FileSnapshotProvider, overlay_prices
from test_s4_real_assign import QUOTE
from test_s5_quote_scan import BOARD


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, tzinfo=tz)
    monkeypatch.setattr("bomshift.report.analysis.datetime", Clock)


def test_minimal_quote(tmp_path):
    quote = tmp_path/"prices.csv"
    with QUOTE.open(encoding="utf-8-sig") as src, quote.open("w", newline="", encoding="utf8") as dst:
        csv.writer(dst).writerows(row[:12] for row in csv.reader(src))
    bom = tmp_path/"bom.csv"
    bom.write_text("Designator,Value,Footprint,LCSC,MPN,DNP,候选料号\n"
                   "R1,10K 1% 0.1W,0603,,,0,\nC1,100nF 50V X7R ±10%,0603,,,0,\n"
                   "R2,4.7K 1% 0.125W,0603,,,0,C17673\n", encoding="utf8")
    out = tmp_path/"run"
    assert main(["run", "--bom", str(bom), "--quote", str(quote), "--boards", "10", "--out", str(out)]) == 0
    batch = json.loads((out/"report.json").read_bytes())["batches"][0]
    ds = {d["designator"]: d for d in batch["decisions"]["用户候选"]}
    assert ds["R1"]["verdict"] == "APPROVED_CANDIDATE"
    assert ds["C1"]["review_gates"] == ["G12"]
    assert set(ds["C1"]["missing_fields"]) == {"candidate.temp_min_c", "candidate.temp_max_c"}
    assert "G07" in ds["R2"]["checked_gates"] and ds["R2"]["eco_only"]
    assert "G10" in ds["R2"]["rejected_gates"] + ds["R2"]["review_gates"]
    assert "默认值仅供同封装参考" in (out/"scan/missing_evidence_checklist.md").read_text("utf8")


def test_override():
    base = mirror_catalog(index(), {"C17673"}, typed=True)
    old, = base.parts
    assert "STD_DEFAULT:pads,tape_length_mm,tape_rotation_deg" in old.param_confidence
    quote = FileSnapshotProvider(QUOTE).snapshot()
    row = next(p for p in quote.parts if p.lcsc == old.lcsc)
    row = row.model_copy(update=dict(tape_length_mm=250, tape_rotation_deg=90))
    partial = row.model_copy(update={"tape_rotation_deg": None})
    first, = overlay_prices(base, quote.model_copy(update={"parts": (partial,)})).parts
    assert first.param_confidence.endswith("|STD_DEFAULT:tape_rotation_deg")
    merged = overlay_prices(base, quote.model_copy(update={"parts": (row,)}))
    part, = merged.parts
    assert part.pads == row.pads != old.pads
    assert (part.tape_length_mm, part.tape_rotation_deg) == (250, 90)
    assert "STD_DEFAULT" not in part.param_confidence
    with pytest.raises(ValueError, match="tape_rotation_deg"):
        overlay_prices(merged, quote)


def test_scope():
    from bomshift.ingest.passive_defaults import apply_defaults

    part, = mirror_catalog(index(), {"C25804"}, typed=False).parts
    for category in ("diode", "mosfet", "ic", "connector"):
        assert not apply_defaults(part.model_copy(update={"category": category})).pads
    for pkg in ("0201", "2512", "SOT-23"):
        assert not apply_defaults(part.model_copy(update={"footprint": pkg})).pads
    coil, = mirror_catalog(index(), {"C1034"}, typed=True).parts
    assert coil.category == "inductor" and coil.pin_count == 2 and coil.pads
    assert coil.specs.unit == "H" and coil.specs.value_base == Decimal("4.7e-6")
    assert not apply_defaults(part.model_copy(update={"pin_count": 3})).pads
    geometries = set()
    for pkg in ("0402", "R0603", "0805", "1206"):
        filled = apply_defaults(part.model_copy(update={"footprint": pkg}))
        geometries.add(filled.pads.pitch_mm)
        assert filled.tape_length_mm == 200 and filled.tape_rotation_deg == 0
    assert len(geometries) == 4


def test_full_lcsc(tmp_path, capsys):
    assert main(["run", "--bom", str(BOARD/"bom.csv"), "--quote", str(BOARD/"quotes.csv"),
                 "--boards", "5", "--out", str(tmp_path/"run"), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["recommended_plan"] == {"C1": "C12891"} and result["savings_cny"] == "22.20"
