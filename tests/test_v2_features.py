"""V2 展示、导入和只读代理必须保留确定性内核的判定与金额。"""
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import uuid
from zipfile import ZipFile
from unittest.mock import Mock

from openpyxl import Workbook
import pytest

from bomshift.agent.mcp_server import Server, serve
from bomshift.agent.orchestrator import Call, LocalModel, OpenAICompatModel, agent
from bomshift.agent.tools import Query, confirmation
from bomshift.cli import main
from bomshift.ingest.catalog_importer import import_catalog, parse_catalog
from bomshift.report.analysis import Project
from bomshift.report.renderer import export, render, verify_amounts
from bomshift.schemas import CatalogSnapshot

ROOT = Path(__file__).resolve().parents[1]
CASE1 = ROOT / "examples/case1_passives_reversal/bom.csv"
CASE2 = ROOT / "examples/case2_trap_rejection/bom.csv"
QUOTES = ROOT / "examples/real_import_demo/quotes.csv"
STAMP = "2026-12-22T10:00:00+08:00"
CSV = "LCSC Part #,Manufacturer Part Number,Brand,Package,Inventory,MOQ,MPQ,Reel Qty,Library,Price Tiers\n"
ROW = "C990001,R-1,DemoSemi,0603,0,10,5,5000,Basic,1+:0.0200;100+:0.015000000000000001\n"
ROUTE = '{"tool":"analyze","boards":[5],"refs":["C1","F1"]}'
REJECT = '{"action":"reject","question":"none"}'


def test_split_curve_cli_roundtrip(tmp_path):
    assert main(["analyze", "--bom", str(CASE1), "--split-curves", "--out", str(tmp_path)]) == 0
    data = json.loads((tmp_path / "report.json").read_bytes())
    frontier = data["frontier"]
    detail = frontier.pop("detail")
    assert "curves_cny" not in frontier and "events" not in frontier
    raw = (tmp_path / "curves.json").read_bytes()
    assert detail == {"file": "curves.json", "sha256": sha256(raw).hexdigest()}
    frontier.update(json.loads(raw))
    assert data == Project(CASE1).analyze()


def test_report_visual_integrity():
    data = Project(ROOT / "examples/case3_cross_pkg_writeback/bom.csv").analyze()
    md, html = render(data)
    assert '<div class="kpis">' in html and "L3 ECO" in html
    assert '<figure class="costs">' in html and '<rect x="' in html
    assert '<span class="badge">人工复核</span>' in html
    verify_amounts(data, md, html)
    with pytest.raises(ValueError, match="金额"):
        verify_amounts(data, md, html + "<b>¥0.00</b>")


def test_report_stale_and_traps():
    data = Project(ROOT / "examples/case2_trap_rejection/bom.csv").analyze()
    md, html = render(data | {"status": "STALE_SNAPSHOT"})
    assert '<div class="notice stale">' in html
    for verdict in ("通过", "拒绝", "缺证"):
        assert f'<span class="badge">{verdict}</span>' in html
    verify_amounts(data, md, html)


def test_split_without_curve(tmp_path):
    data = Project(ROOT / "examples/field_board/bom.csv").analyze()
    export(data, tmp_path, split_curves=True)
    assert not (tmp_path / "curves.json").exists()
    assert json.loads((tmp_path / "report.json").read_bytes()) == data


