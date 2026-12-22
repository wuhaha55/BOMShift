"""BOMShift 阶段 1。所有快照、料号与价格样本均为 DEMO_SYNTHETIC。"""

from decimal import Decimal, localcontext
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from bomshift.normalize.units import (
    UnitParseError, normalize_footprint, parse_capacitance, parse_inductance,
    parse_resistance, parse_specs, parse_voltage,
)
from bomshift.schemas import (
    CatalogSnapshot, DecisionEnvelope, FieldProvenance, NormalizedPart,
    PriceTier, PricingRuleSnapshot, SourceType, Verdict, round_cny,
)

RULES = Path(__file__).resolve().parents[1] / "rules"


@pytest.mark.parametrize(("parse", "raw", "expected"), [
    (parse_resistance, "10K", "10000"),
    (parse_resistance, "10kΩ", "10000"),
    (parse_resistance, "10R", "10"),
    (parse_resistance, "0R", "0"),
    (parse_resistance, "4K7", "4700"),
    (parse_resistance, "0R22", "0.22"),
    (parse_resistance, "10MΩ", "1e7"),
    (parse_resistance, "10mΩ", "0.01"),
    (parse_resistance, " 1.2 kOhm ", "1200"),
    (parse_capacitance, "0.1uF", "1e-7"),
    (parse_capacitance, "100nF", "1e-7"),
    (parse_capacitance, "104", "1e-7"),
    (parse_capacitance, "100pF", "1e-10"),
    (parse_capacitance, "10 µF", "1e-5"),
    (parse_capacitance, "10μF", "1e-5"),
    (parse_capacitance, "1mF", "0.001"),
    (parse_inductance, "4.7uH", "4.7e-6"),
    (parse_inductance, "22 μH", "22e-6"),
    (parse_inductance, "100nH", "1e-7"),
    (parse_inductance, "1mH", "0.001"),
    (parse_voltage, "6.3 V", "6.3"),
    (parse_voltage, "2500mV", "2.5"),
    (parse_voltage, "1.25kV", "1250"),
])
def test_exact_conversion(parse, raw, expected):
    with localcontext() as ctx:
        ctx.prec = 2
        result = parse(raw)
    assert isinstance(result, Decimal)
    assert result == Decimal(expected)


@pytest.mark.parametrize(("raw", "expected"), [
    ("R0402", "0402"), ("0402", "0402"), ("c-0603", "0603"),
    ("L0805", "0805"), ("01005", "01005"), (" sop8 ", "SOP-8"),
    ("SOT-23-5", "SOT-23-5"), ("SOT23-6", "SOT-23-6"),
])
def test_package_name_only(raw, expected):
    assert normalize_footprint(raw) == expected
    assert normalize_footprint(expected) == expected


@pytest.mark.parametrize(("parse", "raw"), [
    (parse_capacitance, "10M"), (parse_resistance, "10M"),
    (parse_inductance, "10M"), (parse_capacitance, "10MF"),
    (parse_capacitance, "10u"), (parse_resistance, "104"),
    (parse_resistance, "0R/NC"), (parse_resistance, "TBD"),
    (parse_resistance, "10K 47K"), (parse_capacitance, "10uF/1uF"),
    (parse_capacitance, "0uF"), (parse_inductance, "-1mH"),
    (parse_inductance, "4.7uF"), (parse_voltage, "16"),
    (parse_voltage, "0V"), (parse_voltage, "3V3"),
    (parse_voltage, "6.3V/16V"), (parse_voltage, "NaNV"),
    (parse_voltage, ""), (parse_resistance, None),
    (normalize_footprint, "SOP-8 5.3mm"), (normalize_footprint, "SOP-8 3.9mm"),
    (normalize_footprint, "0402/0603"), (normalize_footprint, "-0402"),
    (normalize_footprint, "TBD"),
])
def test_g22_no_guess(parse, raw):
    with pytest.raises(UnitParseError, match="G22") as error:
        parse(raw, line=12)
    decision = error.value.decision
    assert decision.verdict == Verdict.INSUFFICIENT_EVIDENCE
    assert decision.insufficient_gates == ("G22",)
    assert decision.source_line == 12
    assert decision.next_action and decision.missing_fields


