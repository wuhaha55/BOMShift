import csv
import hashlib
from io import BytesIO, StringIO
import json

import pytest

from bomshift.cli import main
from bomshift.ingest import basic_matcher as bm
from bomshift.ingest.price_provider import JLCPCBOfficialProvider, LCSCOfficialProvider
from test_v2_features import ROOT, STAMP, ui, ui_request
from test_v3_features import xlsx

DEMO = ROOT / "examples/real_stm32_scan/bom.csv"
HEADERS = {"Content-Type": "application/octet-stream", "X-Format": "csv"}


def test_snapshot_and_stm32(tmp_path, monkeypatch):
    monkeypatch.setattr(bm, "CACHE", tmp_path / "cache.csv")
    raw = (bm.DATA / "basic_ref_parts.csv").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == bm.META["sha256"]
    assert main(["scan", "--bom", str(DEMO), "--out", str(tmp_path)]) == 0
    result = json.loads((tmp_path / "scan.json").read_text("utf8"))
    assert result["summary"] == dict(populated_lines=10, already_basic_lines=3, already_preferred_lines=1,
                                     replaceable_unique_parts=4, est_feeder_saving_cny=80, manual_review_lines=2)
    rows = {r["designator"]: r for r in result["rows"]}
    assert rows["U1"]["status"] == "ALREADY_PREFERRED" and not rows["U1"]["suggested_lcsc"]
    assert rows["C1"]["status"] == "ALREADY_BASIC" and rows["C1"]["datasheet_url"]
    assert rows["R4"]["status"] == "DNP" and rows["J1"]["status"] == "MANUAL_REVIEW"
    assert rows["C2"]["suggested_lcsc"] == "C14663"
    assert "Applied_LCSC" not in (tmp_path / "scan.csv").read_text("utf-8-sig")


def test_structured_requirements_and_ranking():
    table = StringIO()
    writer = csv.writer(table)
    writer.writerow("lcsc,mfr,package,attributes,stock,datasheet,basic,preferred".split(","))
    cap = {"Capacitance": "100nF", "Voltage Rating": "16V", "Temperature Coefficient": "X7R"}
    res = {"Resistance": "10kΩ", "Power(Watts)": "100mW", "Tolerance": "±1%"}
    for n, pkg, attrs, stock, basic in [
        (1, "0603", cap, 80, 1), (2, "4D03", res, 999, 1),
        (3, "0603", {**res, "Number of Resistors": "4"}, 998, 1),
        (4, "0603", res, 99, 0), (5, "0603", res, 5, 1), (6, "0603", res, 10, 1)
    ]:
        writer.writerow([n, str(n), pkg, json.dumps(attrs), stock, "", basic, 1-basic])
    db = bm.Index(table.getvalue().encode())
    assert sum(map(len, db.passives.values())) == 4
    book = xlsx([["位号", "值", "封装"], ["R1", "10K 1/10W", "0603_1608Metric"],
                 ["R2", "10K 125mW", "R0603"], ["C1", "0.1uF 50V", "C0603"],
                 ["C2", "100nF 16V", "0603"], ["C3", "100nF C0G", "0603"],
                 ["R4", "10K 0.1%", "0603"], ["U1", "10K", "0603"]])
    result = bm.scan_basic(book, xlsx=True, db=db)
    assert [r["suggested_lcsc"] for r in result["rows"]] == ["C6", "", "", "C1", "", "", ""]


def test_export_keeps_locks_and_escapes():
    raw = (b"Designator,Value,Footprint,LCSC,DNP,Protected_Lock,Qty,Comment2\n"
           b'"R1,R2",10K,0603,C999999999,0,0,2,=1\n'
           b"R3,10K,0603,C999999999,1,0,1,+1\nR4,10K,0603,C999999999,0,1,1,@cmd\n")
    result = bm.scan_basic(raw, apply_suggested=True)
    assert result["summary"]["est_feeder_saving_cny"] == 0  # R4 still needs the original feeder
    assert bm.scan_basic(raw.split(b"R4,")[0])["summary"]["est_feeder_saving_cny"] == 20
    rows = list(csv.DictReader(StringIO(result["csv"])))
    assert all(r["Comment2"].startswith("'") and r["Qty"] == "1" for r in rows)
    assert rows[0]["LCSC"] != rows[0]["Applied_LCSC"] == rows[0]["Suggested_LCSC"]
    assert all(r["LCSC"] == r["Applied_LCSC"] and not r["Suggested_LCSC"] for r in rows[2:])


def test_scan_and_paste(ui):
    path = "/api/scan-basic"
    assert ui_request(ui, path, DEMO.read_bytes(), **HEADERS, Origin="https://example.org")[0] == 403
    code, result = ui_request(ui, path, DEMO.read_bytes(), **HEADERS)
    assert code == 200 and result["source"] == "BASIC_REF_DB" and "CANDIDATE_FOUND" in result["csv"]
    raw = b'LCSC\tMPN\tBrand\tPrice\tMOQ\tMPQ\tStock\nC95001\tDEMO-001\t"Demo,Semi"\t1.00\t10\t10\t50000\n'
    code, data = ui_request(ui, "/api/import", raw, **{**HEADERS, "X-Format": "tsv", "X-Captured-At": STAMP})
    assert code == 200 and '"Demo,Semi"' in data["converted_csv"]
    assert data["catalog"]["parts"][0]["lcsc"] == "C95001"


@pytest.mark.parametrize("provider", [JLCPCBOfficialProvider, LCSCOfficialProvider])
def test_official_fail_closed(provider, monkeypatch):
    for key in provider.credentials:
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(RuntimeError, match="基础库扫雷"):
        provider().snapshot()


def test_sync_atomic(tmp_path, monkeypatch):
    target = tmp_path / "cache.csv"
    raw = (bm.DATA / "basic_ref_parts.csv").read_bytes()
    class Fake:
        def open(self, url, timeout):
            return BytesIO(raw)
    monkeypatch.setattr(bm, "build_opener", lambda *_: Fake())
    with pytest.raises(ValueError):
        bm.sync("https://example.org/store", target)
    bm.sync(out=target, sha256=bm.META["sha256"])
    with pytest.raises(ValueError):
        bm.sync(out=target, sha256="0"*64)
    assert target.read_bytes() == raw
