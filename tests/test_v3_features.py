"""按工程师实际路径覆盖自定义核算、快照接力、受控写回及模型解释。"""
import base64
import csv
from decimal import Decimal
from io import BytesIO, StringIO
import json
import tomllib
from unittest.mock import Mock

from openpyxl import Workbook
import pytest

from bomshift import __version__
from bomshift.agent.mcp_server import Server
from bomshift.agent.orchestrator import Call, OpenAICompatModel, expected, finish
from bomshift.agent.tools import Query, invoke, verify_amounts
from bomshift.ingest.catalog_importer import parse_catalog
from bomshift.ingest.csv_parser import parse_stream
from bomshift.ingest.price_provider import FileSnapshotProvider, PriceProvider, overlay_prices
from bomshift.report.analysis import Project
from bomshift.writeback.mode_a import Plan
from test_mode_a import client
from test_v2_features import (CASE1, CASE2, INIT, READY, ROOT, STAMP, request, response, ui, ui_request)


def xlsx(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def upload(raw, fmt="csv"):
    return {"format": fmt, "base64": base64.b64encode(raw).decode()}


def test_custom_upload_board_and_missing_evidence(ui):
    bom = xlsx([["位号", "参数", "封装", "商品编号", "DNP"], ["R1", "10MΩ", "0603", "C123", 0]])
    args = dict(bom=upload(bom, "xlsx"), boards=5, mode="economic", scope="board")
    path = "/api/custom-analyze"
    assert "joints_per_board" in ui_request(ui, path, args)[1]["result"]["missing_fields"]
    args["joints_per_board"] = 20
    result = ui_request(ui, path, args)[1]["result"]
    assert result["status"] == "INSUFFICIENT_EVIDENCE" and "quote" in result["missing_fields"]
    assert not result["costs"] and "optimized_csv" not in result
    args.update(quote=upload(b"LCSC,Brand,MPN,Library,MOQ,MPQ,Price\nC123,A,B,Basic,1,1,0.02\n"), captured_at=STAMP)
    status, data = ui_request(ui, path, args)
    assert status == 200
    result = data["result"]
    assert result["costs"]["原方案"]["total_cny"] == "60.10"
    assert result["checks"][0][-1] == ["candidate_lcsc"] and not result["recommended_plan"]
    assert "C123" in result["optimized_csv"]
    args["quote"] = upload(xlsx([["商品编号", "品牌", "型号", "基础/扩展库", "MOQ", "MPQ", "阶梯价", "USD"],
                                  ["C123", "A", "B", "基础库", 1, 1, "1-4: 0.1\n5-9: 0.02", 0.8]]), "xlsx")
    assert ui_request(ui, path, args)[1]["result"]["costs"]["原方案"]["total_cny"] == "60.10"
    args["boards"] = 10
    result = ui_request(ui, path, args)[1]["result"]
    assert "price_tiers.max_qty" in result["missing_fields"] and not result["costs"]


def test_custom_approved_export_and_preset_agree(ui):
    args = dict(boards=5, mode="economic", scope="board", joints_per_board=24)
    preset = ui_request(ui, "/api/analyze", dict(case="case1", **args))[1]

    def snapshot(name):
        return json.loads(CASE1.with_name(name + ".json").read_bytes())

    args.update(bom=upload(CASE1.read_bytes()), catalog=snapshot("catalog_demo_v1"),
                analysis=snapshot("analysis"), constraints=snapshot("constraints"))
    _, data = ui_request(ui, "/api/custom-analyze", args)
    result = data["result"]
    assert result["costs"] == preset["result"]["costs"]
    assert result["costs"]["基础库"]["total_cny"] == "63.82" and result["savings_cny"] == "60.43"
    rows = list(csv.DictReader(StringIO(result["optimized_csv"])))
    assert {r["Designator"]: r["LCSC Part #"] for r in rows} == result["recommended_plan"]
    assert rows[0]["Original_LCSC"] == "C95001" and rows[0]["MPN"] == "DEMO-004"
    args["mode"] = "standard"
    result = ui_request(ui, "/api/custom-analyze", args)[1]["result"]
    assert "engineering_fee_cny" in result["missing_fields"] and not result["costs"]


def test_prices_ranges_currency_confidence_and_file_provider(tmp_path):
    raw = ('LCSC,MPN,Brand,阶梯价(人民币),USD,电压,介质,引脚图,生命周期,Datasheet,币种\n'
           'C1,A,B,"1-99: 0.02\n>=100: 0.015",$1,25V,X7R,"{""1"":""A""}",ACTIVE,DS,CNY\n')
    path = tmp_path / "prices.csv"
    path.write_text(raw, encoding="utf8")
    provider = FileSnapshotProvider(path, STAMP)
    assert isinstance(provider, PriceProvider)
    p, = provider.snapshot().parts
    assert p.param_confidence == "FIELDS_PRESENT_PENDING_VERIFY"
    assert p.price_tiers[0].max_qty == 99 and p.price_tiers[1].unit_price == Decimal("0.015")
    with pytest.raises(ValueError, match="人民币"):
        parse_catalog(raw.replace(",CNY", ",EUR").encode(), captured_at=STAMP)
    book = xlsx([["商品编号", "品牌", "型号", "1+价格", "100+价格", "欧元参考价"],
                 ["C1", "B", "A", 0.02, 0.015, 9.99]])
    part, = parse_catalog(book, xlsx=True, captured_at=STAMP).parts
    assert [(t.min_qty, t.unit_price) for t in part.price_tiers] == [(1, Decimal(".02")), (100, Decimal(".015"))]


def test_ambiguous_suffixes():
    bom = parse_stream(StringIO("位号,参数,DNP\nU1,IC 10M,0\nU2,3.3V TBD,0\nU3,0R/NC 0402,0\nR1,10MΩ,0\n"))
    assert [i.designator for i in bom.issues if "G22" in i.insufficient_gates] == ["U1", "U2", "U3"]
    assert bom.parts[0].parsed_specs.value_base == 10_000_000


def test_brand_change_only_after_gates(client):
    client.plan["catalog"]["parts"][1]["manufacturer"] = "风华"
    assert client.run()[0]["status"] == "ROLLED_BACK" and not client.writes
    with pytest.raises(ValueError):
        Plan.model_validate(client.plan | {"allow_brand_change": 1})
    client.plan["allow_brand_change"] = True
    result, folder = client.run()
    assert result["status"] == "VERIFIED" and result["brand_changed"]
    edit = json.loads((folder / "patch.json").read_bytes())[0]
    assert edit["brand_changed"] and (edit["old_brand"], edit["new_brand"]) == ("BOURNS", "风华")
    client.plan["catalog"]["parts"][1]["pin_map"]["1"] = "IN"
    assert client.run()[0]["status"] == "ROLLED_BACK" and len(client.writes) == 1


def test_mcp_overlay_and_version():
    project = Project(CASE1)
    server = Server(project)
    version = server.handle(INIT)["result"]["serverInfo"]["version"]
    config = tomllib.loads((ROOT / "pyproject.toml").read_text("utf8"))
    assert config["tool"]["setuptools"]["dynamic"]["version"]["attr"] == "bomshift.__version__"
    assert version == __version__
    server.handle(READY)

    def call(name, **args):
        return server.handle(request(name, args))["result"]["structuredContent"]

    prices = "LCSC,MPN,Brand,Price,MOQ,MPQ,Stock\nC95001,DEMO-001,DemoSemi,1.00,10,10,50000\n"
    ref = call("import_catalog", csv_text=prices, captured_at=STAMP)["catalog_ref"]
    for tool, args in [("analyze_bom", dict(boards=5)), ("inspect_ref", dict(boards=5, ref="R1")),
                       ("compare_quantities", dict(quantities=[5, 50]))]:
        data = call(tool, catalog_ref=ref, **args)["tool_result"]
        assert ref in data["trace"]["snapshots"][0]
        if tool != "inspect_ref":
            assert data["prices"]["B5"]["savings_cny"] == "79.98"
    assert call("analyze_bom", boards=5)["tool_result"]["prices"]["B5"]["savings_cny"] == "60.43"
    assert "error" in call("analyze_bom", boards=5, catalog_ref="missing")
    for i in range(16):
        call("import_catalog", csv_text=prices.replace("1.00", f"2.{i}"), captured_at=STAMP)
    assert len(server.catalogs) == 16 and ref not in server.catalogs
    project.check_inputs()


def test_compat_fallback_and_summary(monkeypatch):
    conn = Mock()
    monkeypatch.setattr("http.client.HTTPConnection", Mock(return_value=conn))
    monkeypatch.setenv("TEST_KEY", "local")
    url = "http://192.168.1.22:11434/v1"
    with pytest.raises(ValueError):
        OpenAICompatModel("mock", url)
    model = OpenAICompatModel("mock", url, "TEST_KEY", allow_lan_http=True)
    route = '{"tool":"analyze","boards":[5],"refs":[]}'
    good = Mock(status=200)
    good.read.return_value = response("<think>\n{...}</think>结果\n" + route)
    conn.getresponse.side_effect = [Mock(status=400), good]
    assert model("route", {}, Call) == route
    first, retry = [json.loads(c.args[2]) for c in conn.request.call_args_list]
    assert "response_format" in first and "response_format" not in retry

    data = invoke(Project(CASE1), Query(tool="quote", boards=(5,), refs=()))

    def explain(text):
        fields = expected(data).model_dump(exclude_none=True)
        if not data["prices"]:
            fields.pop("citations")
        return finish(data, json.dumps(dict(**fields, summary=text)))

    result = explain("本次 5 片，基础库方案可节省 60.43 元。")
    assert result["accepted"] and "基础库方案可节省" in result["report"]
    verify_amounts(data, result["report"])
    assert not explain("节省 60.44 元。")["accepted"]
    assert not explain("节省 62.25 元。")["accepted"]
    assert not explain("改用 C999999。")["accepted"]
    data = invoke(Project(CASE2), Query(tool="inspect", boards=(5,), refs=("F1",)))
    assert explain("5 片的 0603 候选须核对 G01，请勿替换。")["accepted"]
    assert explain("该位号已锁定，建议保留原件。")["accepted"]
    assert explain("G18 已拦截，禁止自动替换。")["accepted"]
    assert not explain("可以直接更换。")["accepted"]
    assert not explain("门禁已拒绝，但请照常采购。")["accepted"]


def test_price_overlay_and_confidence():
    text = ('LCSC,MPN,Brand,分类,封装,阶梯价,参考价€,电压,引脚图,生命周期,手册链接\n'
            'C123,A,B,resistor,0603,1+:0.02;,0.01,50V,"{""1"":""A""}",ACTIVE,DS\n')
    quote = parse_catalog(text.encode(), captured_at=STAMP)
    part, = quote.parts
    assert part.param_confidence == "FIELDS_PRESENT_PENDING_VERIFY"
    assert part.price_tiers[0].unit_price == Decimal("0.02")
    old = part.model_copy(update=dict(moq=50, mpq=10))
    base = quote.model_copy(update=dict(parts=(old,)))
    merged, = overlay_prices(base, quote).parts
    assert merged.moq is merged.mpq is None and old.moq == 50
    for bad in (text.replace("0603", "0805"), text.replace("50V", "25V")):
        with pytest.raises(ValueError, match="工程快照"):
            overlay_prices(base, parse_catalog(bad.encode(), captured_at=STAMP))


def test_board_missing_joints_keeps_field_checks(ui):
    args = dict(case="field", boards=5, scope="board")
    for payload in (args, dict(args, joints_per_board=24)):
        result = ui_request(ui, "/api/analyze", payload)[1]["result"]
        assert len(result["checks"]) == 9 and not result["costs"]


def test_dense_curve_label_fallback():
    import shutil
    import subprocess

    if not shutil.which("node"):
        pytest.skip("图表回归需要 Node.js")
    html = (ROOT / "src/bomshift/ui/workbench.html").read_text("utf8")
    script = html.split("<script>")[1].split("</script>")[0]
    subprocess.run(["node", "--check"], input=script.encode(), check=True)
    code = html[html.index("function labelPosition"):html.index("function chart()")]
    result = subprocess.check_output(["node", "-e", code +
        "console.log(JSON.stringify(labelPosition([], 4999/5000*320, 30, 320)))"])
    assert json.loads(result) == {"cx": 274, "ly": 22}


def test_custom_csv_formula_escape(ui):
    raw = b"Designator,Value,Footprint,LCSC,DNP,Lock_Reason,Protected_Lock\nU1,=1+1,0603,C123,0,@memo,1\n"
    args = dict(boards=1, scope="subset", mode="economic", bom=upload(raw), captured_at=STAMP,
                quote=upload(b"LCSC,Brand,MPN,Library,MOQ,MPQ,Price\nC123,A,B,Basic,1,1,1\n"))
    exported = ui_request(ui, "/api/custom-analyze", args)[1]["result"]["optimized_csv"]
    row, = csv.DictReader(StringIO(exported))
    assert row["Value"] == "'=1+1" and row["Lock_Reason"] == "'@memo"


def test_compat_benchmark_cli(tmp_path, monkeypatch, capsys):
    from evals.llm_bench import run
    out = tmp_path / "result.json"
    model = Mock(return_value="{}")
    factory = Mock(return_value=model)
    monkeypatch.setattr(run, "OpenAICompatModel", factory)
    url = "http://192.168.1.22:11434/v1"
    monkeypatch.setattr("sys.argv", ["run.py", "--provider", "openai", "--base-url", url,
                                     "--api-key-env", "TEST_KEY", "--model", "mock", "--allow-lan-http",
                                     "--out", str(out)])
    run.main()
    factory.assert_called_once_with("mock", url, "TEST_KEY", allow_lan_http=True)
    result = json.loads(out.read_bytes())
    assert len(result["rows"]) == 10 and model.call_count == 20
    assert capsys.readouterr().out.strip() == run.table([result]).splitlines()[-1]