def test_manual_composite_and_provenance():
    raw = "100nF 16V X7R ±10%"
    specs = parse_specs(raw, "mlcc_cap")
    assert specs == parse_specs("100 nF 16 V X7R ±10 %", "mlcc_cap")
    assert specs.unit == "F" and specs.value_base == Decimal("1e-7")
    assert specs.voltage_rating_v == Decimal("16")
    assert specs.dielectric == "X7R" and specs.tolerance_pct == Decimal("10")
    assert specs.operating_voltage_v is None and specs.temp_min_c is None
    part = NormalizedPart(
        designator="C12", ref_group="G_DEC_100NF", source_lcsc="C1525",
        source_footprint="0402", raw_value=raw, parsed_specs=specs,
        dnp=False, protected_lock=False, net_refs=["VCC_3V3", "GND"],
        field_provenance={"value_base": "SOURCE_FILE", "voltage_rating_v": "SNAPSHOT",
                          "dielectric": "USER_DECLARED", "tolerance_pct": "DATASHEET_VERIFIED",
                          "operating_voltage_v": "UNKNOWN"},
    )
    assert set(part.field_provenance.values()) == set(FieldProvenance)
    assert NormalizedPart.model_validate_json(part.model_dump_json()) == part
    for bad in ("USER_DECLARED", "GUESSED"):
        data = part.model_dump()
        data["field_provenance"]["operating_voltage_v"] = bad
        with pytest.raises(ValidationError):
            NormalizedPart.model_validate(data)


def test_missing_mlcc_evidence_is_not_inferred():
    specs = parse_specs("10uF", "mlcc_cap")
    assert specs.voltage_rating_v is specs.dielectric is specs.operating_voltage_v is None
    assert parse_specs("4K7 ±1%", "resistor").unit == "Ω"
    assert parse_specs("22uH", "inductor").unit == "H"


@pytest.mark.parametrize("raw", ["10M", "10uF 6V 16V", "104 X7R X5R", "10uF TBD", "104 ±1% ±5%"])
def test_conflicting_composite(raw):
    with pytest.raises(UnitParseError):
        parse_specs(raw, "mlcc_cap")


def test_verdict_contract():
    cases = {
        "APPROVED_CANDIDATE": dict(all_gates_passed=True, evidence_complete=True, benefit="risk"),
        "CONDITIONAL_REVIEW": dict(review_gates=["G17"], next_action="导入新快照"),
        "REJECTED": dict(rejected_gates=["G01"], review_gates=["G17"], missing_fields=["pin_map"]),
        "INSUFFICIENT_EVIDENCE": dict(insufficient_gates=["G21"], missing_fields=["pin_map"],
                                      next_action="补充引脚图"),
    }
    assert set(cases) == {v.value for v in Verdict}
    for verdict, evidence in cases.items():
        decision = DecisionEnvelope(verdict=verdict, reasons=["契约测试"], **evidence)
        assert DecisionEnvelope.model_validate_json(decision.model_dump_json()) == decision
        for other in set(cases) - {verdict}:
            with pytest.raises(ValidationError):
                DecisionEnvelope(verdict=other, reasons=["不一致"], **evidence)


@pytest.mark.parametrize("evidence", [
    {}, {"all_gates_passed": True, "evidence_complete": True},
    {"rejected_gates": ["G18"], "benefit": "cost"},
    {"review_gates": ["G17"], "all_gates_passed": True},
    {"missing_fields": ["pin_map"], "evidence_complete": True},
    {"insufficient_gates": ["G21"], "next_action": "请补充"},
])
def test_no_unsupported_approval(evidence):
    with pytest.raises(ValidationError):
        DecisionEnvelope(verdict="APPROVED_CANDIDATE", reasons=["证据冲突"], **evidence)


