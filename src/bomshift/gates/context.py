"""门禁的外部约束与逐项证据。约束中没有允许覆盖拒绝或直接指定收益的字段。"""

from collections import defaultdict
from typing import Annotated, Self

from pydantic import AwareDatetime, Field, StrictBool, model_validator

from bomshift.normalize.categories import normalize_category
from bomshift.schemas import (
    CatalogPart, Contract, DecisionEnvelope, Exact, FieldProvenance, Nonnegative,
    NormalizedPart, Positive, PositiveCount, PricingRuleSnapshot, Specs, Text, Verdict,
)


_CAP_REQUIREMENTS = {
    ("G03", "value_base"), ("G01", "voltage_rating_v"),
    ("G04", "dielectric"), ("G03", "tolerance_pct"),
}
_FIRST_ASSIGN_REQUIREMENTS = {
    "resistor": {("G03", "value_base"), ("G03", "tolerance_pct"), ("G02", "power_rating_w")},
    "mlcc_cap": _CAP_REQUIREMENTS,
    "capacitor": _CAP_REQUIREMENTS,
}


class Site(Contract):
    operating_voltage_v: Nonnegative | None = None
    k_v: Annotated[Positive, Field(ge=1)] | None = None
    operating_power_w: Nonnegative | None = None
    operating_current_a: Nonnegative | None = None
    max_power_utilization: Annotated[Positive, Field(le=1)] | None = None
    max_current_utilization: Annotated[Positive, Field(le=1)] | None = None
    ambient_c: Exact | None = None
    nominal_range: tuple[Nonnegative, Nonnegative] | None = None
    relax_tolerance: StrictBool | None = None
    precision: StrictBool = False
    pulse_or_sulfur: StrictBool = False
    high_voltage_or_ripple: StrictBool = False
    high_capacitance: StrictBool | None = None
    dcdc_filter: StrictBool = False
    esr_range_ohm: tuple[Nonnegative, Nonnegative] | None = None
    require_dc_bias: StrictBool = False
    high_speed: StrictBool = False
    pin_whitelist: tuple[Text, ...] = ()
    firmware_change: StrictBool = False
    pad_tolerance_mm: Nonnegative | None = None
    bottom_copper_verified: StrictBool | None = None
    max_height_mm: Positive | None = None
    orientation_verified: StrictBool | None = None
    fine_pitch: StrictBool | None = None
    double_sided_limit: StrictBool = False
    heuristic_pair: StrictBool = False

    @model_validator(mode="after")
    def ordered_ranges(self) -> Self:
        for pair in (self.nominal_range, self.esr_range_ohm):
            if pair and pair[0] > pair[1]:
                raise ValueError("约束区间反向")
        return self


class Constraints(Contract):
    boards: PositiveCount
    eval_clock: AwareDatetime
    variant_id: Text | None = None
    allow_pkg_change: StrictBool | None = None
    stock_safety_factor: Annotated[Positive, Field(ge=1)] | None = None
    sites: dict[Text, Site] = Field(default_factory=dict)
    groups: dict[Text, tuple[Text, ...]] = Field(default_factory=dict)
    locked_refs: tuple[Text, ...] = ()


