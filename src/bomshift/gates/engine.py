"""模式 B 的批量硬门禁入口。只读 BOM、约束与快照，返回逐位号判定。"""

import hashlib
import sys
from collections import Counter, defaultdict
from copy import copy
from decimal import Context, Decimal, ROUND_HALF_UP, localcontext
from pathlib import Path

import yaml
from pydantic import TypeAdapter

from bomshift.gates.context import Check, Constraints, Site
from bomshift.gates.electrical import electrical
from bomshift.gates.physical import physical
from bomshift.gates.supply import freshness, lifecycle, supply
from bomshift.ingest.csv_parser import ParsedBom
from bomshift.normalize.categories import normalize_category
from bomshift.schemas import (
    CatalogSnapshot, DecisionEnvelope, Lcsc, Nonnegative, Positive, PricingRuleSnapshot,
    SourceType, Text, Verdict,
)

_GATE_IDS = {f"G{i:02d}" for i in range(1, 23)}


def _policy(data: bytes):
    policy = yaml.safe_load(data)
    gates = policy["gates"]
    if set(gates) != _GATE_IDS:
        raise ValueError("策略必须包含 G01–G22 全集")
    for key, gate in gates.items():
        expected = "REJECT"
        if key in {"G12", "G13", "G16", "G17"}:
            expected = "REVIEW"
        elif key in {"G21", "G22"}:
            expected = "INSUFFICIENT"
        elif key == "G07":
            expected = "G10"
        if gate["on_fail"] != expected:
            raise ValueError(f"{key} 禁止更改硬门禁处置")
    if gates["G08"]["on_missing_pin_map"] != "INSUFFICIENT" or gates["G10"]["writeback"] != "L3_ECO_ONLY":
        raise ValueError("禁止放宽引脚图缺证或跨封装写回限制")
    for name in ("allow_pkg_change", "relax_tolerance"):
        if type(policy[name]) is not bool:
            raise ValueError(f"{name} 必须为布尔值")
    for gate, field, dtype in (("G01", "k_v", Positive), ("G02", "max_power_utilization", Positive),
                               ("G07", "pad_tolerance_mm", Nonnegative)):
        value = gates[gate][field]
        if value is not None:
            gates[gate][field] = TypeAdapter(dtype).validate_python(value)
    Site(k_v=gates["G01"]["k_v"], max_power_utilization=gates["G02"]["max_power_utilization"])
    if not {"EOL", "OBSOLETE"}.issubset(gates["G15"]["reject"]):
        raise ValueError("G15 不能移除停产保护")
    if not {"fuse", "safety_cap", "tvs", "medical", "automotive"}.issubset(gates["G18"]["protected_categories"]):
        raise ValueError("G18 不能移除强制锁定类别")
    return policy


def _protect(c):
    p = c.part
    kinds = {p.parsed_specs.category}
    kinds.update(part.category for part in (c.old, c.new) if part)
    kinds |= {normalize_category(kind) for kind in kinds}
    c.mark_checked("G18")
    if (p.protected_lock or p.designator in c.cfg.locked_refs
            or kinds.intersection(c.gates["G18"]["protected_categories"])):
        c.reject("G18", p.lock_reason or "安全类别或显式锁定，禁止自动替换")
    c.mark_checked("G19")
    if p.dnp:
        c.reject("G19", "DNP 选装位不得变更或计入需求")
    c.mark_checked("G20")
    if c.site.heuristic_pair:
        c.warn("G20", "疑似配对组，需用户确认")


def _groups(checks, groups):
    # 重叠配对组只要有一个成员被拦截，整个更换计划就不能部分放行。
    changed = True
    while changed:
        changed = False
        for name, refs in groups.items():
            offered = refs.intersection(checks)
            if not offered:
                continue
            partial = offered != refs or any(checks[r].blocked for r in offered)
            if not partial:
                continue
            for ref in sorted(offered):
                c = checks[ref]
                if not c.blocked:
                    c.reject("G20", f"声明组 {name} 仅部分可替换")
                    changed = True
                elif offered != refs:
                    c.reject("G20", f"声明组 {name} 缺少更换成员")


def _check_plan(checks, sites, groups, boards):
    """被拦截的成员保留原件。回退可能增加另一种料的用量，直到不再新增拦截。"""
    _groups(checks, groups)
    active = {ref for ref, c in checks.items() if not c.blocked}
    while True:
        need = Counter()
        for ref, p in sites.items():
            if not p.dnp:
                target = checks[ref].new.lcsc if ref in active else p.source_lcsc
                if target:
                    need[target] += boards * p.quantity
        for ref, c in checks.items():
            if c.new is None or c.part.dnp:
                continue
            if ref not in active:
                # 不计入候选批量。单独保留该行的库存、MOQ 等诊断。
                if "G14" not in c.messages:
                    supply(c, boards * c.part.quantity)
                continue
            c.messages.pop("G14", None)
            supply(c, need[c.new.lcsc])
            # 首次指派未承诺与原 BOM 合并采购，另核对该位号独立申购的包装及库存约束。
            if c.first_assign and need[c.new.lcsc] != boards * c.part.quantity:
                c.note("G16", "首次指派同时核对该位号独立申购需求")
                supply(c, boards * c.part.quantity)
            if not c.blocked and not (c.first_assign or c.risk_gain or c.cost_gain):
                c.lack("G21", "cost_or_risk_benefit")
        _groups(checks, groups)
        remaining = {ref for ref in active if not checks[ref].blocked}
        if remaining == active:
            return
        active = remaining


