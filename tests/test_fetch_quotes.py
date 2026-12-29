"""Offline tests for the optional public-page quote fetcher (no network)."""
import asyncio
import json
import re
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from urllib.error import HTTPError

import pytest

from bomshift.cli import main
from bomshift.ingest import quote_fetch as qf
from bomshift.ingest.catalog_importer import parse_catalog
from quote_helpers import product_id_response, product_page, read_csv

REAL_BROWSER_LADDERS = qf.browser_ladders

ROOT = Path(__file__).resolve().parents[1]
BOM = "Designator,Value,Footprint,LCSC,DNP,Category\nR1,10K 1% 0.1W,0603,C1,0,resistor\n"
NOW = qf.datetime(2026, 12, 27, 23, 0, tzinfo=qf.CN)


@pytest.fixture(autouse=True)
def offline(offline_quotes, monkeypatch, tmp_path):
    monkeypatch.setattr(qf, "_CACHE", tmp_path / "offline.json")
    monkeypatch.setattr(qf, "browser_ladders", AsyncMock(side_effect=ValueError("PLAYWRIGHT_UNAVAILABLE")))


def page(price=0.0043, name="厚膜电阻 10kΩ ±1% 100mW", limit_moq="100"):
    record = {"productModel": "0603WAF1002T5E", "encapsulationModel": "0603",
              "stockNumber": 12654929, "minBuyNumber": 1, "productMinEncapsulationNumber": 5000,
              "smtLabel": "SMT基础库", "productName": name, "pdfFileDetailVO": {"fileUrl": "/upload/a.pdf"}}
    return product_page(record, "UNI-ROYAL(厚声)", price=price, full_html=True, limitNumberEncapPrice=limit_moq,
                        currentCatalog={"catalogName": "贴片电阻"},
                        paramList=[{"parameterName": "阻值", "parameterDetailValue": "10kΩ"},
                                   {"parameterName": "精度", "parameterDetailValue": "±1%"}])


def getter(codes=None, price=0.0043):
    codes = codes or {"C1": 26547}
    calls = []

    def get(url, referer=None):
        calls.append(url)
        if "/api/products/" in url:
            code = re.search(r"/products/(C\d+)/", url).group(1)
            if code not in codes:
                raise OSError("missing")
            return product_id_response(codes[code])
        if "item.szlcsc.com" in url:
            assert re.search(r"/\d+\.html", url)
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
    rows = read_csv(out)
    assert list(rows[0]) == qf.COLUMNS
    row = rows[0]
    assert row["商品编号"] == "C1" and row["型号"] == "0603WAF1002T5E"
    assert row["品牌"] == "UNI-ROYAL(厚声)" and row["封装"] == "0603" and row["分类"] == "resistor"
    assert row["单价(元)"] == "" and row["阶梯价"] == "" and row["价格口径"] == "LAST_TIER_STATIC_FALLBACK"
    assert row["展示末档参考(非起订)"] == "0.0043" and row["币种"] == "CNY" and row["库存"] == "12654929"
    assert row["库类型"] == "基础库" and row["最小起订量"] == "100" and row["整盘"] == "5000"
    assert row["数据手册"] == "https://atta.szlcsc.com/upload/a.pdf"
    assert "阻值=10kΩ" in row["规格参数"] and row["采集时间"] == NOW.isoformat()


def test_import_catalog_reads_output(tmp_path):
    _, out, _ = run_fetch(tmp_path)
    snapshot = parse_catalog(out.read_bytes())
    part = snapshot.parts[0]
    assert part.lcsc == "C1" and part.library_tier == "basic" and part.stock == 12654929
    # 静态回退的末档展示价不得被当作单一报价进入 TCO。
    assert part.price_tiers is None and part.moq == 100
    assert part.category == "resistor"
    assert part.specs.value_base == Decimal("10000")


@pytest.mark.parametrize("limit_moq,expected", [("100", 100), (50, 50), ("", None), (None, None), (0, None)])
def test_static_moq_uses_limit_number_encap_price(limit_moq, expected):
    assert qf.parse_item(page(limit_moq=limit_moq))["moq"] == expected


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
                raise OSError("connection reset")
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
    assert summary["failed"] == [{"code": "C1", "reason": "HTTP_403"}] and summary["ok"] == 0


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
    row = read_csv(tmp_path / "q.csv")[0]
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
    row = read_csv(tmp_path / "q.csv")[0]
    assert row["单价(元)"] == "" and row["阶梯价"] == "100+:0.0083;1000+:0.0063"
    assert row["价格口径"] == "RENDERED_LADDER" and row["展示末档参考(非起订)"] == ""
    assert row["最小起订量"] == "100" and row["库存"] == "123"
    part = parse_catalog((tmp_path / "q.csv").read_bytes()).parts[0]
    assert [(t.min_qty, str(t.unit_price)) for t in part.price_tiers] == [(100, "0.0083"), (1000, "0.0063")]