class Check:
    """单个位号的证据累计器。各项继续检查，最后一次性收敛四态。"""

    def __init__(self, part: NormalizedPart, old: CatalogPart | None, new: CatalogPart | None,
                 rules: PricingRuleSnapshot, policy: dict, cfg: Constraints):
        self.part, self.old, self.new = part, old, new
        self.rules, self.policy, self.cfg = rules, policy, cfg
        self.gates = policy["gates"]
        self.site = cfg.sites.get(part.designator, Site())
        self.origins = dict(part.field_provenance)
        self.rejected, self.review, self.insufficient, self.missing = set(), set(), set(), set()
        self.messages = defaultdict(list)
        self.first_assign = False
        self.eco_only = False
        self.risk_gain = False
        self.cost_gain = False
        self.savings_cny = None

        self.executed_gates: set[str] = set()
        self._originals = {key: self.resolve_original(key) for key in Specs.model_fields}

    def mark_checked(self, gate):
        self.executed_gates.add(gate)

    def note(self, gate, message):
        self.mark_checked(gate)
        if message not in self.messages[gate]:
            self.messages[gate].append(message)

    def reject(self, gate, message):
        self.rejected.add(gate)
        self.note(gate, message)

    def warn(self, gate, message):
        self.review.add(gate)
        self.note(gate, message)

    def lack(self, gate, *fields):
        self.mark_checked("G21")
        self.insufficient.update((gate, "G21"))
        self.missing.update(fields)
        self.note(gate, "缺少 " + "、".join(fields))

    def ambiguous(self, message, field):
        self.insufficient.add("G22")
        self.missing.add(field)
        self.note("G22", message)

    def original(self, key):
        return self._originals[key]

    def resolve_original(self, key):
        value = getattr(self.part.parsed_specs, key)
        if self.origins.get(key) == FieldProvenance.UNKNOWN:
            value = None
        saved = getattr(self.old.specs, key) if self.old else None
        if value is not None and saved is not None and value != saved:
            self.ambiguous(f"原 BOM 与快照的 {key} 冲突", key)
        if value is None and saved is not None:
            self.origins[key] = FieldProvenance.SNAPSHOT
            return saved
        return value

    def pair(self, gate, key):
        self.mark_checked(gate)
        before = self.original(key)
        after = getattr(self.new.specs, key)
        if before is None:
            if not self.first_assign:
                self.lack(gate, key)
            else:
                kind = normalize_category(self.part.parsed_specs.category)
                relax = self.site.relax_tolerance
                if relax is None:
                    relax = self.policy["relax_tolerance"]
                waived = (gate, key) == ("G03", "tolerance_pct") and relax and not self.site.precision
                if not waived and (gate, key) in _FIRST_ASSIGN_REQUIREMENTS.get(kind, ()):
                    self.lack(gate, key)
        if after is None:
            self.lack(gate, "candidate." + key)
        return before, after

    def compare(self, gate, key, compatible):
        before, after = self.pair(gate, key)
        if before is not None and after is not None and not compatible(after, before):
            self.reject(gate, f"{key} 不兼容，原件 {before}，候选 {after}")

    @property
    def blocked(self):
        return bool(self.rejected or self.insufficient or self.review)

    def result(self, candidate, trace):
        if self.rejected:
            verdict = Verdict.REJECTED
        elif self.insufficient:
            verdict = Verdict.INSUFFICIENT_EVIDENCE
        elif self.review:
            verdict = Verdict.CONDITIONAL_REVIEW
        elif self.first_assign or self.risk_gain or self.cost_gain:
            verdict = Verdict.APPROVED_CANDIDATE
        else:
            self.lack("G21", "cost_or_risk_benefit")
            verdict = Verdict.INSUFFICIENT_EVIDENCE
        if self.missing:
            self.note("G21" if "G21" in self.insufficient else "G22",
                      "需补齐或核对 " + "、".join(sorted(self.missing)))
        if self.rejected:
            action = "保持原料，另选满足硬约束的候选。"
        elif self.insufficient:
            action = "请依据原始 BOM、数据手册及有效快照核对 " + "、".join(sorted(self.missing))
        elif self.review:
            action = "请逐项人工复核 " + "、".join(sorted(self.review)) + " 后重新评估。"
        else:
            action = None
        benefit = None
        if not self.blocked and not self.first_assign:
            benefit = "both" if self.cost_gain and self.risk_gain else "cost" if self.cost_gain else "risk"
        reasons = [f"{g} {self.gates[g]['name']}，{msg}"
                   for g in sorted(self.messages) for msg in self.messages[g]]
        if self.first_assign:
            reasons.append("首次指派：无原件 LCSC/价格，不计算单价差或伪造 savings")
        elif self.savings_cny is not None and not self.blocked:
            reasons.append(f"当前批量下整组可控成本减少 {self.savings_cny} 元，须整组评估")
        checked = set(self.executed_gates)
        return DecisionEnvelope(
            **trace, verdict=verdict, reasons=reasons, next_action=action,
            assignment_mode="FIRST_ASSIGN" if self.first_assign else "REPLACE",
            group_savings_cny=self.savings_cny if not self.blocked and not self.first_assign else None,
            designator=self.part.designator, variant_id=self.part.variant_id,
            source_line=self.part.source_line, candidate_lcsc=candidate,
            rejected_gates=sorted(self.rejected), review_gates=sorted(self.review),
            insufficient_gates=sorted(self.insufficient), missing_fields=sorted(self.missing),
            checked_gates=sorted(checked),
            evidence_complete=not self.insufficient, all_gates_passed=not self.blocked,
            benefit=benefit,
            eco_only=self.eco_only, field_provenance=self.origins,
            revision_cost_profile=self.rules.revision_cost_profile if self.eco_only else None,
        )