def test_catalog_demo_cli(tmp_path):
    args = ["import-catalog", "--input", str(QUOTES), "--out", str(tmp_path)]
    assert main(args) == 0
    data = CatalogSnapshot.model_validate_json((tmp_path / "catalog.json").read_bytes())
    assert data.source_type == "DEMO_SYNTHETIC" and data.currency == "CNY"
    first, second = data.parts
    assert (first.library_tier, second.library_tier) == ("basic", "extended")
    assert first.price_tiers[1].unit_price == Decimal("0.015")
    assert first.param_confidence == "PENDING_VERIFY"
    assert first.specs.voltage_rating_v is first.specs.dielectric is first.pin_map is None
    assert first.eol_status is first.datasheet_ref is None
    report = (tmp_path / "missing_evidence_checklist.md").read_text("utf8")
    assert all(k in report for k in ["DEMO_SYNTHETIC", "pin_map", "voltage_rating_v", "dielectric",
                                     "datasheet_ref", "eol_status", first.lcsc, second.lcsc])
    with pytest.raises(SystemExit):
        main(args)
    with pytest.raises(ValueError, match="时间冲突"):
        import_catalog(QUOTES, captured_at="2027-04-01T00:00:00Z")


def test_catalog_english_preserves_exact_values():
    data = parse_catalog((CSV + ROW).encode("utf-8-sig"), captured_at=STAMP)
    part, = data.parts
    assert data.source_type == "USER_EXPORT_CSV" and data.captured_at.isoformat() == STAMP
    assert (part.stock, part.moq, part.mpq, part.reel_qty) == (0, 10, 5, 5000)
    assert part.footprint == "0603" and part.category == "unknown"
    assert str(part.price_tiers[1].unit_price) == "0.015000000000000001"
    assert data == CatalogSnapshot.model_validate_json(data.model_dump_json())


def test_catalog_gb18030_explicit_evidence():
    text = "商品编号,品牌,型号,额定耐压,介质,单价,生命周期,Datasheet\nC1,甲,A,25V,X7R,0.012,NRND,DS-A\n"
    p, = parse_catalog(text.encode("gb18030"), captured_at=STAMP).parts
    assert p.specs.voltage_rating_v == Decimal("25") and p.specs.dielectric == "X7R"
    assert p.eol_status == "NRND" and p.datasheet_ref == "DS-A"
    assert p.stock is p.moq is p.mpq is p.reel_qty is p.pin_map is None
    assert p.param_confidence == "PENDING_VERIFY"


def test_combined_headers_and_declared_pin_map():
    text = ('商品编号/LCSC,型号/MPN,品牌,库存,Price,引脚图\n'
            'C123,A,Test,—,1+:0.2;10+:0.1,"{""1"":""IN"",""2"":""OUT""}"\n')
    p, = parse_catalog(text.encode(), captured_at=STAMP).parts
    assert p.pin_map == {"1": "IN", "2": "OUT"} and p.param_confidence == "PENDING_VERIFY"
    assert p.stock is None and p.price_tiers[1].unit_price == Decimal("0.1")
    with pytest.raises(ValueError, match="重复键"):
        parse_catalog(text.replace('""2""', '""1""').encode(), captured_at=STAMP)


@pytest.mark.parametrize("text,stamp", [
    (CSV + ROW, None), (CSV + ROW, "2026-12-22T10:00:00"),
    (CSV + ROW + ROW, STAMP), (CSV.replace("Brand", "品牌,Brand") + ROW, STAMP),
    (CSV + ROW.replace("100+", "1+"), STAMP), (CSV + ROW.replace("0.0200", "NaN"), STAMP),
    (CSV + ROW.replace("0.0200", "-0.01"), STAMP), (CSV + ROW.replace("Basic", "未知库"), STAMP),
    (CSV + ROW.replace(",10,", ",1.5,"), STAMP), (CSV.replace("Price Tiers", "USD") + ROW, STAMP),
    (CSV + ROW.replace("C990001", "../C1"), STAMP), (CSV + ROW.replace("1+:", "=1+:"), STAMP),
])
def test_invalid_catalog_rejected(text, stamp):
    with pytest.raises(ValueError):
        parse_catalog(text.encode(), captured_at=stamp)


