"""Scenario checks use fixed dates and only explicitly synthetic notices."""
import base64
import csv
from io import StringIO
import json

import pytest

from bomshift.cli import main
from bomshift.ingest import basic_matcher as bm
from bomshift.ingest.supply_health import supply_health
from test_v2_features import ROOT, ui, ui_request

DEMO = ROOT / "examples/real_stm32_scan"
BOM = (DEMO / "bom.csv").read_bytes()
NOTICES = json.loads((DEMO / "market_notices_demo.json").read_text("utf8"))
DATE = "2026-12-26"
ROW = dict(designator="R1", status="ALREADY_BASIC", stock=100, manufacturer="A")


def health(rows, **kwargs):
    return supply_health(rows, eval_date=DATE, meta=bm.META, **kwargs)


@pytest.mark.parametrize("market,bounds,partial", [
    ("normal", (1, 5, 20), 14), ("peak", (2, 10, 30), 14), ("shortage", (5, 20, 50), 12)])
def test_stock_thresholds(market, bounds, partial):
    for ratio, points in zip([0, *bounds], [0, partial, 26, 35]):
        h = health([dict(ROW, stock=ratio*10, qty_per_board=2)], market=market)
        assert h["dimensions"]["stock"]["score"] == points
        assert h["row_risks"][0]["coverage"] == ratio
    unknown = health([dict(ROW, stock=None)], market=market)
    assert unknown["dimensions"]["stock"]["score"] == 18
    assert "库存未核实" in unknown["row_risks"][0]["note"]


def test_monotonic_and_dimension_maxima():
    perfect = health([ROW, dict(ROW, designator="R2", manufacturer="B")])
    assert perfect["score"] == 100 and perfect["grade"] == "A"
    assert [v["score"] for v in perfect["dimensions"].values()] == [35, 30, 20, 15]
    rows = [dict(ROW, designator="U1", stock=15, status="MANUAL_REVIEW"),
            dict(ROW, designator="U2", status="DNP", eol=True)]
    results = [health(rows, market=m) for m in ("normal", "peak", "shortage")]
    assert results[0]["score"] > results[1]["score"] > results[2]["score"]
    assert results[-1]["grade"] == "D"
    for key in perfect["dimensions"]:
        scores = [h["dimensions"][key]["score"] for h in results]
        assert scores == sorted(scores, reverse=True)
    assert results[0]["dimensions"]["market"]["score"] == 15
    assert len(results[0]["row_risks"]) == 1
    assert health([dict(rows[0], second_source=True)])["dimensions"]["sources"]["score"] == 10


def test_age_and_lifecycle():
    assert supply_health([ROW], meta=bm.META, eval_date="2027-01-25")["age_days"] == 30
    stale = supply_health([ROW], meta=bm.META, eval_date="2027-01-26")
    assert stale["dimensions"]["market"]["score"] == 12
    assert any("刷新" in s for s in stale["top_warnings"])
    for h in [health([dict(ROW, lifecycle="NRND")]),
              supply_health([ROW], eval_date=DATE, meta=dict(bm.META, EOL=True))]:
        assert h["dimensions"]["market"]["score"] == 7
        assert h["row_risks"][0]["level"] == "bad"


def test_exact_notice_hits_and_csv():
    rows = [dict(ROW, designator="Y10", lcsc="C87340"), dict(ROW, designator="Y1"),
            dict(ROW, designator="U1", matched_lcsc="C8734")]
    h = health(rows, notices=NOTICES)
    assert {tuple(n["designators"]) for n in h["matched_notices"]} == {("Y1",), ("U1",)}
    assert h["dimensions"]["market"]["score"] == 3
    notice = dict(NOTICES[0], title="=1+1", severity="critical")
    result = bm.scan_basic(BOM, notices=[notice], eval_date=DATE)
    assert result["supply_health"]["dimensions"]["market"]["score"] == 0
    records = {r["Designator"]: r for r in csv.DictReader(StringIO(result["csv"]))}
    assert records["Y1"]["Market_Notice"].startswith("'=1+1")
    assert records["Y1"]["Supply_Risk"] == "bad" and records["Y1"]["Stock_Coverage"] == ""
    assert records["R4"]["Supply_Risk"] == "DNP"


def test_json_upload_and_legacy_headers(ui):
    endpoint = "/api/scan-basic"
    data = dict(name="demo.csv", format="csv", content_b64=base64.b64encode(BOM).decode(),
                boards=10, market="peak", notices=NOTICES)
    code, result = ui_request(ui, endpoint, data)
    h = result["supply_health"]
    assert code == 200 and h["boards"] == 10 and h["scenario"] == "peak"
    assert len(h["matched_notices"]) == 2 and len(h["top_warnings"]) <= 3
    headers = {"Content-Type": "application/octet-stream", "X-Format": "csv",
               "X-Boards": "10", "X-Market": "peak"}
    code, result = ui_request(ui, endpoint, BOM, **headers)
    assert code == 200 and result["supply_health"]["score"] == h["score"]+12
    assert ui_request(ui, endpoint, b"{")[0] == 400
    for invalid in [dict(boards=True), dict(boards=0), dict(market="fake"), dict(extra=True),
                    dict(content_b64="!"), dict(notices=NOTICES*33),
                    dict(notices=[dict(NOTICES[0], severity="urgent")]),
                    dict(notices=[dict(NOTICES[0], source_url="javascript:void(0)")])]:
        assert ui_request(ui, endpoint, {**data, **invalid})[0] == 400
    assert ui_request(ui, endpoint, data, Origin="https://example.invalid")[0] == 403


def test_stm32_scenarios_and_cli(tmp_path, monkeypatch):
    monkeypatch.setattr(bm, "CACHE", tmp_path / "no-cache")
    for market, score in [("normal", 77), ("peak", 77), ("shortage", 73)]:
        h = bm.scan_basic(BOM, eval_date=DATE, market=market)["supply_health"]
        assert h["score"] == score and h["grade"] == "B"
        h = bm.scan_basic(BOM, eval_date=DATE, market=market, notices=NOTICES)["supply_health"]
        assert h["score"] == score-12 and h["grade"] == "C"
    assert main(["scan", "--bom", str(DEMO / "bom.csv"), "--boards", "12", "--market", "shortage",
                 "--notices", str(DEMO / "market_notices_demo.json"), "--out", str(tmp_path)]) == 0
    h = json.loads((tmp_path / "scan.json").read_text("utf8"))["supply_health"]
    assert h["boards"] == 12 and h["scenario"] == "shortage" and len(h["matched_notices"]) == 2
