"""手册 §5.3。期望值直接摘自给定手算表，绝不调用被测代码生成预期。"""

import json
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from bomshift.pricing.optimizer import Segment, scan_frontier
from bomshift.pricing.tco import CostPlan, TCOEngine
from bomshift.schemas import CatalogSnapshot, PricingRuleSnapshot, SourceType

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def golden():
    raw = json.loads((ROOT / "snapshots/golden_abc.json").read_bytes())
    catalog = CatalogSnapshot.model_validate(raw["catalog"])
    rules = PricingRuleSnapshot.model_validate(
        yaml.safe_load((ROOT / "rules/jlc_smt_rules_2026_12.yaml").read_bytes()))
    assert catalog.source_type == rules.source_type == SourceType.DEMO_SYNTHETIC
    return TCOEngine(catalog, rules), {
        name: tuple(CostPlan.model_validate(p) for p in case) for name, case in raw["examples"].items()
    }


@pytest.mark.parametrize(("n", "old", "basic", "delta"), [
    (5, "62.25", "1.82", "60.43"), (50, "72.02", "15.80", "56.22"),
    (500, "148.47", "140.00", "8.47"), (580, "162.55", "162.40", "0.15"),
    (581, "163.02", "163.17", "-0.15"), (1000, "236.47", "280.00", "-43.53"),
])
def test_a(golden, n, old, basic, delta):
    engine, plans = golden
    a, b = (engine.quote(p, n) for p in plans["A"])
    assert (a.total_cny, b.total_cny, a.total_cny - b.total_cny) == tuple(map(Decimal, (old, basic, delta)))
    assert a.setup_cny == Decimal("60") and b.setup_cny == 0
    assert a.engineering_cny == a.stencil_cny == a.solder_cny == 0
    if n == 5:
        assert [i.purchase.buy for i in a.items] == [30, 40, 20]
        assert [i.buy_cny for i in a.items] == list(map(Decimal, ["0.45", "1.00", "0.80"]))
        assert [i.buy_cny for i in b.items] == list(map(Decimal, ["0.36", "0.96", "0.50"]))
    if n == 500:
        assert [i.buy_cny for i in a.items] == list(map(Decimal, ["18.09", "48.16", "22.22"]))
        assert [i.buy_cny for i in b.items] == list(map(Decimal, ["26.00", "75.00", "39.00"]))


@pytest.mark.parametrize(("n", "old", "basic", "cross"), [
    (5, "32.00", "10.75", "631.50"), (50, "140.00", "107.50", "677.50"),
    (500, "845.00", "775.00", "1011.56"), (807, None, "1250.85", "1251.02"),
    (808, None, "1252.40", "1251.80"),
])
def test_b(golden, n, old, basic, cross):
    engine, plans = golden
    a, b, c = (engine.quote(p, n) for p in plans["B"])
    if old is not None:
        assert a.total_cny == Decimal(old)
    assert b.total_cny == Decimal(basic)
    assert c.total_cny == Decimal(cross)
    assert "G10_L3_ECO_ONLY" in c.warnings
    if n == 500:
        assert c.items[0].purchase.buy == 502


@pytest.mark.parametrize(("n", "loss", "ambiguous"), [
    (50, 0, False), (98, 0, True), (99, 0, True), (100, 2, False),
    (200, 2, False), (498, 2, False),
])
def test_b_loss(golden, n, loss, ambiguous):
    engine, plans = golden
    item = engine.quote(plans["B"][2], n).items[0]
    assert item.purchase.loss == loss
    assert item.purchase.ambiguous == ambiguous
    assert ("MULTIPLE_LOSS_FIXED_POINTS" in item.warnings) == ambiguous
    assert 1 <= item.purchase.iterations <= 5
    if n == 498:
        assert item.purchase.iterations == 2 and item.purchase.buy == 500


@pytest.mark.parametrize(("n", "old", "basic", "cross"), [
    (20, None, "8.40", "450.00"), (264, "95.04", "95.04", None),
    (265, "95.32", "95.40", None), (495, None, None, "450.00"),
    (496, None, None, "530.00"), (4455, "1090.16", None, "1090.00"),
    (4496, "1100.00", None, "1170.00"),
])
def test_c(golden, n, old, basic, cross):
    engine, plans = golden
    for plan, expected in zip(plans["C"], (old, basic, cross), strict=True):
        if expected is not None:
            assert engine.quote(plan, n).total_cny == Decimal(expected)


@pytest.mark.parametrize(("case", "points"), [("A", (581,)), ("B", (808,))])
def test_frontier_ab(golden, case, points):
    engine, plans = golden
    result = scan_frontier(engine, plans[case], 1, 5000)
    assert result.switches == result.strict_switches == points
    assert result.segments[0].winner == "basic"
    assert result.segments[1].winner == ("original" if case == "A" else "cross")
    if case == "B":
        assert any(e.boards == 100 and "LOSS" in e.changes for e in result.events)


def test_frontier_c_tie_reversals_and_jumps(golden):
    engine, plans = golden
    result = scan_frontier(engine, plans["C"][::-1], 1, 5000)
    assert result.switches == (264, 4455, 4496, 4788, 4996)
    assert result.strict_switches == (265, 4455, 4496, 4788, 4996)
    assert result.segments == (
        Segment(1, 263, "basic", ()), Segment(264, 264, "original", ("basic",)),
        Segment(265, 4454, "original", ()), Segment(4455, 4495, "cross", ()),
        Segment(4496, 4787, "original", ()), Segment(4788, 4995, "cross", ()),
        Segment(4996, 5000, "original", ()),
    )
    jump, = [e for e in result.events if e.plan == "cross" and e.boards == 496]
    assert "PACK_JUMP" in jump.changes and "MOQ_EXIT" in jump.changes
    assert (jump.buy_before, jump.buy_after) == (500, 1000)
    assert jump.item_delta_cny == jump.plan_delta_cny == Decimal("80.00")
