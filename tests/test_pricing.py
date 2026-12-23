"""DEMO_SYNTHETIC。独立验证计费守恒、限额、门禁与跨行全局最优。"""

import json
from decimal import Decimal, ROUND_DOWN, localcontext
from itertools import product
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st
import yaml
from pydantic import ValidationError

from bomshift.gates.engine import Constraints, GateEngine
from bomshift.ingest.csv_parser import ParsedBom, parse_csv
from bomshift.pricing.optimizer import _assignments, optimize, scan_frontier
from bomshift.pricing.tco import CostLine, CostPlan, PricingError, TCOEngine, solve_purchase
from bomshift.schemas import CatalogPart, CatalogSnapshot, PricingRuleSnapshot, Verdict

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "examples/case2_trap_rejection"
DATA = json.loads((ROOT / "tests/data/pricing_cases.json").read_bytes())
TEMPLATE = json.loads((CASE / "catalog_demo_v1.json").read_bytes())["parts"][5]


def part(code="C101", price="independent", **kwargs):
    data = TEMPLATE | {"lcsc": code, "price_tiers": DATA["prices"][price]} | kwargs
    return CatalogPart.model_validate(data)


def catalog(*parts):
    return CatalogSnapshot(parts=parts, **{k: DATA[k] for k in (
        "snapshot_id", "captured_at", "source_type", "currency")})


@pytest.fixture
def rates():
    return yaml.safe_load((ROOT / "rules/jlc_smt_rules_2026_12.yaml").read_bytes())


def engine(rates, *parts, **kwargs):
    return TCOEngine(catalog(*parts), PricingRuleSnapshot.model_validate(rates), **kwargs)


def line(ref="C1", code="C101", qty=1, dnp=False):
    return CostLine(designator=ref, lcsc=code, quantity=qty, dnp=dnp)


def plan(*lines, **kwargs):
    return CostPlan(name="test", lines=lines or (line(),), **({"scope": "subset"} | kwargs))


def test_board_cost_decomposition_and_missing_rates(rates):
    rates["order_mode"] = "standard"
    p = part(library_tier="extended")
    config = plan(scope="board", joints_per_board=5, cross_package=True,
                  revision_profile=DATA["revision"], extra_fixed_cny=DATA["extra_fixed_cny"],
                  extra_per_board_cny=DATA["extra_per_board_cny"])
    with pytest.raises(PricingError):
        engine(rates, p).quote(config, 20)
    rates["modes"]["standard"].update(DATA["standard"])
    tco = engine(rates, p)
    q = tco.quote(config, 20)
    assert q.engineering_cny == 75 and q.stencil_cny == 15
    assert q.revision_cny == 350 and q.extra_cny == 5
    assert q.solder_cny == 7 and tco.quote(config, 19).solder_cny == Decimal("9.50")
    assert q.buy_cny == Decimal("9.60") and q.setup_cny == 8
    assert q.cash_cny == q.total_cny == Decimal("469.60")
    assert q.unit_cny == Decimal("23.48")
    with pytest.raises(PricingError):
        tco.quote(plan(cross_package=True), 1)


def test_moq_mpq_and_salvage(rates):
    p = part(moq=13, mpq=10)
    cash = engine(rates, p).quote(plan(), 1)
    assert cash.items[0].purchase.buy == 13
    assert cash.total_cny == cash.cash_cny == Decimal("5.20")
    assert cash.salvage_cny == 0 and cash.items[0].excess_cny == Decimal("4.80")
    reuse = engine(rates, p, alpha="0.5").quote(plan(), 14)
    assert reuse.items[0].purchase.buy == 20 and reuse.items[0].purchase.excess == 6
    assert reuse.cash_cny == 8 and reuse.salvage_cny == Decimal("1.20")
    assert reuse.total_cny == Decimal("6.80")


@pytest.mark.parametrize("alpha", ["-0.01", "1.01", float("0.2"), True, "NaN"])
def test_bad_salvage(rates, alpha):
    with pytest.raises(ValidationError):
        engine(rates, part(), alpha=alpha)


def test_round_per_unique_lcsc_not_per_row(rates):
    tco = engine(rates, part(price="half_cent"))
    with localcontext() as ctx:
        ctx.rounding, ctx.prec = ROUND_DOWN, 2
        assert tco.quote(plan(), 1).total_cny == Decimal("0.01")
        quote = tco.quote(plan(line(), line("C2"), line("C3", "C404", 50, True)), 1)
        assert quote.total_cny == Decimal("0.01")
        assert quote.items[0].purchase.need == 2 and len(quote.items) == 1


