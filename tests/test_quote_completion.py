"""Offline regression coverage for the two-stage run and lifecycle evidence."""
import csv
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

import pytest

from bomshift.cli import main
from bomshift.ingest import basic_matcher, price_book as book, quote_fetch as qf
from bomshift.ingest.catalog_importer import parse_catalog
from bomshift.ingest.csv_parser import parse_csv
from bomshift.normalize.units import UnitParseError, normalize_footprint

BOARD = Path(__file__).parent / "fixtures/full_lcsc_board"
BOM = BOARD / "bom.csv"


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    monkeypatch.setenv("BOMSHIFT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(qf, "HttpGetter", lambda *_: pytest.fail("unexpected HTTP"))
    monkeypatch.setattr(qf.time, "sleep", lambda _: None)
    monkeypatch.setattr(qf, "browser_ladders", lambda *_: pytest.fail("unexpected browser"))


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def page(record, brand=""):
    web = {"productRecord": record, "brandVO": {"brandName": brand}}
    data = {"props": {"pageProps": {"price": "0.01", "webData": web}}}
    return '<script id="__NEXT_DATA__">' + json.dumps(data) + '</script>'


@pytest.fixture
def shop():
    parts = {row["LCSC"]: row for row in read(BOARD / "quotes.csv")}
    calls = []

    def get(url, ref):
        if "/api/products/" in url:
            code = url.split("/")[-2]
            calls.append(code)
            return json.dumps({"result": {"lcsc": {"id": int(code[1:])}}}).encode()
        assert url.startswith("https://item.szlcsc.com/")
        code = calls[-1]
        row = parts[code]
        return page(dict(productModel=row["MPN"], encapsulationModel=row["Package"],
                         productName="蓝灯 停产" if code == "C990001001" else row["MPN"],
                         smtLabel="扩展库" if row["Library"] == "extended" else "基础库",
                         stockNumber=row["Stock"]), row["Brand"]).encode()

    async def render(ids, pace, timeout, done):
        for code in ids:
            done(code, {"tiers": [[1, parts[code]["Price"]]]})

    return get, render, calls


def test_run_second_stage_and_book_only(shop, tmp_path, monkeypatch, capsys):
    get, render, calls = shop
    assert basic_matcher.index().codes["C5672"]["tier"] == "preferred"
    for mode in ("fetch-quotes", "book-only"):
        out = tmp_path / mode
        with monkeypatch.context() as ctx:
            if mode == "fetch-quotes":
                ctx.setattr(qf, "HttpGetter", lambda _: get)
                ctx.setattr(qf, "browser_ladders", render)
            assert main(["run", "--bom", str(BOM), "--" + mode, "--out", str(out), "--json"]) == 0
        summary = json.loads(capsys.readouterr().out)
        assert calls[-1] == "C12891" and calls.count("C12891") == 1
        assert summary["second_stage_candidates"] == ["C12891"]
        assert summary["second_stage_sources"] == [
            dict(candidate="C12891", for_lcsc="C5672", designator="C1")]
        assert summary["eol_warnings"] == [
            dict(lcsc="C990001001", description="蓝灯 停产", eol_status="EOL")]
        meta = json.loads((out / "report.json").read_bytes())["quote_fetch"]
        for key in ("second_stage_candidates", "second_stage_sources", "eol_warnings"):
            assert meta[key] == summary[key]
        for suffix in ("md", "html"):
            text = (out / f"report.{suffix}").read_text("utf8")
            assert "second_stage_candidates：C12891" in text and "C1（C5672）" in text
            assert "停产风险 · C990001001（蓝灯 停产）：EOL" in text
        parts = {p.lcsc: p for p in parse_catalog((out / "quotes.csv").read_bytes()).parts}
        assert parts["C12891"].price_tiers and book.get_part("C12891")["price_tiers"]
        assert parts["C990001001"].eol_status == "EOL"
        sources = {r["lcsc"]: r for r in read(out / "fetch-sources.csv")}
        assert "C12891" in sources and sources["C990001001"]["eol_status"] == "EOL"
    assert main(["run", "--bom", str(BOM), "--quote", str(out / "quotes.csv"),
                 "--out", str(tmp_path / "replay"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["eol_warnings"] == summary["eol_warnings"]


def test_second_stage_oldest_static_snapshot(tmp_path):
    now = datetime.now(book.CN).replace(microsecond=0)
    older = now - timedelta(hours=2)
    for row in read(BOARD / "quotes.csv"):
        code = row["LCSC"]
        book.upsert_part(code, mpn=row["MPN"], brand=row["Brand"], package=row["Package"],
                         category=row["Category"], library_tier=row["Library"], stock=int(row["Stock"]),
                         price_basis=book.STATIC, last_tier_ref=row["Price"],
                         now=older if code == "C12891" else now)
    out = tmp_path / "q.csv"
    result = qf.fetch_quotes(BOM, out=out, for_run=True, book_only=True, now=now)
    assert result["second_stage_candidates"] == ["C12891"] and "C12891" in result["cached"]
    rows = read(out)
    assert {r["采集时间"] for r in rows} == {older.isoformat()}
    assert all(not r["单价(元)"] and not r["阶梯价"] for r in rows)


@pytest.mark.parametrize("status", [403, 429])
def test_block_after_extended(shop, tmp_path, status):
    get, _, calls = shop

    def blocked(url, ref):
        if len(calls) == 2 and "/api/products/" in url:
            calls.append("blocked")
            raise HTTPError(url, status, "blocked", {}, None)
        return get(url, ref)

    result = qf.fetch_quotes(BOM, out=tmp_path / "q.csv", for_run=True, getter=blocked)
    assert calls == ["C25804", "C5672", "blocked"]
    assert not result["second_stage_candidates"] and not result["second_stage_sources"]


def test_exhausted_budget(shop, tmp_path, monkeypatch):
    get, render, calls = shop
    monkeypatch.setattr(qf, "browser_ladders", render)
    result = qf.fetch_quotes(BOM, out=tmp_path / "q.csv", for_run=True, getter=get, fetch_limit=6)
    assert len(calls) == 6 and result["second_stage_candidates"] == ["C12891"]
    assert result["failed"] == [dict(code="C12891", reason="FETCH_LIMIT")]


@pytest.mark.parametrize("status", [403, 429])
def test_reference_block_stops_all_sources(tmp_path, status):
    calls = []

    def get(url, ref):
        calls.append(url)
        raise HTTPError(url, status, "blocked", {}, None)

    for code in ("C1", "C2"):
        book.upsert_part(code, price_basis=book.STATIC)
    result = qf.fetch_quotes(codes=["C1", "C2"], out=tmp_path / "q.csv", for_run=True, getter=get)
    assert len(calls) == 1
    assert f"HTTP_{status}" in result["reference_prices"]["C1"]["errors"][0]


def test_second_stage_cap_and_no_recursion(shop, tmp_path, monkeypatch):
    get, render, calls = shop
    scans = []

    def scan(raw, **kwargs):
        scans.append(kwargs)
        assert kwargs["boards"] == 17
        if len(scans) == 1:
            return {"rows": []}
        return {"rows": [dict(suggested_lcsc=f"C{900000+i}", lcsc="C5672", designator=f"C{i}")
                         for i in range(11)]}

    def getter(url, ref):
        if "/C9000" in url:
            calls.append(url.split("/")[-2])
            return b"{}"
        return get(url, ref)

    monkeypatch.setattr(basic_matcher, "scan_basic", scan)
    monkeypatch.setattr(qf, "browser_ladders", render)
    monkeypatch.setattr(qf, "_references", lambda *a, **kw: {})
    result = qf.fetch_quotes(BOM, out=tmp_path / "q.csv", for_run=True, getter=getter, boards=17)
    assert len(scans) == 2 and len(calls) == 16
    assert len(result["second_stage_candidates"]) == 11
    assert result["failed"][-1] == dict(code="C900010", reason="FETCH_LIMIT")


@pytest.mark.parametrize("text", ["蓝灯 停产", "停产 HK32F103C8T6", "Discontinued", "Obsolete", "OBSOLETE"])
def test_lifecycle(text):
    assert qf.detect_eol_status(text) == "EOL"
    for key in ("productName", "productNameEn", "description"):
        assert qf.parse_item(page({key: text}))["eol_status"] == "EOL"


@pytest.mark.parametrize("text", ["不停产", "蓝灯", "notobsolete", None])
def test_unknown_lifecycle(text):
    assert qf.detect_eol_status(text) is None
    assert qf.parse_item(page({"productName": text}))["eol_status"] is None


@pytest.mark.parametrize("cycle,name,expected", [
    ("normal", "100nF", "ACTIVE"), ("normal", "停售", "EOL"), ("normal", "未停产", "ACTIVE"),
    ("NRND", "100nF", "NRND"), ("last time buy", "", "LAST_TIME_BUY"),
    ("obsolete", "", "OBSOLETE"), ("unmapped", "100nF", None), ("", "停产", "EOL"),
])
def test_lifecycle_from_shop_and_export(cycle, name, expected):
    assert qf.parse_item(page(dict(productCycle=cycle, productName=name, stockNumber=500)))["eol_status"] == expected
    raw = f"LCSC,MPN,Brand,Price,Stock,productCycle,productName\nC1,A,B,1,500,{cycle},{name}"
    part, = parse_catalog(raw.encode(), captured_at="2026-12-26T00:00:00Z").parts
    assert part.eol_status == expected


def test_operating_temperature():
    from bomshift.ingest.catalog_importer import catalog_specs
    other = "储存温度=-55℃~+150℃; 工作电压=1.8V~5V"
    def temps(text):
        specs = catalog_specs({"规格": text}, "mlcc_cap")
        return specs.temp_min_c, specs.temp_max_c
    assert temps(other) == (None, None)
    assert temps(other + "; 工作温度=-55℃～+125℃") == (-55, 125)
    assert temps("工作温度=-55~125°C; 工作温度=-40~85°C") == (None, None)
    assert temps("工作温度=-55~125") == (None, None)


def test_legacy_book(tmp_path):
    path = tmp_path / "price_book.db"
    with sqlite3.connect(path) as db:
        db.execute(book.SCHEMA.replace(", eol_status TEXT", ""))
        db.execute("INSERT INTO parts(lcsc,description,fetched_at) VALUES ('C72041','蓝灯 停产',?)", (qf.now_cn(),))
    db.close()
    assert book.get_part("C72041")["eol_status"] == "EOL"
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT eol_status FROM parts").fetchone()[0] == "EOL"
    db.close()
    book.upsert_part("C482563", description="Discontinued", eol_status="NRND")
    out = tmp_path / "export.csv"
    book.export_csv(out)
    assert {r["商品编号"]: r["生命周期"] for r in read(out)} == {"C482563": "NRND", "C72041": "EOL"}
    copy = tmp_path / "copy.db"
    book.import_csv(out, book_path=copy)
    assert book.get_part("C482563", book_path=copy)["eol_status"] == "NRND"


@pytest.mark.parametrize("name", ["HDR-TH_0P", "KEY-SMD_foo", "TYPE-C-TH-0Pin", "MC-306X",
                                  "HC-49S-02P", "HDR-TH_4P-P2.54X"])
def test_invalid_package(name):
    with pytest.raises(UnitParseError):
        normalize_footprint(name)


def test_hk32(tmp_path):
    bom = tmp_path / "bom.csv"
    bom.write_text("""Designator,Value,Footprint,LCSC,DNP,Category,Quantity
R1,1kΩ,R0603,C21190,0,resistor,1
R2,1kΩ,R0603,C21190,0,resistor,1
R3,10kΩ,R0603,C25804,0,resistor,1
C10,12pF,C0603,C1642,0,mlcc_cap,1
C11,12pF,C0603,C1642,0,mlcc_cap,1
C12,12pF,C0603,C1642,0,mlcc_cap,1
C13,12pF,C0603,C1642,0,mlcc_cap,1
C2,100nF,C0603,C30926,0,mlcc_cap,1
C4,100nF,C0603,C30926,0,mlcc_cap,1
C5,100nF,C0603,C30926,0,mlcc_cap,1
C6,100nF,C0603,C30926,0,mlcc_cap,1
C7,100nF,C0603,C30926,0,mlcc_cap,1
C8,100nF,C0603,C30926,0,mlcc_cap,1
C9,100nF,C0603,C30926,0,mlcc_cap,1
C14,100nF,C0603,C30926,0,mlcc_cap,1
C1,1uF,C0603,C59302,0,mlcc_cap,1
C3,1uF,C0603,C59302,0,mlcc_cap,1
LED1,红灯,LED0603,C84263,0,led,1
LED2,蓝灯,LED0603,C72041,0,led,1
SW1,TS-1101-B-W,KEY-SMD_2P,C500065,0,switch,1
X1,32.768kHz,MC-306,C16320,0,crystal,1
X2,8MHz,HC-49S-2P,C21263,0,crystal,1
U1,HK32F103C8T6,LQFP-48,C482563,0,mcu,1
U2,ME6211C33M5G,SOT-23-5,C82942,0,ldo,1
H1,2.54mm 1x4P 弯插,HDR-TH_4P-P2.54,C2935929,0,connector,1
H2,2.54mm 2x3P 直插,HDR-TH_6P-P2.54,C492420,0,connector,1
H3,2.54mm 1x20P 直插,HDR-TH_20P-P2.54,C429964,0,connector,1
H4,2.54mm 1x20P 直插,HDR-TH_20P-P2.54,C429964,0,connector,1
USB1,TYPE-C-2Pin,TYPE-C-TH-2Pin,C2848624,0,connector,1
""", encoding="utf8")
    parsed = parse_csv(bom)
    assert len(parsed.parts) == 29 and not parsed.issues
    assembly = {r["LCSC"] for r in read(bom)}
    assert len(assembly) == 16
    for row in read(bom):
        if row["Designator"].startswith(("SW", "X", "H", "USB")):
            assert normalize_footprint(row["Footprint"]) == row["Footprint"].upper()
    result = qf.fetch_quotes(bom, out=tmp_path / "q.csv", for_run=True, book_only=True)
    assert set(result["requested"]) == assembly | {"C38523", "C14663", "C15849"}