def test_auto_fallback_and_force(tmp_path, capsys):
    result, _, _ = run_fetch(tmp_path)
    assert result["ladder_mode"] == "auto"
    assert result["price_basis"] == "LAST_TIER_STATIC_FALLBACK"
    assert "PLAYWRIGHT_UNAVAILABLE" in result["warnings"]["C1"]
    assert "仅最后一档展示价，非起订价" in capsys.readouterr().err
    qf.browser_ladders.side_effect = RuntimeError("Edge failed")
    assert "Edge failed" in run_fetch(tmp_path)[0]["warnings"]["C1"]
    with pytest.raises(ValueError, match="Edge"):
        run_fetch(tmp_path, ladder=True)


def test_no_ladder(tmp_path, monkeypatch):
    monkeypatch.setattr(qf, "HttpGetter", lambda timeout: getter()[0])
    monkeypatch.setattr(qf.time, "sleep", lambda _: None)
    assert main(["fetch-quotes", "--codes", "C1", "--out", str(tmp_path / "q.csv"), "--no-ladder"]) == 0
    qf.browser_ladders.assert_not_called()


@pytest.mark.parametrize("total,expected", [(0, 0), (42, 42), (-1, 12654929), ("bad", 12654929), (None, 12654929)])
def test_total_stock(total, expected):
    html = page().replace('"webData": {', '"webData": {"totalStockNumber": ' + json.dumps(total) + ',')
    assert qf.parse_item(html)["stock"] == expected
    assert qf.parse_item(page().replace("12654929", "null"))["stock"] is None
    assert qf.parse_ladder({"stock": 0})["stock"] == 0


@pytest.mark.parametrize("body,reason", [(None, "HTTP_403"), ("请输入验证码", "ANTI_BOT_OR_LOGIN_REQUIRED"),
                                         ("请先登录", "ANTI_BOT_OR_LOGIN_REQUIRED")])
def test_stop_batch(tmp_path, body, reason, monkeypatch):
    call = Mock(side_effect=HTTPError("url", 403, "", {}, None) if body is None else None,
                return_value=(body or "").encode())
    factory = Mock(return_value=call)
    monkeypatch.setattr(qf, "HttpGetter", factory)
    src = tmp_path / "src.csv"
    result = qf.fetch_quotes(codes=["C1", "C2"], out=tmp_path / "q.csv", sources=src,
                             sleep=lambda _: pytest.fail("retry"))
    assert factory.call_count == call.call_count == 1
    assert result["failed"][0] == {"code": "C1", "reason": reason}
    assert read_csv(src)[0]["error"] == reason
    qf.browser_ladders.assert_not_called()


@pytest.mark.parametrize("headers,wait", [({"Retry-After": "7"}, 7), ({"Retry-After": "90"}, 60), ({}, 2)])
def test_429(headers, wait, monkeypatch):
    monkeypatch.setattr(qf.random, "uniform", lambda a, b: 0)
    call = Mock(side_effect=[HTTPError("url", 429, "", headers, None), b"ok"])
    waits = []
    assert qf._request(call, "url", None, qf.Pace(0), waits.append) == b"ok"
    assert waits == [wait]


def test_cache_resume_and_ladder_overwrite(tmp_path):
    cache = tmp_path / "cache.json"
    get, calls = getter({"C1": 1, "C2": 2})
    opts = dict(out=tmp_path / "q.csv", delay=0, now=NOW, cache_path=cache)

    def interrupt(url, ref):
        if "C2" in url:
            raise KeyboardInterrupt
        return get(url, ref)

    with pytest.raises(KeyboardInterrupt):
        qf.fetch_quotes(codes=["C1", "C2"], getter=interrupt, **opts)
    assert list(json.loads(cache.read_text("utf8"))) == ["C1"]
    render = Mock(return_value={"C1": {"tiers": [[1, "0.01"]], "stock": 0}})
    opts.update(getter=get, ladder_getter=render, codes=["C1"])
    n = len(calls)
    for _ in range(2):
        result = qf.fetch_quotes(**opts)
        assert result["cached"] == ["C1"] and result["price_basis"] == "RENDERED_LADDER"
    assert len(calls) == n and render.call_count == 1
    assert read_csv(opts["out"])[0]["库存"] == "0"
    render.return_value = {"C1": {"tiers": [[1, "0.02"]]}}
    assert qf.fetch_quotes(refresh=True, **opts)["cached"] == []
    assert json.loads(cache.read_text("utf8"))["C1"]["ladder"] == render.return_value["C1"]
    assert qf.fetch_quotes(ladder=False, **opts)["ladder"] == 0