def test_catalog_xlsx_static_only(tmp_path):
    path = tmp_path / "export.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append(["LCSC", "MPN", "Manufacturer", "Unit Price", "Stock", "Package"])
    sheet.append(["C999", "ABC", "Demo", Decimal("0.0125"), 20, "0603"])
    book.save(path)
    before = sha256(path.read_bytes()).digest()
    data = import_catalog(path, captured_at=STAMP)
    assert data.source_type == "USER_EXPORT_XLSX"
    assert data.parts[0].price_tiers[0].unit_price == Decimal("0.0125")
    assert sha256(path.read_bytes()).digest() == before
    exact = BytesIO()
    with ZipFile(path) as source, ZipFile(exact, "w") as dest:
        for name in source.namelist():
            raw = source.read(name)
            if name == "xl/worksheets/sheet1.xml":
                raw = raw.replace(b"0.0125", b"0.012500000000000000001")
            dest.writestr(name, raw)
    precise = parse_catalog(exact.getvalue(), xlsx=True, captured_at=STAMP)
    assert str(precise.parts[0].price_tiers[0].unit_price) == "0.012500000000000000001"
    sheet["D2"] = "=1/80"
    book.save(path)
    with pytest.raises(ValueError, match="公式"):
        import_catalog(path, captured_at=STAMP)
    sheet["D2"] = "0.02"
    sheet.column_dimensions["D"].hidden = True
    book.save(path)
    with pytest.raises(ValueError, match="隐藏"):
        import_catalog(path, captured_at=STAMP)


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-11-25", "clientInfo": {"name": "test", "version": "1"},
                   "capabilities": {}}}
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST = {"jsonrpc": "2.0", "method": "tools/list", "id": 2}


def request(name, args, rid=3):
    return {"jsonrpc": "2.0", "method": "tools/call", "id": rid,
            "params": {"name": "bomshift_" + name, "arguments": args}}


def ready(project):
    server = Server(project)
    assert server.handle(LIST)["error"]["code"] == -32002
    assert server.handle(INIT)["result"]["capabilities"]["tools"] == {"listChanged": False}
    assert server.handle(READY) is None
    return server


def test_stdio_subprocess():
    messages = [INIT, READY, LIST, request("analyze_bom", {"boards": 5}),
                request("compare_quantities", {"quantities": [5, 1000]}, 4),
                request("import_catalog", {}, 5)]
    proc = subprocess.run([sys.executable, "-m", "bomshift.cli", "mcp", "--bom", str(CASE1),
                           "--catalog", str(QUOTES)], cwd=ROOT,
                          input=b"".join(json.dumps(m).encode() + b"\n" for m in messages),
                          capture_output=True, timeout=30, check=True)
    replies = [json.loads(row) for row in proc.stdout.splitlines()]
    assert [obj["id"] for obj in replies] == [1, 2, 3, 4, 5]
    tools = replies[1]["result"]["tools"]
    assert {t["name"] for t in tools} == {"bomshift_analyze_bom", "bomshift_compare_quantities",
                                         "bomshift_import_catalog", "bomshift_inspect_ref"}
    assert all(t["inputSchema"]["additionalProperties"] is False for t in tools)
    for obj in replies[2:]:
        result = obj["result"]
        assert not result["isError"] and json.loads(result["content"][0]["text"]) == result["structuredContent"]
    assert replies[2]["result"]["structuredContent"]["tool_result"]["prices"]["B5"]["savings_cny"] == "60.43"
    assert replies[3]["result"]["structuredContent"]["tool_result"]["switches"] == [581]
    assert replies[4]["result"]["structuredContent"]["snapshot"]["source_type"] == "DEMO_SYNTHETIC"


def test_mcp_rejection_and_import_are_isolated():
    project = Project(CASE2)
    server = ready(project)
    result = server.handle(request("import_catalog", {"csv_text": CSV + ROW, "captured_at": STAMP}))
    data = result["result"]["structuredContent"]
    assert data["snapshot"]["parts"][0]["param_confidence"] == "PENDING_VERIFY"
    assert "C990001" in data["missing_evidence_checklist"]
    original = server.handle(request("inspect_ref", {"boards": 5, "ref": "F1"}))
    result = original["result"]["structuredContent"]
    assert "G18" in result["report"] and result["tool_result"]["action"] == "reject"
    assert not result["tool_result"]["recommended_plan"]
    assert server.handle(request("inspect_ref", {"boards": 5, "ref": "ZZ999"}))["result"]["isError"]
    project.check_inputs()


