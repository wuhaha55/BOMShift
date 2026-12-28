"""Offline tests for the reference-only alternative price sources (no network)."""
import csv
import json
import sqlite3
from datetime import datetime, timedelta
from urllib.error import HTTPError

import pytest

from bomshift.ingest import alt_quotes as alt
from bomshift.ingest import price_book as book, quote_fetch as qf
from bomshift.ingest.catalog_importer import parse_catalog
from bomshift.cli import main


def lcsc_html(code="C25804", tiers=((100, "0.0014"), (1000, "0.0011"))):
    record = {"productCode": code, "productModel": "0603WAF1002T5E", "brandNameEn": "UNI-ROYAL",
              "encapStandard": "0603", "stockSz": 12655100, "minBuyNumber": 100,
              "productPriceList": [{"ladder": q, "productPrice": p} for q, p in tiers]}
    data = {"props": {"pageProps": {"webData": record}}}
    return ('<html><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(data) + "</script></html>")


def search_json(code="C25804", prices=None):
    prices = prices if prices is not None else [[100, "0.0014"], [1000, "0.0011"]]
    return json.dumps({"result": {"productList": [
        {"number": code, "mpn": "0603WAF1002T5E", "manufacturer": "UNI-ROYAL", "package": "0603",
         "stock": 5, "price": [[q, p, p] for q, p in prices]},
        {"number": "C999", "mpn": "other", "price": [[1, "9.9"]]}]}}).encode()


def test_lcsc_global_parses_usd_ladder():
    result = alt.lcsc_global("C25804", getter=lambda url: lcsc_html().encode())
    assert result["source"] == "LCSC_GLOBAL_USD" and result["currency"] == "USD"
    assert result["tiers"] == [[100, "0.0014"], [1000, "0.0011"]]
    assert result["stock"] == 12655100 and result["moq"] == 100
    assert result["mpn"] == "0603WAF1002T5E" and result["brand"] == "UNI-ROYAL"
    assert result["price_basis"] == "USD_LADDER_REFERENCE" and result["url"].endswith("C25804.html")


def test_lcsc_global_marks_missing():
    with pytest.raises(ValueError, match="LCSC_GLOBAL_PRODUCT_MISSING"):
        alt.lcsc_global("C1", getter=lambda url: lcsc_html(code="C2").encode())
    with pytest.raises(ValueError, match="LCSC_GLOBAL_PRICE_MISSING"):
        alt.lcsc_global("C25804", getter=lambda url: lcsc_html(tiers=()).encode())


def test_easyeda_search_picks_matching_code():
    result = alt.easyeda_search("C25804", getter=lambda url: search_json())
    assert result["source"] == "EASYEDA_SEARCH_USD" and result["currency"] == "USD"
    assert result["tiers"] == [[100, "0.0014"], [1000, "0.0011"]]
    assert result["brand"] == "UNI-ROYAL" and result["package"] == "0603"


def test_reference_quotes_degrades_per_source():
    calls = []

    def getter(url):
        calls.append(url)
        if "lcsc.com" in url:
            raise OSError("403")
        return search_json()
    result = alt.reference_quotes(["C25804"], getter=getter, delay=0)
    item = result["C25804"]
    assert [s["source"] for s in item["sources"]] == ["EASYEDA_SEARCH_USD"]
    assert item["errors"][0].startswith("LCSC_GLOBAL_USD")


def test_reference_quotes_empty_code():
    assert alt.reference_quotes(["", "  "], getter=lambda url: b"", delay=0) == {}


def test_reference_challenge_stops_only_that_source():
    calls = []

    def get(url):
        calls.append(url)
        if "lcsc.com" in url:
            return "请先登录"
        return search_json("C1" if "keyword=C1&" in url else "C2")

    result = alt.reference_quotes(["C1", "C2"], getter=get, delay=0)
    assert len(calls) == 3
    for item in result.values():
        assert item["errors"] == ["LCSC_GLOBAL_USD:ANTI_BOT_OR_LOGIN_REQUIRED"]
        assert item["sources"][0]["source"] == "EASYEDA_SEARCH_USD"


@pytest.fixture
def offline(tmp_path, monkeypatch):
    monkeypatch.setenv("BOMSHIFT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(qf.time, "sleep", lambda _: None)
    monkeypatch.setattr(alt, "_getter", lambda *_: pytest.fail("network"))
    monkeypatch.setattr(qf, "HttpGetter", lambda *_: pytest.fail("network"))
    return tmp_path / "quotes.csv"


def domestic(url, referer=None):
    if "/api/products/" in url:
        if "/C3/" in url or "/C25804/" in url:
            return b'{}'
        if "/C4/" in url:
            raise HTTPError(url, 404, "missing", {}, None)
        return b'{"result":{"lcsc":{"id":2}}}' if "/C2/" in url else b'{"result":{"lcsc":{"id":1}}}'
    if "item.szlcsc" in url:
        page = {"price": None if "/2.html" in url else "0.0043",
                "webData": {"brandVO": {"brandName": "ABC"},
                            "productRecord": {"productModel": "R10K", "encapsulationModel": "0603"}}}
        return ('<script id="__NEXT_DATA__">' + json.dumps({"props": {"pageProps": page}}) + "</script>").encode()
    if "lcsc.com" in url:
        raise OSError("HTTP_404")
    return search_json("C1") if "keyword=C1&" in url else b"{}"


def test_rendered_and_imported_never_probe(offline, monkeypatch):
    monkeypatch.setattr(alt, "reference_quotes", lambda *a, **kw: pytest.fail("has CNY"))
    book.upsert_part("C5", price_tiers=[[1, "2"]])
    result = qf.fetch_quotes(codes=["C1", "C5"], out=offline, for_run=True, getter=domestic,
                             ladder_getter=lambda *_: {"C1": {"tiers": [[1, "3"]]}})
    assert result["ladder"] == 1 and result["cached"] == ["C5"] and not result["reference_prices"]


def test_legacy_migration_and_independent_writes(offline):
    path = offline.with_suffix(".db")
    with sqlite3.connect(path) as db:
        db.execute("\n".join(line for line in book.SCHEMA.splitlines() if "reference_sources" not in line))
        db.execute("INSERT INTO parts(lcsc,mpn,price_tiers,price_basis,stock,moq) VALUES "
                   """('C1','X','[[1,"2"]]','RENDERED_LADDER',7,3)""")
    db.close()
    data = {"sources": [{"tiers": [[100, "0.0014"]]}], "errors": []}
    for code in ("C1", "C2"):
        book.upsert_reference(code, data, book_path=path)
        row = book.get_part(code, book_path=path)
        assert json.loads(row["reference_sources"]) == data and row["reference_currency"] == "USD"
        assert datetime.fromisoformat(row["reference_fetched_at"]).tzinfo
        values = [row[k] for k in ("mpn", "price_tiers", "price_basis", "stock", "moq")]
        assert values == (["X", [[1, "2"]], "RENDERED_LADDER", 7, 3] if code == "C1" else [None]*5)
    book.upsert_part("C2", book_path=path, mpn="Y")
    assert json.loads(book.get_part("C2", book_path=path)["reference_sources"]) == data


def test_reference_cache_and_shared_pace(offline, monkeypatch):
    now = datetime.now(book.CN)
    waits, calls = [], []
    monkeypatch.setattr(qf.time, "monotonic", lambda: 100)
    monkeypatch.setattr(qf.random, "uniform", lambda *_: .25)

    def get(url, ref):
        calls.append(url)
        return domestic(url, ref)

    def fetch(hours, refresh=False):
        return qf.fetch_quotes(codes=["C1"], out=offline, include_reference=True, getter=get,
                               ladder=False, delay=1.5, sleep=waits.append, refresh=refresh,
                               now=now + timedelta(hours=hours), cache_hours=72)["reference_prices"]

    first = fetch(0)
    assert waits == [1.75]*3 and len(calls) == 4
    assert fetch(24) == first and len(calls) == 4
    assert fetch(25) != first and len(calls) == 6
    fetch(26, True)
    assert len(calls) == 10


@pytest.mark.parametrize("status", [403, 429])
def test_block_stops_batch(offline, status):
    calls = []

    def blocked(url, ref):
        calls.append(url)
        raise HTTPError(url, status, "blocked", {}, None)

    result = qf.fetch_quotes(codes=["C1", "C2"], out=offline, for_run=True, getter=blocked)
    assert len(calls) == 1 and not result["reference_prices"]


def test_run_references_isolated(offline, monkeypatch, capsys):
    bom = offline.with_name("bom.csv")
    bom.write_text("Designator,Value,Footprint,LCSC,DNP,Category\n" + "".join(
        f"R{i},10K 1% 0.1W,0603,C{i},0,resistor\n" for i in range(1, 5)), encoding="utf8")
    args = ["run", "--bom", str(bom), "--no-ladder", "--json", "--out"]

    def run(name, *flags):
        folder = offline.parent / name
        assert main(args + [str(folder), *flags]) == 0
        return json.loads(capsys.readouterr().out)

    with monkeypatch.context() as ctx:
        ctx.setattr(qf, "HttpGetter", lambda _: domestic)
        payload = run("online", "--fetch-quotes")
    folder = offline.parent / "online"
    refs = payload["reference_prices"]
    assert refs["C1"]["sources"][0]["tiers"][0] == [100, "0.0014"]
    assert "HTTP_404" in refs["C1"]["errors"][0]
    for code in ("C2", "C3", "C4"):
        assert refs[code]["currency"] is None and book.get_part(code)["reference_currency"] is None
        assert len(json.loads(book.get_part(code)["reference_sources"])["errors"]) == 2
    assert json.loads((folder / "report.json").read_text("utf8"))["reference_prices"] == refs
    for suffix in ("md", "html"):
        text = (folder / f"report.{suffix}").read_text("utf8")
        for token in ("reference_prices", "USD 100+:0.0014（参考，未换算）", "无人民币价，也无国际站参考价",
                      "PRICE_MISSING", "商品页 ID 未找到", "HTTP_404"):
            assert token in text
    quote = folder / "quotes.csv"
    for row in csv.DictReader(quote.read_text("utf-8-sig").splitlines()):
        assert not row["单价(元)"] and not row["阶梯价"] and row["价格口径"] == book.STATIC
    assert all(not p.price_tiers for p in parse_catalog(quote.read_bytes()).parts)
    assert run("local", "--book-only", "--refresh")["reference_prices"] == refs
    baseline = run("baseline", "--quote", str(quote))
    for key in ("savings_cny", "recommended_plan"):
        assert payload[key] == baseline[key]


def test_only_reference_records(offline, capsys):
    bom = offline.with_name("bom.csv")
    bom.write_text("Designator,Value,Footprint,LCSC,DNP,Category\nR1,10K,0603,C1,0,resistor\n", encoding="utf8")
    book.upsert_reference("C1", {"sources": [], "errors": ["HTTP_429"]},
                          now=datetime.now(book.CN) - timedelta(days=2))
    folder = offline.parent / "report"
    assert main(["run", "--bom", str(bom), "--book-only", "--out", str(folder), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["reference_prices"]["C1"]["currency"] is None
    assert "无人民币价，也无国际站参考价" in (folder / "report.md").read_text("utf8")
