"""Offline integration tests for the local CNY price book."""
import json
import os
import sqlite3
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock
from urllib.error import HTTPError

import pytest

from bomshift.cli import main
from bomshift.ingest import price_book as pb, quote_fetch as qf
from bomshift.ingest.basic_matcher import index
from bomshift.ingest.catalog_importer import parse_catalog
from quote_helpers import product_id_response, product_page, read_csv

NOW = datetime(2026, 12, 27, 12, tzinfo=pb.CN)
TIERS = [[100, "0.0083"], [500, "0.0065"]]


@pytest.fixture(autouse=True)
def offline(offline_quotes, tmp_path, monkeypatch):
    monkeypatch.setenv("BOMSHIFT_DATA_DIR", f"  {tmp_path}  ")
    monkeypatch.setattr(qf, "browser_ladders", AsyncMock(side_effect=AssertionError("browser")))


def get(url, ref=None):
    if "/api/products/" in url:
        return product_id_response(1)
    record = {"stockNumber": 0, "productModel": "R10K", "encapsulationModel": "0603"}
    return product_page(record, "ABC", price="0.0043", limitNumberEncapPrice=100,
                        currentCatalog={"catalogName": "贴片电阻"}).encode()


def put(code, now=NOW, **kw):
    pb.upsert_part(code, now=now, mpn="R10K", brand="ABC", category="resistor",
                   package="0603", moq=100, stock=0, **kw)


def test_roundtrip_and_stats(tmp_path, monkeypatch):
    monkeypatch.setattr(pb, "seed_codes", lambda seed: ["C1", "C2", "C3", "C4"])
    put("c1", price_tiers=TIERS, price_basis="RENDERED_LADDER")
    put("C2", NOW-timedelta(hours=73), price_basis=pb.STATIC, last_tier_ref="0.0043", price_tiers=TIERS)
    pb.record_failure("c3", "timeout", now=NOW)
    assert pb.stats(now=NOW) == dict(total=3, priced=1, static_fallback=1, fresh=1, stale=1,
                                     failed=1, seed_total=4, seed_covered=2, coverage_pct=50.)
    assert pb.is_fresh(pb.get_part("C1"), 72, NOW+timedelta(hours=72))
    assert not pb.is_fresh(pb.get_part("C2"), 72, NOW)
    path = tmp_path / "quotes.csv"
    assert pb.export_csv(path) == 2
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    a, b = read_csv(path)
    assert list(a) == qf.COLUMNS and a["阶梯价"] == "100+:0.0083;500+:0.0065"
    assert b["单价(元)"] == b["阶梯价"] == "" and b["展示末档参考(非起订)"] == "0.0043"
    p, s = parse_catalog(path.read_bytes()).parts
    assert p.price_tiers[0].min_qty == 100 and s.price_tiers is None and s.moq == 100
    other = tmp_path / "other.db"
    assert pb.import_csv(path, book_path=other) == 2
    assert pb.get_part("c1", book_path=other)["price_tiers"] == TIERS
    assert pb.get_part("C2", book_path=other)["price_tiers"] is None
    assert pb.export_csv(path, max_age_hours=72, now=NOW) == 1
    pb.record_failure("C1", "bad", now=NOW)
    assert pb.get_part("C1")["price_tiers"] == TIERS
    put("C1", price_tiers=TIERS)
    assert pb.get_part("C1")["fail_count"] == 0
    with sqlite3.connect(tmp_path / "price_book.db") as db:
        columns = [r[1] for r in db.execute("PRAGMA table_info(parts)")]
        assert len(columns) == 25 and "eol_status" in columns
        assert columns[-3:] == ["reference_sources", "reference_currency", "reference_fetched_at"]
        assert db.execute("SELECT price_tiers FROM parts WHERE lcsc='C2'").fetchone() == (None,)


def test_csv_cli(tmp_path, capsys):
    path = tmp_path / "legacy.csv"
    path.write_text("商品编号,型号,品牌,单价(元),价格口径,展示末档参考(非起订)\n"
                    "C1,R,ABC,0.03,,\nC2,R,ABC,0.02,LAST_TIER_STATIC_FALLBACK,0.02\n", encoding="utf8")

    def cli(*args, status=0):
        assert main(["price-book", *args]) == status
        return json.loads(capsys.readouterr().out)

    assert cli("show", "c1", status=2)["error"] == "BOOK_MISS"
    assert cli("import", str(path))["imported"] == 2
    assert cli("show", "c1")["price_tiers"] == [[1, "0.03"]]
    assert cli("stats", "--json")["priced"] == 1
    out = tmp_path / "out.csv"
    assert cli("export", "--out", str(out))["exported"] == 2
    assert parse_catalog(out.read_bytes()).parts[1].price_tiers is None