@pytest.mark.parametrize("name,args", [
    ("writeback", {}), ("import_catalog", {"path": "../bom.csv"}),
    ("import_catalog", {"out": "C:\\", "csv_text": CSV + ROW}),
    ("inspect_ref", {"boards": 5, "ref": "../C1"}), ("analyze_bom", {"boards": True}),
    ("compare_quantities", {"quantities": [1, 10001]}),
    *(("analyze_bom", {"boards": 5, key: True})
      for key in ("apply", "ignore_gates", "bom", "rules", "constraints", "allow_pkg_change", "snapshot")),
])
def test_mcp_no_host_override(name, args, monkeypatch):
    p = Project(CASE1)
    monkeypatch.setattr(p, "analyze", lambda _: pytest.fail("越权调用"))
    assert ready(p).handle(request(name, args))["error"]["code"] == -32602


def test_mcp_invalid_frames_and_notification():
    ping = dict(jsonrpc="2.0", method="ping", id="ok")
    body = b'invalid\n{"method":"ping","method":"tools/list"}\n' + b"x" * 1048577 + b"\n"
    body += json.dumps({k: v for k, v in request("analyze_bom", {"boards": 5}).items() if k != "id"}).encode()
    writer = BytesIO()
    serve(None, reader=BytesIO(body + b"\n" + json.dumps(ping).encode() + b"\n"), writer=writer)
    *errors, result = map(json.loads, writer.getvalue().splitlines())
    assert [err["error"]["code"] for err in errors] == [-32700, -32700, -32600]
    assert result == {"jsonrpc": "2.0", "id": "ok", "result": {}}


@pytest.mark.parametrize("url", [
    "http://remote.example/v1", "https://user:pass@example.org/v1", "https://a/v1?api_key=1",
    "https://a/v1#token", "ftp://example.org", "http://127.0.0.1.evil", "https://bad\nhost/v1",
    "http://127.0.0.1:0", "https://a/../v1",
])
def test_compat_bad_endpoints(url):
    with pytest.raises(ValueError):
        OpenAICompatModel("mock", url)


def test_compat_missing_env_and_redirect(monkeypatch):
    connect = Mock()
    monkeypatch.setattr("http.client.HTTPSConnection", connect)
    monkeypatch.delenv("BOMSHIFT_TEST_TOKEN", raising=False)
    model = OpenAICompatModel("mock", "https://mock.example/v1", "BOMSHIFT_TEST_TOKEN")
    with pytest.raises(ValueError, match="密钥"):
        model("route", {}, Call)
    connect.assert_not_called()
    token = uuid.uuid4().hex
    monkeypatch.setenv("BOMSHIFT_TEST_TOKEN", token)
    conn = connect.return_value
    conn.getresponse.return_value.status = 307
    with pytest.raises(ValueError, match="不跟随重定向") as err:
        model("route", {}, Call)
    assert token not in str(err.value) and token not in repr(vars(model))
    connect.assert_called_once()
    conn.request.assert_called_once()
    conn.getresponse.return_value.read.assert_not_called()
    conn.close.assert_called_once()


