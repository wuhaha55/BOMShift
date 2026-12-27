"""Offline tests for the optional public-page quote fetcher (no network)."""
import csv
import json
import re
from decimal import Decimal
from io import StringIO
from pathlib import Path

from bomshift.cli import main
from bomshift.ingest import quote_fetch as qf
from bomshift.ingest.catalog_importer import parse_catalog

ROOT = Path(__file__).resolve().parents[1]
BOM = "Designator,Value,Footprint,LCSC,DNP,Category\nR1,10K 1% 0.1W,0603,C1,0,resistor\n"
NOW = qf.datetime(2026, 12, 27, 23, 0, tzinfo=qf.CN)


def page(price=0.0043, name="厚膜电阻 10kΩ ±1% 100mW"):
    data = {"props": {"pageProps": {"price": price, "webData": {
        "productRecord": {"productModel": "0603WAF1002T5E", "encapsulationModel": "0603",
                          "stockNumber": 12654929, "minBuyNumber": 1, "productMinEncapsulationNumber": 5000,
                          "smtLabel": "SMT基础库", "productName": name,
                          "pdfFileDetailVO": {"fileUrl": "/upload/a.pdf"}},
        "brandVO": {"brandName": "UNI-ROYAL(厚声)"}, "currentCatalog": {"catalogName": "贴片电阻"},
        "paramList": [{"parameterName": "阻值", "parameterDetailValue": "10kΩ"},
                      {"parameterName": "精度", "parameterDetailValue": "±1%"}]}}}}
    return ('<html><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(data, ensure_ascii=False) + "</script></html>")


def getter(codes=None, price=0.0043):
    codes = codes or {"C1": 26547}
    by_pid = {str(v): k for k, v in codes.items()}
    calls = []

    def get(url, referer=None):
        calls.append(url)
        if "/api/products/" in url:
            code = re.search(r"/products/(C\d+)/", url).group(1)
            if code not in codes:
                raise OSError("missing")
            return json.dumps({"result": {"lcsc": {"id": codes[code]}}}).encode()
        if "item.szlcsc.com" in url:
            pid = re.search(r"/(\d+)\.html", url).group(1)
            return page(price).encode()
        return b"<html></html>"
    return get, calls


def bom(tmp_path, text=BOM):
    path = tmp_path / "bom.csv"
    path.write_text(text, encoding="utf-8")
    return path


def run_fetch(tmp_path, **kw):
    get, calls = getter(**{k: v for k, v in kw.items() if k in ("codes", "price")})
    out = tmp_path / "quotes.csv"
    summary = qf.fetch_quotes(bom(tmp_path), out=out, delay=0, cache_hours=0, getter=get,
                              sleep=lambda s: None, now=NOW, cache_path=tmp_path / "cache.json",
                              **{k: v for k, v in kw.items() if k not in ("codes", "price")})
    return summary, out, calls


def test_parse_and_write(tmp_path):
    summary, out, _ = run_fetch(tmp_path)
    assert summary["ok"] == 1 and summary["requested"] == ["C1"] and not summary["failed"]
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
    rows = list(csv.DictReader(StringIO(out.read_text(encoding="utf-8-sig"))))
    assert list(rows[0]) == qf.COLUMNS
    row = rows[0]
    assert row["商品编号"] == "C1" and row["型号"] == "0603WAF1002T5E"
    assert row["品牌"] == "UNI-ROYAL(厚声)" and row["封装"] == "0603" and row["分类"] == "resistor"
    assert row["单价(元)"] == "0.0043" and row["币种"] == "CNY" and row["库存"] == "12654929"
    assert row["库类型"] == "基础库" and row["最小起订量"] == "1" and row["整盘"] == "5000"
    assert row["数据手册"] == "https://atta.szlcsc.com/upload/a.pdf"
    assert "阻值=10kΩ" in row["规格参数"] and row["采集时间"] == NOW.isoformat()


def test_import_catalog_reads_output(tmp_path):
    _, out, _ = run_fetch(tmp_path)
    snapshot = parse_catalog(out.read_bytes())
    part = snapshot.parts[0]
    assert part.lcsc == "C1" and part.library_tier == "basic" and part.stock == 12654929
    assert part.price_tiers[0].unit_price == Decimal("0.0043")
    assert part.category == "resistor"
    assert part.specs.value_base == Decimal("10000")


def test_cache_and_refresh(tmp_path):
    get, calls = getter()
    path = bom(tmp_path)
    out = tmp_path / "quotes.csv"
    kwargs = dict(delay=0, getter=get, sleep=lambda s: None, now=NOW, cache_path=tmp_path / "cache.json")
    first = qf.fetch_quotes(path, out=out, cache_hours=24, **kwargs)
    n = len(calls)
    second = qf.fetch_quotes(path, out=out, cache_hours=24, **kwargs)
    assert len(calls) == n and second["ok"] == 1 and second["cached"] == ["C1"]
    assert first["captured_at"] == second["captured_at"]
    qf.fetch_quotes(path, out=out, cache_hours=24, refresh=True, **kwargs)
    assert len(calls) > n


def test_retry_then_success(tmp_path):
    get, calls = getter()
    state = {"n": 0}

    def flaky(url, referer=None):
        if "/api/products/" in url:
            state["n"] += 1
            if state["n"] < 3:
                raise OSError("403")
        return get(url, referer)

    waits = []
    summary = qf.fetch_quotes(bom(tmp_path), out=tmp_path / "q.csv", delay=0, cache_hours=0, getter=flaky,
                              sleep=waits.append, now=NOW, cache_path=tmp_path / "c.json")
    assert summary["ok"] == 1 and len(waits) >= 2


def test_all_failed_returns_two(tmp_path, monkeypatch, capsys):
    def broken(url, referer=None):
        raise OSError("403")
    monkeypatch.setattr(qf, "HttpGetter", lambda timeout: broken)
    monkeypatch.setattr(qf.time, "sleep", lambda seconds: None)
    path = bom(tmp_path)
    code = main(["fetch-quotes", "--bom", str(path), "--out", str(tmp_path / "q.csv"), "--delay", "0", "--cache-hours", "0"])
    assert code == 2
    summary = json.loads(capsys.readouterr().out)
    assert summary["failed"] == ["C1"] and summary["ok"] == 0


def test_include_candidates(tmp_path):
    fixture = ROOT / "examples/real_stm32_scan/bom.csv"
    text = fixture.read_text(encoding="utf-8")
    codes = {m: 1000 + i for i, m in enumerate(sorted(set(re.findall(r"C\d+", text))))}
    for code in ("C25804", "C17673", "C14663", "C28323"):
        codes.setdefault(code, 2000 + len(codes))
    get, _ = getter(codes)
    summary = qf.fetch_quotes(fixture, out=tmp_path / "quotes.csv", include_candidates=True, boards=5, delay=0,
                              cache_hours=0, getter=get, sleep=lambda s: None, now=NOW,
                              cache_path=tmp_path / "cache.json")
    assert {"C25804", "C17673", "C14663", "C28323"} <= set(summary["requested"])
    assert summary["ok"] == len(summary["requested"])


def test_now_parses():
    assert qf.now_cn().endswith("+08:00")


def test_codes_without_bom(tmp_path):
    get, calls = getter()
    summary = qf.fetch_quotes(None, out=tmp_path / "q.csv", codes=["C1"], delay=0, cache_hours=0, getter=get,
                              sleep=lambda s: None, now=NOW, cache_path=tmp_path / "c.json")
    assert summary["requested"] == ["C1"] and summary["ok"] == 1
    row = list(csv.DictReader(StringIO((tmp_path / "q.csv").read_text(encoding="utf-8-sig"))))[0]
    assert row["分类"] == "resistor" and row["阶梯价"] == ""


def test_search_lookup(tmp_path):
    get, calls = getter()
    def search_get(url, referer=None):
        if "/api/eda/product/search" in url:
            calls.append(url)
            return json.dumps({"result": {"productList": [{"number": "C1"}]}}).encode()
        return get(url, referer)
    summary = qf.fetch_quotes(None, out=tmp_path / "q.csv", search="10k 0603", delay=0, cache_hours=0,
                              getter=search_get, sleep=lambda s: None, now=NOW, cache_path=tmp_path / "c.json")
    assert summary["requested"] == ["C1"] and any("product/search" in u for u in calls)


def test_ladder_mode(tmp_path):
    get, _ = getter()
    ladder = lambda codes, ids: {"C1": {"tiers": [[100, "0.0083"], [1000, "0.0063"]], "moq": 100, "stock": 123}}
    summary = qf.fetch_quotes(bom(tmp_path), out=tmp_path / "q.csv", delay=0, cache_hours=0, getter=get,
                              sleep=lambda s: None, now=NOW, cache_path=tmp_path / "c.json",
                              ladder=True, ladder_getter=ladder)
    assert summary["ladder"] == 1
    row = list(csv.DictReader(StringIO((tmp_path / "q.csv").read_text(encoding="utf-8-sig"))))[0]
    assert row["单价(元)"] == "" and row["阶梯价"] == "100+:0.0083;1000+:0.0063"
    assert row["最小起订量"] == "100" and row["库存"] == "123"
    part = parse_catalog((tmp_path / "q.csv").read_bytes()).parts[0]
    assert [(t.min_qty, str(t.unit_price)) for t in part.price_tiers] == [(100, "0.0083"), (1000, "0.0063")]
