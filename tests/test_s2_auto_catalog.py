"""真实镜像身份。报价、板级核验和物理证据均为测试输入，非实测或实时数据。"""
import csv
from datetime import datetime
import json

import pytest

from bomshift.cli import main
from bomshift.ingest.basic_matcher import DATA
from bomshift.schemas import CatalogSnapshot


@pytest.fixture
def run(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, tzinfo=tz)

    monkeypatch.setattr("bomshift.report.analysis.datetime", Clock)
    bom = tmp_path/"bom.csv"
    bom.write_text("Designator,Value,Footprint,DNP,LCSC,候选料号,orientation_verified,bottom_copper_verified,high_capacitance\n"
                   "C1,100nF,0805,0,C49678,C28233,1,1,0\n"
                   "C2,100nF,0805,0,C28233,C49678,1,1,0\n"
                   "C3,100nF,0805,0,C49678,C28233,1,1,1\n", encoding="utf8")
    a = tmp_path/"a"
    assert main(["scan", "--bom", str(bom), "--out", str(a)]) == 0

    def review(name, quote=False):
        b = tmp_path/name
        args = ["analyze", "--bom", str(a/"scan.csv"), "--qty", "100", "--out", str(b)]
        if quote:
            path = tmp_path/"quote.csv"
            with (DATA/"basic_ref_parts.csv").open(encoding="utf-8-sig") as stream:
                rows = {"C"+r["lcsc"]: r for r in csv.DictReader(stream)}
            with path.open("w", encoding="utf8", newline="") as stream:
                w = csv.writer(stream)
                w.writerow("LCSC MPN Brand Price Currency Stock MOQ MPQ Library Lifecycle captured_at source_type pad_length_mm pad_width_mm pad_pitch_mm tape_length_mm tape_rotation_deg temp_min_c temp_max_c".split())
                for code, price in (("C49678", "0.20"), ("C28233", "0.10")):
                    r = rows[code]
                    w.writerow([code, r["mfr"], r["manufacturer"], price, "CNY", 50000, 1, 1, "basic",
                                "ACTIVE", "2026-12-26T12:00:00Z", "DEMO_SYNTHETIC",
                                "0.9", "1", "1.6", 200, 0, -55, 85])
            args.extend(["--quote", str(path)])
        assert main(args) == 0
        return json.loads((b/"report.json").read_bytes())["batches"][0]
    return review


def test_mirror_only(run, tmp_path):
    snap = CatalogSnapshot.model_validate_json((tmp_path/"a/catalog.json").read_bytes())
    assert snap.captured_at.isoformat() == "2026-12-26T05:55:37+00:00"
    assert snap.source_type == "BASIC_REF_DB"
    for p in snap.parts:
        assert p.pin_count == 2 and p.specs.dielectric == "X7R"
        assert all(getattr(p, k) is None for k in ("stock", "price_tiers", "moq", "mpq", "pads",
                   "tape_rotation_deg", "tape_length_mm", "eol_status"))
    batch = run("bare")
    assert not batch["recommended_plan"]
    d = batch["decisions"]["用户候选"][0]
    assert "G14" in d["insufficient_gates"] and "candidate.stock" in d["missing_fields"]


def test_quote_handoff(run, tmp_path):
    batch = run("priced", True)
    ds = {d["designator"]: d for d in batch["decisions"]["用户候选"]}
    print(batch["recommended_plan"], batch["savings_cny"], batch["evidence"][0]["verdict"],
          ds["C2"]["rejected_gates"], ds["C3"]["missing_fields"])
    assert batch["recommended_plan"] == {"C1": "C28233"} and batch["savings_cny"] == "10.00"
    assert "G01" in ds["C2"]["rejected_gates"]
    assert ds["C3"]["verdict"] == "INSUFFICIENT_EVIDENCE"
    assert "candidate.dc_bias_retention_pct" in ds["C3"]["missing_fields"]
    assert batch["evidence"][0]["verdict"] == "APPROVED_CANDIDATE"
    notes = (tmp_path/"priced/missing_evidence_checklist.md").read_text("utf8")
    assert "C3：" in notes and "C1：cost_or_risk_benefit" not in notes
    with (tmp_path/"priced/optimized_bom.csv").open(encoding="utf8") as stream:
        assert [r["LCSC Part #"] for r in csv.DictReader(stream)] == ["C28233","C28233","C49678"]


def test_real_resistor(tmp_path):
    bom = tmp_path/"bom.csv"
    bom.write_bytes(b"Designator,Value,Footprint,DNP,LCSC\nR1,10K,0603,0,\n")
    assert main(["scan", "--bom", str(bom), "--out", str(tmp_path)]) == 0
    p, = CatalogSnapshot.model_validate_json((tmp_path/"catalog.json").read_bytes()).parts
    assert p.lcsc == "C25804" and p.specs.value_base == 10000
    assert p.specs.power_rating_w * 10 == 1 and p.specs.tempco_ppm == 100
    assert (p.specs.voltage_rating_v, p.specs.temp_min_c, p.specs.temp_max_c) == (75, -55, 155)
