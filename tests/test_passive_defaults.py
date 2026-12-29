"""P0-2: same-package estimates, never substitute temperature or commercial evidence."""
import csv
from decimal import Decimal
from datetime import datetime
import json

import pytest

from bomshift.cli import main
from bomshift.ingest.basic_matcher import index, mirror_catalog
from bomshift.ingest.catalog_importer import parse_catalog
from bomshift.ingest.passive_defaults import apply_defaults, default_fields
from bomshift.ingest.price_provider import FileSnapshotProvider, overlay_prices
from test_s4_real_assign import QUOTE
from test_s5_quote_scan import BOARD


@pytest.mark.parametrize("category", ["resistor", "mlcc_cap", "inductor"])
@pytest.mark.parametrize("package", ["0402", "0603", "0805", "1206"])
def test_unlisted_chip(category, package):
    from bomshift.schemas import CatalogPart
    raw = CatalogPart(lcsc="C9999", mpn="ABC", manufacturer="M", category=category,
                      footprint=package, specs={})
    part = apply_defaults(raw)
    assert part.pin_count == 2 and part.pin_map == {"1": "PASSIVE", "2": "PASSIVE"}
    assert part.exposed_pad == "NONE" and part.internal_shorts == ()
    assert default_fields(part) == {"pin_count", "pin_map", "exposed_pad", "internal_shorts", "pin1_mark"}
    assert part.pads is part.eol_status is part.specs.temp_min_c is None
    assert apply_defaults(part) == part


def test_explicit_pin_evidence_replaces_inference():
    raw = ("LCSC,MPN,Brand,Category,Package,Price,Description\n"
           "C9999,X,M,mlcc_cap,0603,1,100nF")
    snapshot = parse_catalog(raw.encode(), captured_at="2026-12-25T00:00:00Z")
    empty = snapshot.model_copy(update={"parts": ()})
    base = overlay_prices(empty, snapshot)
    assert "pin_count" in default_fields(base.parts[0])
    declared = parse_catalog(raw.replace("Description", "Description,pin_count,exposed_pad,internal_shorts")
                             .replace("100nF", '100nF,4,EP,"[[""1"",""3""]]"').encode(),
                             captured_at="2026-12-25T00:00:00Z")
    part, = overlay_prices(base, declared).parts
    assert part.pin_count == 4 and part.exposed_pad == "EP" and part.internal_shorts == (("1", "3"),)
    assert not default_fields(part) and part.pin_map is part.pads is None
    for change in (dict(pin1_mark="+"), dict(pin_map={"1": "+", "2": "-"}),
                   dict(mpn="resistor array"), dict(category="led"), dict(footprint="SOT-23")):
        raw_part = snapshot.parts[0].model_copy(update=change)
        assert apply_defaults(raw_part) is raw_part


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
    assert ds["C1"]["review_gates"] == []
    assert set(ds["C1"]["missing_fields"]) == {"candidate.temp_min_c", "candidate.temp_max_c"}
    assert "G07" in ds["R2"]["checked_gates"] and ds["R2"]["eco_only"]
    assert "G10" in ds["R2"]["rejected_gates"] + ds["R2"]["review_gates"]
    assert "默认值仅供同封装参考" in (out/"scan/missing_evidence_checklist.md").read_text("utf8")


def test_override():
    base = mirror_catalog(index(), {"C17673"}, typed=True)
    old, = base.parts
    assert default_fields(old) == {"pads", "tape_length_mm", "tape_rotation_deg", "pin_map",
                                   "pin1_mark", "exposed_pad", "internal_shorts"}
    quote = FileSnapshotProvider(QUOTE).snapshot()
    row = next(p for p in quote.parts if p.lcsc == old.lcsc)
    row = row.model_copy(update=dict(tape_length_mm=250, tape_rotation_deg=90, pin_map=old.pin_map,
                                     pin1_mark="NONPOLAR", exposed_pad="NONE", internal_shorts=()))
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


def test_hk32_review_survives_complete_part_evidence(tmp_path, capsys):
    from bomshift.schemas import CatalogPart

    refs = {"C2", "C4", "C5", "C6", "C7", "C8", "C9", "C14"}
    bom = tmp_path/"bom.csv"
    bom.write_text("Designator,Value,Footprint,LCSC,DNP,Category,Quantity\n" + "".join(
        f"{ref},100nF,C0603,C30926,0,mlcc_cap,1\n" for ref in sorted(refs)), encoding="utf8")
    specs = tmp_path/"specs"
    specs.mkdir()
    quote = tmp_path/"quote.csv"
    with quote.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow("LCSC MPN Brand Category Package Price Stock MOQ MPQ Library captured_at 描述 规格参数".split())
        for lcsc, mpn, brand, price, tier in [
            ("C30926", "0603B104K500NT", "FH", "0.0104", "extended"),
            ("C14663", "CC0603KRX7R9BB104", "YAGEO", "0.0118", "basic"),
        ]:
            writer.writerow([lcsc, mpn, brand, "mlcc_cap", "0603", price, 4000, 1, 4000, tier,
                             "2026-12-26T00:00:00Z", "100nF ±10% 50V", "温度系数=X7R"])
            part = CatalogPart(lcsc=lcsc, mpn=mpn, manufacturer=brand, footprint="0603", category="mlcc_cap",
                               specs=dict(dielectric="X7R", temp_min_c=-55, temp_max_c=125),
                               eol_status="ACTIVE", eol_source="fixture", param_confidence="DATASHEET_AI_ACCEPTED")
            (specs/f"{lcsc}.json").write_text(part.model_dump_json(), encoding="utf8")
    out = tmp_path/"run"
    assert main(["run", "--bom", str(bom), "--quote", str(quote), "--boards", "5",
                 "--specs", str(specs), "--out", str(out), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert not result["recommended_plan"] and result["verdict_counts"] == {"CONDITIONAL_REVIEW": 8}
    decisions = json.loads((out/"report.json").read_bytes())["batches"][0]["decisions"]["用户候选"]
    assert {d["designator"] for d in decisions} == refs
    assert all(d["candidate_lcsc"] == "C14663" and not d["missing_fields"]
               and d["review_gates"] == ["G04", "G09", "G16"] for d in decisions)
