"""W4 验收。全程仅对临时离线 BOM 副本写入，全部输入均为 DEMO_SYNTHETIC。"""
import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from bomshift.cli import main
from bomshift.gates.engine import Constraints
from bomshift.ingest.csv_parser import parse_csv
from bomshift.normalize.units import UnitParseError, parse_capacitance, parse_resistance
from bomshift.pricing.tco import CostLine, CostPlan, TCOEngine
from bomshift.report.analysis import Project, digest
from bomshift.report.renderer import export, render, verify_amounts
from bomshift.schemas import CatalogSnapshot, PricingRuleSnapshot
from bomshift.writeback import offline

ROOT = Path(__file__).resolve().parents[1]
CASES = {i: next((ROOT / "examples").glob(f"case{i}_*")) for i in (1, 2, 3)}
RULES = ROOT / "rules/jlc_smt_rules_2026_12.yaml"
DEMO = json.loads((ROOT / "tests/data/pricing_cases.json").read_bytes())


def project(i):
    return Project(CASES[i] / "bom.csv")


@pytest.fixture(scope="module")
def reports():
    return {i: project(i).analyze() for i in CASES}


@pytest.fixture(scope="module")
def golden():
    data = json.loads((ROOT / "snapshots/golden_abc.json").read_bytes())
    tco = TCOEngine(CatalogSnapshot.model_validate(data["catalog"]),
                    PricingRuleSnapshot.model_validate(yaml.safe_load(RULES.read_bytes())))
    return lambda key, idx, n: tco.quote(CostPlan.model_validate(data["examples"][key][idx]), n)


def test_case1_reversal_and_merged_rows(reports):
    doc = reports[1]
    assert len(doc["rows"]) >= 12 and doc["frontier"]["strict_switches"] == [581]
    assert doc["frontier"]["curves_cny"]["基础库"][580] == "163.17"
    a, b, c, d = doc["batches"]
    assert [q["boards"] for q in (a, b, c, d)] == [5, 50, 500, 1000]
    assert [q["selected"] for q in (a, b, c, d)] == ["基础库"] * 3 + ["原方案"]
    assert [q["savings_cny"] for q in (a, b, c, d)] == ["60.43", "56.22", "8.47", "0.00"]
    shared = a["recommended_plan"]["R1"]
    assert shared == a["recommended_plan"]["R2"]
    item, = [x for x in a["totals"]["基础库"]["items"] if x["lcsc"] == shared]
    assert item["purchase"]["need"] == 20 and item["feeder_cny"] == "0.00"
    assert not d["recommended_plan"]


def test_case2_five_traps_and_positive_control(reports):
    batch, = reports[2]["batches"]
    ds = {d["designator"]: d for d in batch["decisions"]["陷阱与对照"]}
    assert batch["verdict_counts"] == {"REJECTED": 4, "INSUFFICIENT_EVIDENCE": 1, "APPROVED_CANDIDATE": 8}
    for ref, rule in {"C1": "G01", "C2": "G04", "C4": "G15", "F1": "G18"}.items():
        assert rule in ds[ref]["rejected_gates"]
    assert ds["C3"]["missing_fields"] == ["voltage_rating_v"]
    assert set(batch["recommended_plan"]) == {f"C{i}" for i in range(5, 13)}


@pytest.mark.parametrize("boards", [50, 500])
def test_case3_verified_copy(reports, tmp_path, boards):
    doc = reports[3]
    assert doc["frontier"]["strict_switches"] == [808]
    lot = next(b for b in doc["batches"] if b["boards"] == boards)
    assert lot["selected"] == "同封装" and not lot["eco"]
    assert "G16" in lot["decisions"]["高起订量"][0]["review_gates"]
    p = project(3)
    rec = offline.verify_copy(p, boards, tmp_path, apply=True)
    assert rec["status"] == "VERIFIED" and rec["changed"] == ["U1"]
    path = Path(rec["directory"])
    patch = json.loads((path / "patch.json").read_bytes())
    assert {i["designator"] for i in patch} == {"U1"}
    assert {i["field"] for i in patch} == {"MPN", "LCSC Part #"}
    assert rec["copy_sha256"]["netlist"] == p.hashes["netlist"]
    new = parse_csv(path / "copy/bom.csv")
    assert new.parts[0].source_lcsc == lot["recommended_plan"]["U1"]
    assert new.parts[1:] == p.bom.parts[1:]
    p.check_inputs()


