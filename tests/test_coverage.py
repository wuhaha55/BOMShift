import csv
from collections import Counter
from io import StringIO
import json
from pathlib import Path

import pytest

from bomshift.ingest import basic_matcher as bm
from bomshift.normalize import categories as cats


@pytest.fixture(scope="module")
def db():
    return bm.Index((bm.DATA / "basic_ref_parts.csv").read_bytes())


def test_scan_categories():
    assert cats.normalize_category("Q1 NPN") == "unknown"
    assert cats.classify_scan_category("定制", "R1", "10K") == "unknown"
    assert cats.classify_scan_category("", "Q1", "AO3400") == "transistor"
    for raw, kind in [("三极管", "bjt"), ("NPN", "bjt"), ("JST", "connector"), ("有源晶振", "oscillator"),
                      ("光耦", "optocoupler"), ("按键", "switch"), ("磁珠", "ferrite_bead"), ("齐纳", "diode")]:
        assert cats.normalize_category(raw) == kind


def test_index(db):
    counts = Counter()
    for (kind, package), entries in db.components.items():
        assert package
        counts[kind] += sum(item["stock"] > 0 for item, attrs in entries)
    print(dict(counts))
    for category in ("inductor", "ferrite_bead", "diode", "esd", "tvs", "led", "mosfet", "bjt"):
        assert counts[category] > 0


def test_coverage(db):
    raw = (Path(__file__).parent/"fixtures/coverage_bom.csv").read_bytes()
    result = bm.scan_basic(raw, db=db, apply_suggested=True)
    exported = list(csv.DictReader(StringIO(result["csv"])))
    for r, line in zip(result["rows"], exported, strict=True):
        for field in ("category", "match_scope", "reason_code"):
            assert r[field] and r[field] == line[field.title()]
        ref = r["designator"]
        if ref == "MISC1":
            assert r["match_scope"] == "unsupported" and r["reason_code"] == "UNSUPPORTED_CATEGORY"
        elif ref in {"J1", "Y1", "SW1", "OK1", "U1"}:
            assert r["match_scope"] == "manual" and r["category"] != "unknown"
            assert r["status"] == r["reason_code"] == "MANUAL_REVIEW" and not r["suggested_lcsc"]
        else:
            assert r["match_scope"] == "auto"
            assert r["suggested_lcsc"] or r["reason_code"] == "NO_BASIC_MATCH"
            assert r["suggested_lcsc"], ref
            source = db.records[r["suggested_lcsc"]]
            a = json.loads(source["attributes"])
            if ref.startswith("Q"):
                assert a.get("Type", a.get("type")).upper() == {
                    "Q1":"N-CHANNEL", "Q2":"P-CHANNEL", "Q3":"NPN", "Q4":"PNP"}[ref]
            if ref in ("R1", "C1"):
                assert ("Resistance" if ref == "R1" else "Capacitance") in a
            if ref == "TVS1":
                assert "G18" in str(r["warnings"]) and not line["Applied_LCSC"]
    again = bm.scan_basic(result["csv"].encode(), db=db)
    assert next(csv.reader(StringIO(again["csv"]))).count("Category") == 1


def test_no_guess_or_downgrade(db):
    raw = """Designator,Value,Footprint,DNP,Category
Q1,MOSFET 30V 1A,SOT-23,0,
Q2,N-CH 9000V 1A,SOT-23,0,
L1,3.9nH 100A 1mΩ,0402,0,
FB1,600Ω@1Hz,0603,0,
LED1,Red 0.2V,0603,0,
D1,Zener 5.123V,SMB,0,
R1,10K,0603,0,connector
Q3,PNP 10V 1mA,SOT-23,0,NPN
"""
    result = bm.scan_basic(raw.encode(), db=db)
    assert all(not r["suggested_lcsc"] for r in result["rows"])
    assert result["rows"][-2]["match_scope"] == "manual"


def test_conditional_ratings_require_same_test_point():
    from bomshift.ingest.scan_components import matches, measurement

    for key, rating, condition, different in (("Ω", "5Ω", "10V", "5V"), ("vf", "1V", "50mA", "10mA")):
        attrs = measurement(key, rating + "@" + condition)
        assert matches(attrs, attrs)
        assert not matches(attrs, measurement(key, rating + "@" + different))
        assert not matches(attrs, measurement(key, rating))


def test_explicit_columns_are_not_ignored(db):
    raw = """Designator,Value,Footprint,DNP,RDS(on),Vf,Illumination Color
Q1,N-CH 60V 115mA,SOT-23,0,1mΩ@10V,,
D1,Schottky 30V 3A,SMA,0,,1mV@3A,
LED1,2.4V 20mA,0603,0,,,Blue
"""
    assert not any(r["suggested_lcsc"] for r in bm.scan_basic(raw.encode(), db=db)["rows"])


def test_existing_tvs_number_not_written_as_applied(db):
    raw = b"Designator,Value,Footprint,DNP,LCSC\nTVS1,5V 0.5pF 4A 56W,DFN2510-10L,0,C999999999\n"
    result = bm.scan_basic(raw, db=db, apply_suggested=True)
    row, = csv.DictReader(StringIO(result["csv"]))
    assert row["Suggested_LCSC"] and "G18" in row["Verify_Note"]
    assert row["LCSC"] == "C999999999" and not row["Applied_LCSC"]


def test_single_transistor_requires_consistent_polarity():
    from bomshift.ingest.scan_components import parse_component

    attrs = {"Type": "N-Channel", "Number": "1 P-Channel", "Drain to Source Voltage": "50V"}
    assert parse_component("MOSFETs", attrs, {}) is None