@pytest.mark.parametrize("ladder", [False, "auto", True])
def test_fetch_hits_sqlite_without_json(tmp_path, ladder):
    getter = Mock(side_effect=get)
    render = Mock(return_value={"C25804": {"tiers": TIERS}})
    kw = dict(out=tmp_path / "out.csv", getter=getter, ladder=ladder, ladder_getter=render,
              delay=0, codes=["C25804"], now=NOW)
    assert qf.fetch_quotes(**kw)["ok"] == 1
    assert (tmp_path / "price_book.db").is_file()
    original = kw["out"].read_bytes()
    assert pb.export_csv(tmp_path / "export.csv") == 1
    assert (tmp_path / "export.csv").read_bytes() == original
    (tmp_path / "quotes_cache.json").unlink()
    assert qf.fetch_quotes(**kw)["cached"] == ["C25804"]
    assert kw["out"].read_bytes() == original
    assert getter.call_count == 2 and render.call_count == int(bool(ladder))
    assert pb.get_part("c25804")["price_tiers"] == (TIERS if ladder else None)


def test_readonly_book(tmp_path, capsys):
    result = qf.fetch_quotes(out=tmp_path / "q.csv", codes=["C1"], delay=0, getter=get,
                             ladder=False, book_path=tmp_path)
    assert result["ok"] == 1 and "BOMSHIFT_DATA_DIR" in capsys.readouterr().err


def test_seed_priority():
    basic, resistors, *other = pb.seed_groups()
    assert set(basic) == {c for c, v in index().codes.items() if v["tier"] == "basic"}
    assert resistors and any(other)
    assert all(index().codes[c]["tier"] == "preferred" for c in pb.seed_codes()[len(basic):])


@pytest.fixture
def pool(monkeypatch):
    monkeypatch.setattr(pb, "seed_groups", lambda seed: [["C1", "C2", "C3"], ["C4"]])
    monkeypatch.setattr(pb.random, "shuffle", lambda group: group.reverse())


@pytest.mark.parametrize("status", [403, 429, "请先登录", "验证码"])
def test_stop_and_backoff(pool, status, tmp_path, capsys, monkeypatch):
    reason = f"HTTP_{status}" if isinstance(status, int) else "ANTI_BOT_OR_LOGIN_REQUIRED"
    getter = Mock(side_effect=HTTPError("url", status, "", {}, None)) if isinstance(status, int) else Mock(
        return_value=status.encode())
    factory = Mock(return_value=getter)
    monkeypatch.setattr(qf, "HttpGetter", factory)
    assert main(["price-book", "refresh", "--json"]) == 2
    captured = capsys.readouterr()
    result = json.loads(captured.out)
    assert result["requested"] == ["C3"] and result["stopped_reason"] == reason
    assert factory.call_count == getter.call_count == 1 and "稍后重试" in captured.err
    row = pb.get_part("C3")
    assert row["fail_count"] == 1 and row["last_error"] == reason and row["last_fail_at"]
    assert not (tmp_path / "price_book.lock").exists()
    next_batch = pb.refresh(getter=get, sleep=lambda _: None, ladder=False, limit=2)
    assert next_batch["skipped_backoff"] == 1 and next_batch["requested"] == ["C2", "C1"]


@pytest.mark.parametrize("status", [403, 429])
def test_render_block(pool, status, monkeypatch):
    navigate = AsyncMock(return_value=Mock(status=status))

    async def browser(ids, pace, timeout, done):
        await qf._read_page(AsyncMock(), "url", 100, navigate, pace)

    monkeypatch.setattr(qf, "browser_ladders", browser)
    getter = Mock(side_effect=get)
    result = pb.refresh(getter=getter, sleep=lambda _: None)
    assert result["stopped_reason"] == f"HTTP_{status}" and getter.call_count == 2
    navigate.assert_awaited_once()
    assert pb.get_part("C3")["fetched_at"] is None