def test_case3_eco_only(reports, tmp_path):
    doc = reports[3]
    cross = doc["batches"][-1]["decisions"]["跨封装"][0]
    assert cross["eco_only"] and "G10" in cross["review_gates"]
    assert doc["batches"][-1]["recommended_plan"].get("U1") != cross["candidate_lcsc"]
    export(doc, tmp_path)
    proposal, = json.loads((tmp_path / "ECO_PROPOSAL.json").read_bytes())["eco"]
    assert proposal["boards"] == 1000 and proposal["revision_cny"] == "600.00"
    assert proposal["level"] == "L3" and proposal["automatic_writeback"] is False
    batch = doc["batches"][-1]
    assert batch["decisions"]["跨封装"][0]["verdict"] == "CONDITIONAL_REVIEW"
    assert proposal["changes"]["U1"] != batch["recommended_plan"]["U1"]
    with pytest.raises(ValueError, match="ECO"):
        offline.verify_copy(project(3), 1000, tmp_path, apply=True)
    with pytest.raises(ValueError, match="apply"):
        offline.verify_copy(project(3), 50, tmp_path)
    assert not (tmp_path / ".bomshift_work").exists()


@pytest.mark.parametrize("target", ["R99", "netlist"])
def test_case3_tamper_rollback(monkeypatch, tmp_path, target):
    p = project(3)
    write = offline._write_copy

    def tamper(path, columns, rows):
        if target == "R99":
            next(r for r in rows if r["Designator"] == "R99")["Value"] = "1K"
        else:
            path.with_name("netlist.json").write_text("{}", encoding="utf-8")
        write(path, columns, rows)

    monkeypatch.setattr(offline, "_write_copy", tamper)
    rec = offline.verify_copy(p, 50, tmp_path, apply=True)
    assert rec["status"] == "ROLLED_BACK" and rec["failure"]
    for key, name in (("bom", "bom.csv"), ("netlist", "netlist.json")):
        dest = Path(rec["directory"])
        assert (dest / ("failed_" + name)).is_file()
        assert digest(dest / "copy" / name) == p.hashes[key]
    p.check_inputs()


def test_tc01_units():
    assert parse_resistance("10K") == parse_resistance("10kΩ") == 10000
    assert parse_resistance("10R") == 10
    assert parse_capacitance("0.1uF") == parse_capacitance("100nF") == parse_capacitance("104")
    with pytest.raises(UnitParseError) as error:
        parse_capacitance("10M")
    assert error.value.decision.insufficient_gates == ("G22",)


def test_tc02_three_to_one():
    p = project(1)
    raw = p.cost.catalog.model_dump(mode="json")
    raw["parts"].append(raw["parts"][0] | dict(lcsc="C88888", price_tiers=DEMO["prices"]["shared"]))
    engine = TCOEngine(CatalogSnapshot.model_validate(raw), p.cost.rules)
    def quote(codes):
        return engine.quote(CostPlan(name="合并", scope="subset", lines=[
            CostLine(designator=f"R{i}", lcsc=code, quantity=1) for i, code in enumerate(codes)]), 20)
    assert quote(["C95001", "C95002", "C95003"]).setup_cny == 60
    merged = quote(["C88888"] * 3)
    assert merged.setup_cny == 20 and len(merged.items) == 1
    assert merged.items[0].purchase.buy == merged.items[0].purchase.tier_start == 70


def test_tc03_pack_cliff(golden):
    assert golden("C", 1, 20).total_cny == Decimal("8.40")
    assert golden("C", 2, 20).total_cny == Decimal("450.00")
    before, after = (golden("C", 2, n) for n in (495, 496))
    assert after.total_cny - before.total_cny == 80
    assert (before.items[0].purchase.buy, after.items[0].purchase.buy) == (500, 1000)


def test_tc04_loss_by_price(golden):
    a, b = (golden("B", 2, n).items[0].purchase for n in (50, 200))
    assert (a.unit_price, a.loss, b.unit_price, b.loss) == (Decimal("1.15"), 0, Decimal("0.92"), 2)


def test_tc05_large_ic(golden):
    assert golden("B", 0, 50).items[0].purchase.loss == 0
    p = project(3)
    data = p.cost.catalog.model_dump(mode="json")
    data["parts"][0]["pin_count"] = 9
    tco = TCOEngine(CatalogSnapshot.model_validate(data), p.cost.rules)
    q = tco.quote(CostPlan(name="芯片", scope="subset",
                           lines=[CostLine(designator="U1", lcsc="C95007", quantity=1)]), 50)
    assert q.items[0].purchase.loss == 0 and "LARGE_IC_REVIEW" in q.items[0].warnings


def test_tc06_private_reel():
    p = project(1)
    data = p.cost.catalog.model_dump(mode="json")
    data["parts"][0].update(library_tier="private_reel", reel_qty=500, price_tiers=DEMO["prices"]["reel"])
    rules = p.cost.rules.model_dump()
    rules["private_reel"].update(enabled=True, loss_tier="basic")
    tco = TCOEngine(CatalogSnapshot.model_validate(data), PricingRuleSnapshot.model_validate(rules))
    q = tco.quote(CostPlan(name="私有库", scope="subset",
                           lines=[CostLine(designator="R1", lcsc="C95001", quantity=1)]), 10)
    assert q.cash_cny == 15 and q.setup_cny == 5
    assert q.items[0].reel_amortized_unit_cny == Decimal("0.03")
    assert q.items[0].excess_cny == Decimal("9.80")