def test_browser_waits_and_concurrency():
    context = AsyncMock()
    pages, results = [], []
    active = peak = 0

    async def close():
        nonlocal active
        active -= 1

    async def new_page():
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        page = AsyncMock(url="url")
        pages.append(page)
        page.goto.return_value = Mock(status=200)
        page.inner_text.return_value = "现货：0"
        page.evaluate.return_value = {"rows": [[1, "￥0.1"]], "stock": "0"}
        page.close.side_effect = close
        return page

    context.new_page.side_effect = new_page
    asyncio.run(qf._render(context, dict(C1=1, C2=2, C3=3), qf.Pace(0), 30, lambda *a: results.append(a)))
    assert peak == 2 and len(results) == 3 and active == 0
    for page in pages:
        page.wait_for_selector.assert_awaited_once_with('[data-anchor-id="gm"]', timeout=20000)
        assert r"/^\d+\+$/" in page.wait_for_function.await_args.args[0]
        page.wait_for_timeout.assert_not_called()


@pytest.mark.parametrize("status,body", [(403, ""), (200, "验证码")])
def test_browser_block(status, body):
    page = AsyncMock(url="url")
    page.inner_text.return_value = body
    goto = AsyncMock(return_value=Mock(status=status))
    with pytest.raises(qf.Blocked):
        asyncio.run(qf._read_page(page, "url", 100, goto))
    goto.assert_awaited_once()
    page.wait_for_selector.assert_not_called()


def test_run_fetch_and_explicit_priority(tmp_path, monkeypatch, capsys):
    _, quote, _ = run_fetch(tmp_path)
    out = tmp_path / "report"
    args = ["run", "--bom", str(tmp_path / "bom.csv"), "--fetch-quotes", "--boards", "7", "--out"]

    def fake(path, **kw):
        assert kw["boards"] == 7 and kw["include_candidates"] and kw["ladder"] == "auto"
        assert kw["out"] == out / "quotes.csv" and kw["sources"] == out / "fetch-sources.csv"
        kw["out"].write_bytes(quote.read_bytes())
        kw["sources"].write_text("lcsc,error")
        return dict(ok=1, failed=[dict(code="C2", reason="HTTP_403")],
                    price_basis="LAST_TIER_STATIC_FALLBACK", warnings={"C1": "LADDER_TIMEOUT"})

    fetch = Mock(side_effect=fake)
    monkeypatch.setattr(qf, "fetch_quotes", fetch)
    assert main(args + [str(out), "--json"]) == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["price_basis"] == "LAST_TIER_STATIC_FALLBACK"
    assert payload["warnings"] == {"C1": "LADDER_TIMEOUT"}
    assert "HTTP_403" in captured.err
    assert "LAST_TIER_STATIC_FALLBACK" in (out / "report.md").read_text("utf8")
    assert "LADDER_TIMEOUT" in (out / "report.html").read_text("utf8")
    with pytest.raises(SystemExit):
        main(args + [str(out)])
    assert main(args + [str(tmp_path / "explicit"), "--quote", str(quote)]) == 0
    assert "忽略 --fetch-quotes" in capsys.readouterr().err
    assert "LAST_TIER_STATIC_FALLBACK" in (tmp_path / "explicit" / "report.md").read_text("utf8")
    fetch.assert_called_once()


def test_run_fetch_zero(tmp_path, monkeypatch, capsys):
    fail = dict(ok=0, failed=[dict(code="C1", reason="HTTP_403")])
    monkeypatch.setattr(qf, "fetch_quotes", Mock(return_value=fail))
    assert main(["run", "--bom", str(bom(tmp_path)), "--fetch-quotes", "--out", str(tmp_path / "out")]) == 2
    assert json.loads(capsys.readouterr().err) == fail

def test_mixed_basis_and_rendered_stock(tmp_path):
    src = tmp_path / "sources.csv"
    data = {"C1": {"tiers": [[1, "0.1"]], "stock": None}, "C2": {"tiers": [], "stock": 9}}
    result = qf.fetch_quotes(codes=list(data), getter=getter({"C1": 1, "C2": 2})[0],
                             out=tmp_path / "q.csv", sources=src, delay=0,
                             ladder_getter=lambda codes, ids: data)
    assert result["price_basis"] == "MIXED" and result["ladder"] == 1
    assert result["warnings"] == {"C2": "LADDER_MISSING"}
    rows = read_csv(src)
    assert rows[0]["stock"] == "12654929" and rows[1]["stock"] == "9"
    assert rows[1]["price_basis"] == "LAST_TIER_STATIC_FALLBACK"
    assert rows[1]["warning"] == "LADDER_MISSING" and rows[1]["price"] == ""
    assert rows[1]["static_last_tier_ref"] == "0.0043"