class GateEngine:
    def __init__(self, catalog: CatalogSnapshot, rules_dir: str | Path | None = None,
                 *, pricing_path: str | Path | None = None):
        directory = Path(rules_dir) if rules_dir else Path(__file__).resolve().parents[3] / "rules"
        if rules_dir is None and not directory.is_dir():
            directory = Path(sys.prefix) / "share/bomshift/rules"
        data = (directory / "gate_policies.yaml").read_bytes()
        self.policy = _policy(data)
        pricing = Path(pricing_path) if pricing_path else directory / "jlc_smt_rules_2026_12.yaml"
        self.rules = PricingRuleSnapshot.model_validate(yaml.safe_load(pricing.read_bytes()))
        self._bind(catalog, hashlib.sha256(data).hexdigest())

    def _bind(self, catalog, policy_hash):
        self.catalog = catalog
        self.index = {p.lcsc: p for p in catalog.parts}
        self.trace = dict(
            policy_id=self.policy["policy_id"],
            snapshot_ids=(catalog.snapshot_id, self.rules.snapshot_id),
            snapshot_fingerprints=(catalog.fingerprint(), self.rules.fingerprint(), policy_hash),
            source_types=(catalog.source_type, self.rules.source_type, SourceType(self.policy["source_type"])),
        )

    def stock_warn_threshold(self) -> Decimal:
        """报告侧库存覆盖预警倍数，不改变 G14 的硬门槛。"""
        return Decimal(self.policy["gates"]["G14"]["warn_below"])

    def rebind(self, catalog, rules):
        engine = copy(self)
        engine.rules = rules
        engine._bind(catalog, self.trace["snapshot_fingerprints"][-1])
        return engine

    def audit_sources(self, bom, constraints):
        """未声明候选时仍复核原件、保护锁、DNP 和输入问题。"""
        refs = {p.designator: None for p in bom.parts if p.variant_id == constraints.variant_id}
        return self._evaluate(bom, refs, constraints)

    def evaluate(self, bom: ParsedBom, replacements: dict[str, str],
                 constraints: Constraints) -> tuple[DecisionEnvelope, ...]:
        """一次只运行一个装配变体。replacements 为本批拟更换的 位号→候选料号。"""
        with localcontext(Context(prec=64, rounding=ROUND_HALF_UP)):
            return self._evaluate(bom, TypeAdapter(dict[Text, Lcsc]).validate_python(replacements), constraints)

    def _evaluate(self, bom, plan, cfg, *, savings=None):
        trace = dict(self.trace, eval_clock=cfg.eval_clock)
        selected = [p for p in bom.parts if p.variant_id == cfg.variant_id]
        counts = Counter(p.designator for p in selected)
        sites = {p.designator: p for p in selected if counts[p.designator] == 1}
        issues = []
        for item in bom.issues:
            if item.variant_id == cfg.variant_id or item.designator is None:
                issues.append(DecisionEnvelope.model_validate({
                    **item.model_dump(), **trace, "checked_gates": item.insufficient_gates,
                    "candidate_lcsc": plan.get(item.designator),
                }))
                sites.pop(item.designator, None)
        invalid = {i.designator for i in issues}
        for ref in sorted(plan.keys() - sites.keys() - invalid):
            duplicate = counts[ref] > 1
            gate = "G22" if duplicate else "G21"
            issues.append(DecisionEnvelope(
                **trace, designator=ref, variant_id=cfg.variant_id, candidate_lcsc=plan[ref],
                verdict=Verdict.INSUFFICIENT_EVIDENCE, checked_gates=(gate,), insufficient_gates=(gate,),
                missing_fields=("designator",), reasons=(f"{gate} 位号重复或未在当前变体找到唯一原件",),
                next_action="核对位号、变体与 CSV 行号。",
            ))
        groups = defaultdict(set, {name: set(refs) for name, refs in cfg.groups.items()})
        for variant, group, ref in bom.group_members:
            if variant == cfg.variant_id:
                groups[group].add(ref)
        for ref, p in sites.items():
            if p.ref_group:
                groups[p.ref_group].add(ref)
        checks = {}
        for ref, p in sites.items():
            if ref not in plan:
                continue
            old = self.index.get(p.source_lcsc)
            new = self.index.get(plan[ref])
            c = checks[ref] = Check(p, old, new, self.rules, self.policy, cfg)
            c.first_assign = not p.source_lcsc and old is None and new is not None
            if c.first_assign:
                c.note("G21", "首次指派：原 BOM 无 LCSC，仅按 BOM 已声明需求与候选完整规格核验")
            elif savings is not None and savings > 0:
                c.cost_gain = True
                c.savings_cny = savings
            _protect(c)
            freshness(c, self.catalog)
            c.mark_checked("G21")
            if not old and not c.first_assign:
                c.lack("G21", "source_lcsc" if not p.source_lcsc else "source_snapshot")
            if not new:
                c.lack("G21", "candidate_snapshot" if plan[ref] else "candidate_lcsc")
                continue
            if old:
                c.mark_checked("G22")
            if old and old.lcsc == new.lcsc:
                c.ambiguous("原件与候选料号相同", "candidate_lcsc")
            electrical(c)
            physical(c)
            lifecycle(c)
        _check_plan(checks, sites, groups, cfg.boards)
        decisions = issues + [c.result(plan[ref], trace) for ref, c in checks.items()]
        return tuple(sorted(decisions, key=lambda d: (d.source_line or sys.maxsize, d.designator or "")))