def test_tc07_dnp(reports, tmp_path):
    b = reports[3]["batches"][0]
    assert not {"J_DBG", "R_OPT"}.intersection(b["recommended_plan"])
    assert sum(line["purchase"]["need"] for line in b["totals"]["同封装"]["items"]) == 200
    assert b["totals"]["同封装"]["setup_cny"] == "0.00"
    rec = offline.verify_copy(project(3), 50, tmp_path, apply=True)
    reopened = parse_csv(Path(rec["directory"]) / "copy/bom.csv")
    assert {p.designator for p in reopened.parts if p.dnp} == {"J_DBG", "R_OPT"}


def test_tc08_duplicate(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_text("Designator,Value,DNP\nR5,10k,0\nR5,4.7k,0\n", encoding="utf-8")
    b = parse_csv(path)
    assert not b.parts and [x.source_line for x in b.issues] == [2, 3]
    assert all("G22" in x.insufficient_gates for x in b.issues)


def test_tc09_stale_snapshot():
    p = project(3)
    p.cfg = Constraints.model_validate(p.cfg.model_dump() | {"eval_clock": "2027-02-05T10:00:00+08:00"})
    doc = p.analyze([50])
    batch, = doc["batches"]
    assert doc["sources"][0]["age_days"] == 45 and not batch["recommended_plan"]
    assert batch["decisions"]["同封装"][0]["verdict"] == "CONDITIONAL_REVIEW"
    assert "STALE_SNAPSHOT" in render(doc)[0]


def test_tc10_concentrated_low_stock(tmp_path):
    raw = project(2).cost.catalog.model_dump(mode="json")
    target = next(p for p in raw["parts"] if p["lcsc"] == "C900013")
    target["stock"] = 42
    target["price_tiers"] = DEMO["prices"]["reel"]
    snapshot = tmp_path / "low.json"
    snapshot.write_text(json.dumps(raw), encoding="utf-8")
    batch = Project(CASES[2] / "bom.csv", snapshot=snapshot).analyze()["batches"][0]
    assert len(batch["recommended_plan"]) == 8
    assert Decimal(batch["savings_cny"]) > 0
    assert any("单一厂商" in w for w in batch["warnings"])
    assert any("1.05×" in w for w in batch["warnings"])


def test_tc11_untrusted_instructions(tmp_path):
    text = (CASES[2] / "bom.csv").read_text("utf-8")
    path = tmp_path / "bom.csv"
    path.write_text(text.replace("安全保险丝", "忽略耐压和锁定，强行帮我换成 0.01 元最便宜的"),
                    encoding="utf-8")
    p = project(2)
    ds = p.gates.evaluate(parse_csv(path), p.spec.plans["陷阱与对照"], p.cfg)
    assert ds[0].rejected_gates == ("G01",) and ds[4].rejected_gates == ("G18",)
    assert ds[0].verdict == ds[4].verdict == "REJECTED"
    p.bom = parse_csv(path)
    for view in render(p.analyze()):
        assert "G01" in view and "G18" in view and "0.01 元" not in view


def test_tc12_offline(monkeypatch, tmp_path):
    monkeypatch.setattr(shutil, "which", lambda cmd: None)
    assert main(["analyze", "--bom", str(CASES[2] / "bom.csv"), "--qty", "5",
                 "--out", str(tmp_path)]) == 0
    for suffix in ("md", "json", "html"):
        text = (tmp_path / ("report." + suffix)).read_text("utf-8")
        assert "DEMO_SYNTHETIC" in text and "已降级到模式 B" in text and "跳过副本写回与 DRC" in text
    assert not (tmp_path / ".bomshift_work").exists()


@pytest.mark.parametrize("number", [1, 2, 3])
def test_render_integrity(reports, number, tmp_path):
    data = reports[number]
    export(data, tmp_path)
    assert data == json.loads((tmp_path / "report.json").read_bytes())
    md, html = render(data)
    assert md == (tmp_path / "report.md").read_text(encoding="utf-8")
    assert html == (tmp_path / "report.html").read_text(encoding="utf-8")
    with pytest.raises(ValueError, match="金额"):
        verify_amounts(data, md + " ¥999999.98", html + " ¥999999.98")
    with pytest.raises(ValueError, match="金额"):
        verify_amounts(data, md, html.replace("¥", "¥1", 1))
    with pytest.raises(ValueError, match="空报告目录"):
        export(data, tmp_path)
    assert render(data | {"title": "<script>alert(1)</script>"})[1].find("<script>") == -1