def response(content):
    return json.dumps({"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}).encode()


def test_compat_cli_hard_rejection(monkeypatch, capsys):
    connect = Mock()
    monkeypatch.setattr("http.client.HTTPSConnection", connect)
    key = uuid.uuid4().hex
    monkeypatch.setenv("BOMSHIFT_TEST_TOKEN", key)
    conn = connect.return_value
    conn.getresponse.return_value.status = 200
    conn.getresponse.return_value.read.side_effect = [
        response(ROUTE), response('{"action":"recommend","question":"none"}')]
    monkeypatch.setattr("builtins.input", lambda: "y")
    code = main(["agent", "--bom", str(CASE2), "--provider", "openai", "--model", "mock",
                 "--base-url", "https://mock.example/api/v1/", "--api-key-env", "BOMSHIFT_TEST_TOKEN",
                 "--prompt", "5片 C1 F1", "--interactive"])
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert code == 1 and data["status"] == "MODEL_BLOCKED"
    assert data["reply"]["action"] == "reject" and "G18" in data["report"]
    assert key not in captured.out + captured.err
    assert "C1、F1" in captured.err and "批量（片） 5" in captured.err
    assert conn.request.call_count == 2
    for call in conn.request.call_args_list:
        method, path, raw, headers = call.args
        assert method == "POST" and path == "/api/v1/chat/completions"
        assert headers["Authorization"] == "Bearer " + key and key.encode() not in raw
        request_body = json.loads(raw)
        assert request_body["model"] == "mock" and request_body["stream"] is False
        assert "catalog_demo" not in str(request_body) and "unit_price" not in str(request_body)


@pytest.mark.parametrize("body", [b"{}", b"z" * 65537, b"not json", b'{"choices":[],"choices":[]}'])
def test_compat_bad_response(monkeypatch, body):
    connect = Mock()
    monkeypatch.setattr("http.client.HTTPConnection", connect)
    monkeypatch.setenv("TEST_MODEL_TOKEN", uuid.uuid4().hex)
    connect.return_value.getresponse.return_value.status = 200
    connect.return_value.getresponse.return_value.read.return_value = body
    model = OpenAICompatModel("mock", "http://127.0.0.1:8000/v1", "TEST_MODEL_TOKEN")
    with pytest.raises(ValueError):
        model("route", {}, Call)


@pytest.mark.parametrize("answer", ["n", "", "yes", "y\napply", None])
def test_interactive_cancellation(monkeypatch, capsys, answer):
    def respond():
        if answer is None:
            raise EOFError
        return answer

    monkeypatch.setattr("builtins.input", respond)
    monkeypatch.setattr(LocalModel, "__call__", lambda *_: ROUTE)
    monkeypatch.setattr(Project, "analyze", lambda *_: pytest.fail("未经授权的调用"))
    main(["agent", "--bom", str(CASE2), "--model", "mock", "--port", "8080",
          "--prompt", "核查", "--interactive"])
    assert json.loads(capsys.readouterr().out)["status"] == "CANCELLED"


def test_interactive_token_recheck(monkeypatch):
    project = Project(CASE2)
    monkeypatch.setattr(project, "analyze", lambda *_: pytest.fail("绑定变更不得执行"))

    def changed(query, token):
        assert token == confirmation(project, query, "核查")
        project.hashes["bom"] = "0" * 64
        return True

    with pytest.raises(ValueError, match="输入文件已变化"):
        agent(project, "核查", lambda *_: ROUTE, approval=changed)


def test_cli_hash_confirmation_and_interactive_compatible(monkeypatch, capsys):
    answers = iter([ROUTE, ROUTE, REJECT, ROUTE, REJECT])
    monkeypatch.setattr(LocalModel, "__call__", lambda *_: next(answers))
    args = ["agent", "--bom", str(CASE2), "--port", "8000", "--model", "mock", "--prompt", "核查"]
    assert main(args) == 0
    preview = json.loads(capsys.readouterr().out)
    token = confirmation(Project(CASE2), Query.model_validate(preview["query"]), "核查")
    assert token == preview["confirmation"]
    assert main(args + ["--confirm", token]) == 0
    expected = json.loads(capsys.readouterr().out)
    monkeypatch.setattr("builtins.input", lambda: "Y")
    assert main(args + ["--interactive"]) == 0
    result = capsys.readouterr()
    assert token in result.err and json.loads(result.out) == expected
    with pytest.raises(SystemExit):
        main(args + ["--confirm", token, "--interactive"])