def test_browser_429_then_timeout(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(qf.asyncio, "sleep", sleep)
    page = AsyncMock(url="url")
    page.inner_text.return_value = "商品"
    page.wait_for_function.side_effect = TimeoutError
    goto = AsyncMock(side_effect=[Mock(status=429, headers={"retry-after": "4"}), Mock(status=200)])
    with pytest.raises(ValueError, match="LADDER_TIMEOUT"):
        asyncio.run(qf._read_page(page, "url", 100, goto))
    sleep.assert_awaited_once_with(4)
    assert goto.await_count == 2


def test_request_interval_floor(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(qf, "HttpGetter", lambda timeout: getter()[0])
    monkeypatch.setattr(qf.time, "monotonic", lambda: 1)
    monkeypatch.setattr(qf.random, "uniform", lambda low, high: high)
    waits = []
    qf.fetch_quotes(codes=["C1"], out=tmp_path / "q.csv", delay=0, sleep=waits.append, ladder=False)
    assert waits == [1.5 * 1.25]
    assert "1.5" in capsys.readouterr().err


def test_browser_ladders_passes_user_agent(monkeypatch):
    import sys, types
    browser = AsyncMock()
    browser.new_context = AsyncMock(return_value="ctx")
    chromium = Mock(launch=AsyncMock(return_value=browser))
    cm = AsyncMock()
    cm.__aenter__.return_value = Mock(chromium=chromium)
    fake_mod = types.SimpleNamespace(async_playwright=lambda: cm)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_mod)
    render = AsyncMock()
    monkeypatch.setattr(qf, "_render", render)
    asyncio.run(REAL_BROWSER_LADDERS({"C1": 1}, qf.Pace(0), 5, lambda *a: None))
    browser.new_context.assert_awaited_once_with(user_agent=qf.UA)
    browser.close.assert_awaited_once()


def test_run_with_static_fallback_does_not_fail_or_price(tmp_path, capsys):
    # 使用真实镜像中的 C25804，静态回退留空单价时 overlay 不崩溃且不计入 TCO。
    out_q = tmp_path / "static_c25804.csv"
    html = page(price=0.0043, limit_moq="100")
    def get(url, referer=None):
        if "/api/products/" in url:
            return json.dumps({"result": {"lcsc": {"id": 26547}}}).encode()
        return html.encode()
    qf.fetch_quotes(codes=["C25804"], out=out_q, delay=0, cache_hours=0, ladder=False,
                    getter=get, sleep=lambda _: None, now=NOW, cache_path=tmp_path / "c.json")
    out_dir = tmp_path / "run_out"
    assert main(["run", "--bom", str(ROOT / "examples/real_stm32_scan/bom.csv"),
                 "--quote", str(out_q), "--boards", "5", "--out", str(out_dir), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["price_basis"] == "LAST_TIER_STATIC_FALLBACK"
    assert "C25804" in payload["warnings"]
    assert payload["savings_cny"] is None
    assert "LAST_TIER_STATIC_FALLBACK" in (out_dir / "report.md").read_text("utf8")
    assert "LAST_TIER_STATIC_FALLBACK" in (out_dir / "report.html").read_text("utf8")
    assert "C25804" in (out_dir / "report.md").read_text("utf8")


def test_request_headers_and_referer():
    from bomshift.ingest.net import quote_request

    url = "https://easyeda.com/api/eda/product/search"
    for reference in (False, True):
        headers = dict(quote_request(url, "ignored", reference=reference).header_items())
        assert headers["User-agent"] == qf.UA
        assert headers["Origin"] == "https://easyeda.com"
        assert headers["Referer"] == "https://easyeda.com/"
        assert headers["Accept"] == ("application/json,text/html,*/*" if reference else "application/json,text/plain,*/*")
        assert headers["Accept-language"] == ("zh-CN,zh;q=0.9,en;q=0.8" if reference else "zh-CN,zh;q=0.9")
    item = quote_request(qf.ITEM.format(pid=1), qf.HOME)
    assert item.get_header("Referer") == qf.HOME and not item.has_header("Origin")


def test_display_currency_and_count_parsing():
    from bomshift.ingest.alt_quotes import easyeda_search

    rows = [[1, "$3"], [5, "￥1,234.50"], [10, "¥0.20"], [20, "0.10"]]
    ladder = qf.parse_ladder({"rows": rows, "stock": "1,200", "moq": 5.0})
    assert ladder == {"tiers": [[5, "1234.50"], [10, "0.20"], [20, "0.10"]], "stock": 1200, "moq": 5}
    data = {"result": {"productList": [{"number": "C1", "price": rows}]}}
    assert easyeda_search("C1", getter=lambda _: json.dumps(data))["tiers"] == [[1, "3"], [20, "0.10"]]