def test_demo_catalog_snapshot():
    data = dict(
        snapshot_id="cat_demo_20261222_v1", captured_at="2026-12-22T10:00:00+08:00",
        source_type="DEMO_SYNTHETIC", currency="CNY",
        parts=[dict(lcsc="C123456", mpn="EXAMPLE-CAP", manufacturer="DemoSemi",
                    category="mlcc_cap", pin_count=2, pin_map=None, specs={"value_base": "1e-7"},
                    price_tiers=[{"min_qty": 1, "unit_price": "0.018"}])],
    )
    cat = CatalogSnapshot.model_validate(data)
    assert cat.parts[0].pin_map is None and cat.parts[0].moq is None
    assert cat.parts[0].price_tiers[0].unit_price == Decimal("0.018")
    assert CatalogSnapshot.model_validate_json(cat.model_dump_json()).fingerprint() == cat.fingerprint()
    for change in ({"source_type": "LIVE"}, {"captured_at": "2026-12-22T10:00:00"},
                   {"parts": data["parts"] * 2}):
        with pytest.raises(ValidationError):
            CatalogSnapshot.model_validate(data | change)


@pytest.mark.parametrize("price", [
    float("0.018"), True, "NaN", "-0.01", "Infinity", "1__0", "_0.0_18",
])
def test_price_rejects_inexact_invalid_or_negative(price):
    with pytest.raises(ValidationError):
        PriceTier(min_qty=1, unit_price=price)


def test_round_only_at_settlement():
    assert round_cny(Decimal("1.005")) == Decimal("1.01")
    assert round_cny(Decimal("-1.005")) == Decimal("-1.01")
    with pytest.raises(ValidationError):
        PriceTier.model_validate_json('{"min_qty":1,"unit_price":0.018}')


def test_pricing_snapshot_and_loss_boundaries():
    data = yaml.safe_load((RULES / "jlc_smt_rules_2026_12.yaml").read_text("utf-8"))
    snapshot = PricingRuleSnapshot.model_validate(data)
    assert snapshot.source_type == SourceType.DEMO_SYNTHETIC
    assert snapshot.snapshot_max_age_days == 30
    assert snapshot.modes["standard"].engineering_fee_cny is None
    assert type(snapshot.modes["economic"].feeder_change_fee.extended) is Decimal
    assert snapshot.revision_cost_profile.layout_labor_cny is None
    assert snapshot.private_reel.enabled is False
    groups = snapshot.attrition_loss_table.extended
    assert snapshot.attrition_loss_table.basic == 0
    assert [(g.min_pins, g.max_pins) for g in groups] == [(1, 2), (3, 8), (9, None)]
    assert [[band.loss for band in g.bands] for g in groups] == [[10, 8, 4, 2, 0], [5, 4, 2, 0], [0]]
    assert [b.price_lt for b in groups[0].bands] == [
        Decimal("0.1"), Decimal("0.2"), Decimal("0.5"), Decimal("1.0"), None]
    assert groups[1].bands[0].price_lt == Decimal("0.2")
    assert groups[1].bands[1:] == groups[0].bands[2:] and groups[2].review
    assert PricingRuleSnapshot.model_validate_json(snapshot.model_dump_json()) == snapshot
    data["attrition_loss_table"]["extended"][1]["min_pins"] = 2
    with pytest.raises(ValidationError):
        PricingRuleSnapshot.model_validate(data)


def test_loss_table_rejects_repeated_or_unbounded_intermediate_tier():
    data = yaml.safe_load((RULES / "jlc_smt_rules_2026_12.yaml").read_text("utf-8"))
    bands = data["attrition_loss_table"]["extended"][0]["bands"]
    for invalid in (bands[0]["price_lt"], None):
        bands[1]["price_lt"] = invalid
        with pytest.raises(ValidationError):
            PricingRuleSnapshot.model_validate(data)


def test_gate_policy_inventory():
    policy = yaml.safe_load((RULES / "gate_policies.yaml").read_text("utf-8"))
    assert policy["source_type"] == "DEMO_SYNTHETIC"
    assert policy["allow_pkg_change"] is policy["relax_tolerance"] is False
    gates = policy["gates"]
    assert set(gates) == {f"G{i:02d}" for i in range(1, 23)}
    assert gates["G10"]["writeback"] == "L3_ECO_ONLY"
    assert gates["G08"]["on_missing_pin_map"] == "INSUFFICIENT"
    assert gates["G17"]["on_fail"] == "REVIEW"
    assert gates["G18"]["on_fail"] == "REJECT"
    assert gates["G21"]["on_fail"] == gates["G22"]["on_fail"] == "INSUFFICIENT"