def test_reel_requires_opt_in_and_loss_policy(rates):
    r = part(price="reel", library_tier="private_reel", reel_qty=500, mpq=10)
    with pytest.raises(PricingError):
        engine(rates, r).quote(plan(), 10)
    rates["private_reel"]["enabled"] = True
    with pytest.raises(PricingError):
        engine(rates, r).quote(plan(), 10)
    rates["private_reel"]["loss_tier"] = "basic"
    tco = engine(rates, r)
    quote = tco.quote(plan(), 10)
    item, = quote.items
    assert item.purchase.buy == 500 and item.purchase.excess == 490
    assert item.excess_cny == Decimal("9.80") and item.feeder_cny == 5
    assert item.reel_amortized_unit_cny == Decimal("0.03")
    assert quote.cash_cny == quote.total_cny == 15
    assert tco.quote(plan(), 501).items[0].purchase.buy == 1000


def test_missing_or_unstable_never_returns_estimate(rates):
    for p in (part(moq=None), part(mpq=None), part(price="no_price"), part(price_tiers=None),
              part(library_tier="extended", pin_count=None),
              part(library_tier="extended", price="oscillating")):
        with pytest.raises(PricingError):
            engine(rates, p).quote(plan(), 95)


@pytest.mark.parametrize(("pins", "price", "expected", "review"), [
    (2, "mid", 4, False), (8, "one", 0, False), (8, "mid", 4, False), (9, "mid", 0, True),
])
def test_price_boundary(rates, pins, price, expected, review):
    p = part(library_tier="extended", pin_count=pins, price=price)
    result = solve_purchase(p, 10, PricingRuleSnapshot.model_validate(rates))
    assert result.loss == expected and result.review == review


def test_dedup_and_conservation_500_inputs(rates):
    tco = engine(rates, part(library_tier="extended", price="shared", moq=10, mpq=10), alpha="0.35")

    @settings(max_examples=500, derandomize=True, database=None, deadline=None)
    @given(st.integers(1, 60), st.integers(1, 60), st.integers(1, 60))
    def invariants(a, b, n):
        q = tco.quote(plan(line(qty=a), line("C2", qty=b)), n)
        assert q == tco.quote(plan(line(qty=a + b)), n)
        assert q.setup_cny == 20
        assert q.buy_cny == sum(item.buy_cny for item in q.items)
        assert q.total_cny == q.buy_cny + q.setup_cny - q.salvage_cny >= 0
        item, = q.items
        assert item.purchase.buy == item.purchase.need + item.purchase.loss + item.purchase.excess
        assert item.excess_cny >= item.salvage_cny >= 0

    invariants()


def inputs():
    rows = [r for r in parse_csv(CASE / "bom.csv").parts if r.designator in {"C5", "C6", "C7"}]
    parts = tuple(r.model_copy(update={"source_lcsc": f"C10{i}"}) for i, r in enumerate(rows, 1))
    bom = ParsedBom(parts=parts, issues=())
    cfg = Constraints.model_validate(json.loads((CASE / "constraints.json").read_bytes()) | {"boards": 20})
    shared = part("C104", "shared", library_tier="extended")
    bad = part("C105", "free", eol_status="EOL")
    return bom, cfg, GateEngine(catalog(part(), part("C102"), part("C103"), shared, bad))


@pytest.mark.parametrize("overlap,fixed", [(False, False), (True, False), (True, True)])
def test_g20_pruning_matches_exhaustive(overlap, fixed):
    bom, cfg, _ = inputs()
    parts = {p.designator: p for p in bom.parts}
    refs = sorted(parts)
    groups = {"A": {"C5", "C6"}}
    if overlap:
        groups["B"] = {"C6", "C7"}
    options = {r: (p.source_lcsc, "C104", "C105") for r, p in parts.items()}
    if fixed:
        options["C7"] = options["C7"][:1]
    brute = []
    for codes in product(*(options[r] for r in refs)):
        plan = {r: v for r, v in zip(refs, codes, strict=True) if v != parts[r].source_lcsc}
        if all(not group.intersection(plan) or group.issubset(plan) for group in groups.values()):
            brute.append(tuple(plan.items()))
    actual = [tuple(x.items()) for x in _assignments(refs, parts, options, groups, cfg)]
    assert sorted(actual) == sorted(brute)


