import base64
import csv
import json
from collections import Counter
from io import StringIO

import pytest

from bomshift import __version__
from bomshift.cli import main
from bomshift.ingest.basic_matcher import scan_basic
from bomshift.ingest.csv_parser import parse_stream
from bomshift.ui.custom import custom_analyze
from test_v2_features import ROOT, CASE1, ui, ui_request

DEMO = ROOT / "examples/real_stm32_scan/bom.csv"


def test_applied_rescan(tmp_path, capsys):
    for name, source, flags in (("a", DEMO, ["--apply-suggested"]), ("b", tmp_path/"a/scan.csv", [])):
        assert main(["scan", "--bom", str(source), "--out", str(tmp_path/name), "--json", *flags]) == 0
        result = json.loads(capsys.readouterr().out)
        assert sum(r["status"] == "CANDIDATE_FOUND" for r in result["rows"]) == (4 if flags else 0)
    assert result["summary"]["already_basic_lines"] == 7
    header = (tmp_path/"b/scan.csv").read_text("utf-8-sig").splitlines()[0].split(",")
    assert len(header) == len(set(header)) and "Applied_LCSC" in header
    raw = b"Designator,Value,Footprint,LCSC,MPN,DNP,Comment2\nR1,10K,0603,C999999,OLD,0,=bad"
    applied = scan_basic(raw, apply_suggested=True)["csv"]
    assert "'=bad" in applied and scan_basic(applied.encode())["rows"][0]["status"] == "ALREADY_BASIC"