def test_render_http_error_cannot_become_static(pool):
    render = Mock(side_effect=HTTPError("url", 429, "", {}, None))
    result = pb.refresh(getter=get, sleep=lambda _: None, ladder_getter=render)
    assert result["stopped_reason"] == "HTTP_429" and result["ok"] == 0
    assert pb.get_part("C3")["last_error"] == "HTTP_429"
    render.assert_called_once()


def test_lock_resume_pace(pool, tmp_path, monkeypatch):
    lock = tmp_path / "price_book.lock"
    lock.touch()
    with pytest.raises(ValueError, match="price_book.lock"):
        pb.refresh()
    assert lock.exists()
    os.utime(lock, (0, 0))
    waits = []
    monkeypatch.setattr(qf.time, "monotonic", lambda: 1)
    monkeypatch.setattr(qf.random, "uniform", lambda a, b: b)

    def interrupt(url, ref):
        assert lock.exists()
        if "/C2/" in url:
            raise KeyboardInterrupt
        return get(url, ref)

    with pytest.raises(KeyboardInterrupt):
        pb.refresh(getter=interrupt, delay=0, jitter=2, sleep=waits.append, ladder=False, now=NOW)
    assert waits == [3.5, 3.5] and not lock.exists()
    assert pb.get_part("C3")["price_basis"] == pb.STATIC
    assert pb.refresh(getter=get, sleep=waits.append, ladder=False, now=NOW)["requested"] == ["C2", "C1", "C4"]


def test_run_local_limit_and_explicit(tmp_path, monkeypatch, capsys):
    bom = tmp_path / "bom.csv"
    bom.write_text("Designator,Value,Footprint,LCSC,DNP,Category\n" + "".join(
        f"R{i},10K 1% 0.1W,0603,C{i},0,resistor\n" for i in range(1, 4)), encoding="utf8")
    args = ["run", "--bom", str(bom), "--fetch-quotes", "--no-ladder", "--json", "--out"]
    assert main(args + [str(tmp_path / "empty"), "--book-only"]) == 2
    assert "无可用本地记录" in capsys.readouterr().err
    now = datetime.now(pb.CN).replace(microsecond=0)
    put("C1", now, price_basis=pb.STATIC, last_tier_ref="0.0043")
    put("C2", now-timedelta(days=3), price_tiers=TIERS)
    local = tmp_path / "local"
    assert main(args + [str(local), "--book-only"]) == 0
    assert json.loads(capsys.readouterr().out)["price_basis"] == pb.STATIC
    quote = local / "quotes.csv"
    assert [r["商品编号"] for r in read_csv(quote)] == ["C1"]
    assert main(args + [str(tmp_path / "explicit"), "--quote", str(quote)]) == 0
    getter = Mock(side_effect=get)
    monkeypatch.setattr(qf, "HttpGetter", lambda timeout: getter)
    monkeypatch.setattr(qf.time, "sleep", lambda _: None)
    report = tmp_path / "limited"
    assert main(args + [str(report), "--fetch-limit", "1"]) == 0
    urls = [call.args[0] for call in getter.call_args_list]
    domestic = [url for url in urls if "/api/products/" in url or "item.szlcsc.com" in url]
    assert len(domestic) == 2 and "/C2/" in domestic[0]
    assert not any("C3" in url for url in urls)
    assert [r["商品编号"] for r in read_csv(report / "quotes.csv")] == ["C1", "C2"]
    assert pb.get_part("C2")["price_tiers"] is None and pb.get_part("C3") is None


def test_cache_time_boundaries():
    stamp = NOW.replace(tzinfo=None)
    entry = {"fetched_at": stamp.isoformat()}
    for check in (qf._fresh, pb.is_fresh):
        assert check(entry, 24, NOW + timedelta(hours=24))
        assert not check(entry, 24, NOW + timedelta(hours=24, microseconds=1))
        assert not check(entry, 0, NOW)
    earlier = NOW - timedelta(seconds=1)
    assert qf._fresh(entry, 24, earlier)
    assert not pb.is_fresh(entry, 24, earlier)
    assert pb.is_fresh(entry, None, earlier)
    assert not qf._fresh({"fetched_at": "invalid"}, 24, NOW)