def test_100_group_members_only_two_assignments():
    from evals.llm_bench.benchmark import measure
    result = measure()
    assert result["refs"] == 100 and result["group_count"] == 1
    assert result["evaluated"] == 2


def test_joint_optimum_beats_greedy_and_rejects_free_eol():
    bom, cfg, gates = inputs()
    choices = {p.designator: ("C104", "C105") for p in bom.parts}
    for ref in choices:
        assert not optimize(gates, bom, {ref: choices[ref]}, cfg).replacements
    result = optimize(gates, bom, choices, cfg)
    assert result.clusters == 1 and result.evaluated == 27
    assert result.replacements == {ref: "C104" for ref in choices}
    assert all(d.verdict == Verdict.APPROVED_CANDIDATE and d.benefit == "cost" for d in result.decisions)
    assert result.baseline.total_cny == 24 and result.optimum.total_cny == Decimal("23.50")
    assert result.savings_cny == Decimal("0.50")
    item, = result.optimum.items
    assert item.purchase.need == 60 and item.purchase.buy == item.purchase.tier_start == 70
    assert item.feeder_cny == 20 and item.purchase.iterations == 2


def test_pair_and_stale_never_recommended():
    bom, cfg, gates = inputs()
    choices = {p.designator: ("C104",) for p in bom.parts}
    for changes in ({"eval_clock": "2027-02-15T10:00:00Z"}, {"locked_refs": ["C5"]},
                    {"groups": {"G": ["C5", "C6", "C7", "C8"]}}):
        blocked = Constraints.model_validate(cfg.model_dump() | changes)
        assert not optimize(gates, bom, choices, blocked).replacements


def test_independent_clusters_match_exhaustive_search():
    bom, cfg, gates = inputs()
    parts = gates.catalog.parts + (part("C106", "reel"), part("C107", "mid"))
    gates = GateEngine(catalog(*parts))
    choices = {"C5": ("C106",), "C6": ("C106",), "C7": ("C107",)}
    result = optimize(gates, bom, choices, cfg, joints_per_board=6)
    assert result.clusters == 2 and result.evaluated == 6
    tco = TCOEngine(gates.catalog, gates.rules)
    combos = product(*[(p.source_lcsc, *choices[p.designator]) for p in bom.parts])
    totals = []
    for codes in combos:
        lines = [line(p.designator, code) for p, code in zip(bom.parts, codes, strict=True)]
        totals.append(tco.quote(plan(*lines, scope="board", joints_per_board=6), cfg.boards).total_cny)
    assert result.optimum.total_cny == min(totals)
    assert result == optimize(gates, bom, dict(reversed(choices.items())), cfg, joints_per_board=6)


def test_frontier_input_guards(rates):
    tco = engine(rates, part())
    with pytest.raises(ValueError):
        scan_frontier(tco, (plan(), plan()), 1, 2)
    with pytest.raises(ValueError):
        scan_frontier(tco, (plan(),), 0, 2)
    with pytest.raises(ValidationError):
        plan(line(), line())


def test_hundred_equal_rows_and_one_locked_position():
    bom, _, _ = inputs()
    refs = tuple(f"C{i}" for i in range(1, 101))
    rows = tuple(bom.parts[0].model_copy(update={"designator": ref}) for ref in refs)
    cfg = Constraints(boards=1, eval_clock=DATA["captured_at"], locked_refs=("C1",),
                      sites={r: {"bottom_copper_verified": True, "orientation_verified": True}
                             for r in refs})
    gates = GateEngine(catalog(part(), part("C102", "mid")))
    result = optimize(gates, ParsedBom(parts=rows, issues=()), {r: ("C102",) for r in refs}, cfg)
    assert result.evaluated == 200
    assert set(result.replacements) == set(refs) - {"C1"}
    assert result.savings_cny == Decimal("19.80")


def test_ambiguous_baseline_cannot_prove_savings():
    bom, cfg, _ = inputs()
    data = json.loads((ROOT / "snapshots/golden_abc.json").read_bytes())
    a = data["catalog"]["parts"][8]
    gates = GateEngine(catalog(part(price_tiers=a["price_tiers"], pin_count=8,
                                    library_tier="extended"), part("C106", "reel")))
    single = ParsedBom(parts=bom.parts[:1], issues=())
    with pytest.raises(PricingError, match="ambiguous_baseline_loss"):
        optimize(gates, single, {"C5": ("C106",)}, cfg.model_copy(update={"boards": 98}))
