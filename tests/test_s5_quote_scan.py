"""镜像身份配合合成报价，不将测试价当作实时价格。"""
import csv
from datetime import datetime
from decimal import Decimal
import json

import pytest

from bomshift.cli import main
from bomshift.ingest import basic_matcher as bm
from bomshift.report.analysis import Project
from test_v2_features import CASE1, CASE2, ROOT

BOARD = ROOT/"tests/fixtures/full_lcsc_board"
BOM, QUOTE = BOARD/"bom.csv", BOARD/"quotes.csv"


def invoke(command, out, quote, capsys, bom=BOM):
    args = [command, "--bom", str(bom), "--boards", "5", "--out", str(out), "--json"]
    if quote:
        args.extend(["--quote", str(quote)])
    assert main(args) == 0
    return json.loads(capsys.readouterr().out)


def test_union(tmp_path, capsys):
    before = invoke("scan", tmp_path/"bare", None, capsys)
    result = invoke("scan", tmp_path/"csv", QUOTE, capsys)
    assert result["source"] == "BASIC_REF_DB+DEMO_SYNTHETIC"
    rows = {r["designator"]: r for r in result["rows"]}
    assert rows["C1"]["suggested_lcsc"] == "C12891"
    for ref in ("J1", "Y1", "U1"):
        r = rows[ref]
        assert r["match_scope"] == "manual" and not r["suggested_lcsc"]
        assert r["data_source"] == "DEMO_SYNTHETIC" and r["stock"] == 20000
        assert r["lifecycle"] == "ACTIVE" and r["datasheet_url"]
        assert r["library_tier"] == ("extended" if ref == "J1" else "basic")
    assert rows["J1"]["status"] == rows["J1"]["reason_code"] == "MANUAL_REVIEW"
    assert rows["U1"]["status"] == rows["Y1"]["status"] == "ALREADY_BASIC"
    assert main(["import-catalog", "--input", str(QUOTE), "--out", str(tmp_path/"import")]) == 0
    capsys.readouterr()
    assert invoke("scan", tmp_path/"json", tmp_path/"import/catalog.json", capsys) == result
    assert invoke("scan", tmp_path/"after", None, capsys) == before
    assert "C990001001" not in bm.index().codes


@pytest.mark.parametrize("old,new", [("CL31A226KPHNNNE", "OTHER"), ("Samsung Electro Mechanics", "Other"),
                                    ("mlcc_cap", "connector"), ("1206", "0805"), (",10V", ",16V")])
def test_conflict(tmp_path, capsys, old, new):
    bad = tmp_path/"bad.csv"
    bad.write_text(QUOTE.read_text("utf8").replace(old, new, 1), encoding="utf8")
    with pytest.raises(SystemExit) as err:
        invoke("scan", tmp_path/"result", bad, capsys)
    assert err.value.code and "C5672" in json.loads(capsys.readouterr().err)["error"]


@pytest.mark.parametrize("fmt", ["csv", "json"])
def test_complete_board(tmp_path, capsys, monkeypatch, fmt):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, tzinfo=tz)
    monkeypatch.setattr("bomshift.report.analysis.datetime", Clock)
    quote = QUOTE
    if fmt == "json":
        assert main(["import-catalog", "--input", str(QUOTE), "--out", str(tmp_path/"import")]) == 0
        capsys.readouterr()
        quote = tmp_path/"import/catalog.json"
    out = tmp_path/"result"
    result = invoke("run", out, quote, capsys)
    assert result["recommended_plan"] == {"C1": "C12891"}
    assert Decimal(result["savings_cny"]) > 0 and not result["first_assignments"]
    snap = json.loads((out/"scan/catalog.json").read_bytes())
    assert snap["source_type"] == "BASIC_REF_DB"
    assert all(not p["price_tiers"] and p["stock"] is None and p["lcsc"] != "C990001001" for p in snap["parts"])
    with (out/"optimized_bom.csv").open(encoding="utf8") as stream:
        rows = {r["Designator"]: r for r in csv.DictReader(stream)}
    assert len(rows) == 7 and rows["C1"]["LCSC Part #"] == rows["C1"]["Applied_LCSC"] == "C12891"
    assert rows["C1"]["Assignment_Mode"] == "REPLACE"
    assert all(not r["Applied_LCSC"] for ref, r in rows.items() if ref != "C1")


def test_baselines():
    assert Project(CASE1).analyze()["frontier"]["strict_switches"] == [581]
    counts = Project(CASE2).analyze()["batches"][0]["verdict_counts"]
    assert counts["REJECTED"] == 4 and counts["INSUFFICIENT_EVIDENCE"] == 1


def test_manual_quote_only_and_unknown_stock(tmp_path, capsys):
    bom, quote = tmp_path/"parts.csv", tmp_path/"quote.csv"
    for dst, src in ((bom, BOM), (quote, QUOTE)):
        text = src.read_text("utf8").replace("C6186", "C990001002").replace("C12674", "C990001003")
        dst.write_text(text.replace("20000,1,1,basic", ",1,1,basic"), encoding="utf8")
    result = invoke("scan", tmp_path/"out", quote, capsys, bom)
    for ref in ("U1", "Y1"):
        row = next(r for r in result["rows"] if r["designator"] == ref)
        assert row["match_scope"] == "manual" and row["status"] == row["reason_code"] == "MANUAL_REVIEW"
        assert row["library_tier"] == "basic" and row["datasheet_url"] and row["lifecycle"] == "ACTIVE"
        assert row["stock"] is None and not row["suggested_lcsc"]
        risk = next(r for r in result["supply_health"]["row_risks"] if r["designator"] == ref)
        assert risk["coverage"] is None


def test_captured_at_xlsx(tmp_path, capsys):
    from test_v3_features import xlsx

    book = tmp_path/"quote.xlsx"
    stamp = "2026-12-26T10:00:00+08:00"
    book.write_bytes(xlsx(csv.reader(QUOTE.read_text("utf8").replace(stamp, "").splitlines())))
    args = ["scan", "--bom", str(BOM), "--captured-at", stamp, "--out", str(tmp_path/"out"), "--json"]
    for options in ([], ["--quote", str(tmp_path/"catalog.json")]):
        with pytest.raises(SystemExit) as err:
            main(args + options)
        assert err.value.code and "--captured-at" in json.loads(capsys.readouterr().err)["error"]
    assert main(args + ["--quote", str(book)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result == invoke("scan", tmp_path/"csv", QUOTE, capsys)


def test_extended_source_rating(tmp_path, capsys):
    # 原件的报价规格优先于省略耐压的简写，不能建议 25V 料替换 50V。
    bom, quote = tmp_path/"parts.csv", tmp_path/"quote.csv"
    for dst, src in ((bom, BOM), (quote, QUOTE)):
        text = src.read_text("utf8").replace("C5672", "C990001004").replace("CL31A226KPHNNNE", "DEMO-50V")
        dst.write_text(text.replace("22uF 10V", "22uF").replace(",10V", ",50V"), encoding="utf8")
    row = next(r for r in invoke("scan", tmp_path/"out", quote, capsys, bom)["rows"] if r["designator"] == "C1")
    assert row["reason_code"] == "NO_BASIC_MATCH" and not row["suggested_lcsc"]