def test_messy(tmp_path, capsys):
    path = ROOT/"tests/fixtures/jlc_raw_messy_bom.csv"
    assert main(["scan", "--bom", str(path), "--out", str(tmp_path), "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert "单颗电阻/MLCC" in result["note"]
    rows = result["rows"]
    assert Counter(r["reason_code"] for r in rows) == dict(NO_BASIC_MATCH=2, MANUAL_REVIEW=2, AMBIGUOUS=2,
                                                         UNPARSED_VALUE=2, MISSING_DNP=2)
    assert all(r["value"] in r["verify_note"] for r in rows)
    # 斜杠是合法参数分隔符，只有这颗明确标称的电容能给出参考，仍缺装配声明。
    assert [(r["value"], r["reason_code"]) for r in rows if r["suggested_lcsc"]] == [
        ("100nF/25V", "MISSING_DNP")]
    assert "G22" in rows[7]["verify_note"]
    extra = scan_basic(b"Designator,Value,Footprint,DNP\nR1,10K,0603,0\nR2,10K,0603,1\nC1,1uF 500V,0603,0")
    assert [r["reason_code"] for r in extra["rows"]] == ["OK", "DNP", "NO_BASIC_MATCH"]
    saved = csv.DictReader(StringIO((tmp_path/"scan.csv").read_text("utf-8-sig")))
    assert [r["Reason_Code"] for r in saved] == [r["reason_code"] for r in rows]
    assert scan_basic(b"Designator,Value,Footprint,DNP\nR1,55G,0603,0")["rows"][0]["reason_code"] == "UNPARSED_VALUE"


def test_diagnostics(tmp_path, capsys, ui):
    path = tmp_path/"错.csv"
    path.write_bytes(b"Designator,Value,DNP\nR1,10K,maybe")
    with pytest.raises(SystemExit) as err:
        main(["scan", "--bom", str(path)])
    assert err.value.code == 2
    cli = json.loads(capsys.readouterr().err)
    status, api = ui_request(ui, "/api/scan-basic", dict(name=path.name, format="csv",
                            content_b64=base64.b64encode(path.read_bytes()).decode()))
    assert status == 400
    for item in (cli, api):
        assert item["row"] == 2 and item["column"] == "DNP" and item["file"].endswith(path.name)
        assert item["expected"] and "maybe" in item["error"]


def test_scenario_json(tmp_path, capsys):
    default = scan_basic(DEMO.read_bytes())
    h = default["supply_health"]
    assert h["stock_source"] == "BASIC_REF_DB" and h["as_of"] == h["eval_date"] == "2026-12-26"
    assert h == scan_basic(DEMO.read_bytes(), eval_date=h["as_of"])["supply_health"]
    assert main(["scan", "--bom", str(DEMO), "--market", "shortage", "--boards", "20", "--json",
                 "--eval-date", "2027-02-01", "--notices", str(DEMO.with_name("market_notices_demo.json")),
                 "--out", str(tmp_path)]) == 0
    h = json.loads(capsys.readouterr().out)["supply_health"]
    assert h["age_days"] == 37 and h["boards"] == 20 and h["scenario"] == "shortage" and h["matched_notices"]
    for row in csv.DictReader(StringIO(default["csv"])):
        assert (row["Stock_Source"], row["As_Of"]) == ("BASIC_REF_DB", "2026-12-26")


def test_shared_optimized_csv(tmp_path):
    def snapshot(name):
        return json.loads(CASE1.with_name(name + ".json").read_bytes())

    web = custom_analyze(dict(boards=5, mode="economic", scope="subset",
                         bom=dict(format="csv", base64=base64.b64encode(CASE1.read_bytes()).decode()),
                         catalog=snapshot("catalog_demo_v1"), constraints=snapshot("constraints"),
                         analysis=snapshot("analysis")))["result"]
    assert main(["analyze", "--bom", str(CASE1), "--qty", "5", "--out", str(tmp_path)]) == 0
    batch = json.loads((tmp_path/"report.json").read_bytes())["batches"][0]
    assert batch["recommended_plan"] == web["recommended_plan"] != {}
    assert batch["savings_cny"] == web["savings_cny"] == "60.43"
    for name, cost in web["costs"].items():
        assert batch["totals"][name]["total_cny"] == cost["total_cny"]
    assert (tmp_path/"optimized_bom.csv").read_bytes() == web["optimized_csv"].encode()


def test_gate_handoff(tmp_path):
    path = tmp_path/"scan.csv"
    path.write_bytes(scan_basic(DEMO.read_bytes())["csv"].encode())
    tmp_path = tmp_path/"review"
    assert main(["analyze", "--bom", str(path), "--out", str(tmp_path)]) == 0
    batch = json.loads((tmp_path/"report.json").read_bytes())["batches"][0]
    assert any(d["candidate_lcsc"] == "C14663" for d in batch["decisions"]["用户候选"])
    assert not batch["recommended_plan"] and not batch["totals"]
    original = list(csv.DictReader(StringIO(path.read_text("utf8"))))
    exported = list(csv.DictReader(StringIO((tmp_path/"optimized_bom.csv").read_text("utf8"))))
    assert len(exported) == len(original) == 11
    assert [(r["Designator"], r["LCSC Part #"], r["Value"]) for r in exported] == [
        (r["Designator"], r["LCSC"], r["Value"]) for r in original]
    # 真正的坏行仍须完整保留原始清单。
    bad = path.with_name("bad.csv")
    bad.write_bytes(path.read_bytes().replace(b"LQFP-48", b"TBD"))
    fallback = path.parent/"fallback"
    assert main(["analyze", "--bom", str(bad), "--out", str(fallback)]) == 0
    assert (fallback/"optimized_bom.csv").read_bytes() == bad.read_bytes()
    for column in ("候选料号", "Suggested_LCSC"):
        bom = parse_stream(StringIO(f"位号,值,封装,DNP,{column}\nR1,10K,0603,0,C25804"))
        assert bom.candidates == {2: "C25804"}
    applied = parse_stream(StringIO("位号,值,封装,DNP,Applied_LCSC\nR1,10K,0603,0,C25804"))
    assert applied.parts[0].source_lcsc == "C25804" and not applied.candidates


def test_release_contract():
    readme = (ROOT/"README.md").read_text("utf8")
    assert __version__ == "4.6.0" and __version__ in readme and __version__ in (ROOT/"CHANGELOG.md").read_text("utf8")
    assert all(term in readme for term in ("数据来源与许可", "CDFER/jlcpcb-parts-database", "yaqwsx/jlcparts",
               "as_of", "hashlib.sha256", "6 项手选", "情景推演", "单颗电阻/MLCC", "optimized_bom.csv"))
    ci = (ROOT/".github/workflows/ci.yml").read_text("utf8")
    assert "windows-latest" in ci and "ubuntu-latest" in ci and 'decode("utf-8")' in ci


def test_offline_pages():
    for name in ("index", "workbench"):
        page = (ROOT/f"demo/{name}.html").read_text("utf8")
        assert "/*TOKENS*/" not in page and "/*CONFIG*/null" not in page
    assert "单颗电阻/MLCC" in page and "参考 · " in page and "镜像参考库存" in page
