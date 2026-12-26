"""模式 B 离线分析。先校验输入和门禁，再把可比较的方案交给定价内核。"""

import hashlib
import json
import shutil
from collections import Counter
from copy import copy
from datetime import datetime, timedelta, timezone
from decimal import Decimal, localcontext
from pathlib import Path

from pydantic import Field
from pydantic_core import to_jsonable_python

from bomshift.gates.engine import Constraints, GateEngine
from bomshift.ingest.csv_parser import parse_csv
from bomshift.pricing.optimizer import optimize, scan_frontier
from bomshift.pricing.tco import MONEY_CONTEXT, CostLine, CostPlan, PricingError, TCOEngine
from bomshift.schemas import (
    CatalogSnapshot, Contract, Lcsc, PositiveCount, RevisionCostProfile, SourceType, Text, Verdict,
)


class AnalysisSpec(Contract):
    title: Text
    quantities: tuple[PositiveCount, ...] = Field(min_length=1)
    plans: dict[Text, dict[Text, Lcsc]]
    scan_end: PositiveCount | None = None
    revision_profile: RevisionCostProfile | None = None


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def plan_for(parts, changes, name, *, revision=None, eco=False, joints_per_board=None):
    return CostPlan(
        name=name, scope="subset" if joints_per_board is None else "board", joints_per_board=joints_per_board,
        original=not changes, cross_package=eco,
        revision_profile=revision if eco else None,
        lines=tuple(CostLine(designator=p.designator, quantity=p.quantity,
                             lcsc=changes.get(p.designator, p.source_lcsc))
                    for p in parts if not p.dnp),
    )


def _priceable(d):
    # 只有待证明成本收益这一项，可由本次报价补证。
    return (d.verdict in (Verdict.APPROVED_CANDIDATE, Verdict.CONDITIONAL_REVIEW)
            or (d.verdict == Verdict.INSUFFICIENT_EVIDENCE
                and d.missing_fields == ("cost_or_risk_benefit",)
                and d.insufficient_gates == ("G21",)))


def _estimate_data(est, index):
    data = to_jsonable_python(est)
    for line, item in zip(data["items"], est.items, strict=True):
        part = index[item.lcsc]
        line.update(excess=item.purchase.excess, moq=part.moq, mpq=part.mpq,
                    manufacturer=part.manufacturer, stock=part.stock, library_tier=part.library_tier)
    return data


def _supply_alerts(estimate, index, threshold):
    alerts = []
    suppliers = {index[item.lcsc].manufacturer for item in estimate.items}
    if len(suppliers) == 1:
        alerts.append(f"供应集中于单一厂商 {next(iter(suppliers))}")
    for item in estimate.items:
        stock = index[item.lcsc].stock
        if stock is not None and stock < item.purchase.buy * threshold:
            alerts.append(f"{item.lcsc} 库存覆盖偏低，仅 {stock / Decimal(item.purchase.buy):.2f}×")
    return alerts


def with_bom_sites(bom, cfg):
    """没有独立约束文件时，只采用当前变体在 BOM 中显式声明的位号证据。"""
    sites = {p.designator: bom.site_flags[p.source_line] for p in bom.parts
             if p.source_line in bom.site_flags and p.variant_id == cfg.variant_id}
    return Constraints.model_validate(cfg.model_dump() | {"sites": sites})


class Project:
    def __init__(self, bom, *, snapshot=None, rules=None, constraints=None, spec=None, scan_boards=None):
        root = Path(bom).parent
        paths = {"bom": Path(bom), "catalog": Path(snapshot or root / "catalog_demo_v1.json"),
                 "constraints": Path(constraints or root / "constraints.json")}
        scenario = Path(spec or root / "analysis.json")
        paths["plans"] = scenario if scenario.exists() or spec else root / "replacements.json"
        if (root / "netlist.json").is_file():
            paths["netlist"] = root / "netlist.json"
        # 仅 CLI 扫雷直通允许缺少工程附件。显式指定的文件始终必须存在。
        inline = scan_boards is not None and not spec and not paths["plans"].exists()
        if inline:
            paths.pop("plans")
            if not snapshot and (root / "catalog.json").is_file():
                paths["catalog"] = root / "catalog.json"
            for key, supplied in (("catalog", snapshot), ("constraints", constraints)):
                if not supplied and not paths[key].exists():
                    paths.pop(key)
        self.paths = paths
        self.hashes = {k: digest(p) for k, p in paths.items()}
        self.bom = parse_csv(paths["bom"])
        self.cfg = (Constraints.model_validate_json(paths["constraints"].read_bytes())
                    if "constraints" in paths else Constraints(boards=scan_boards, eval_clock=datetime.now(timezone.utc)))
        if inline and "constraints" not in paths:
            self.cfg = with_bom_sites(self.bom, self.cfg)
        if inline:
            changes = {p.designator: self.bom.candidates[p.source_line] for p in self.bom.parts
                       if p.source_line in self.bom.candidates and p.variant_id == self.cfg.variant_id}
            self.spec = AnalysisSpec(title="扫雷候选复核", quantities=(self.cfg.boards,), plans={"用户候选": changes})
        elif paths["plans"] == scenario:
            self.spec = AnalysisSpec.model_validate_json(scenario.read_bytes())
        else:
            self.spec = AnalysisSpec(title="换料评估", quantities=(self.cfg.boards,),
                                     plans={"候选": json.loads(paths["plans"].read_bytes())})
        catalog = (CatalogSnapshot.model_validate_json(paths["catalog"].read_bytes()) if "catalog" in paths
                   else CatalogSnapshot(snapshot_id="NO_QUOTE", parts=(), captured_at=self.cfg.eval_clock,
                                        currency="CNY", source_type=SourceType.USER_EXPORT_CSV))
        rates = Path(rules) if rules else None
        folder = rates if rates and rates.is_dir() else None
        if rates and (rates.parent / "gate_policies.yaml").is_file() and rates.is_file():
            folder = rates.parent
        self._bind(GateEngine(catalog, folder, pricing_path=rates if rates and not rates.is_dir() else None))
        self.check_inputs()

    @classmethod
    def from_inputs(cls, bom, cfg, spec, gates):
        """工作台上传已在内存中解析，无须在磁盘上拼装工程目录。"""
        project = cls.__new__(cls)
        project.paths, project.hashes = {}, {}
        project.bom, project.cfg, project.spec = bom, cfg, spec
        project._bind(gates)
        return project

    def _bind(self, gates):
        if {"原方案", "可执行组合"}.intersection(self.spec.plans):
            raise ValueError("方案名称与系统保留名称冲突")
        self.gates = gates
        self.cost = TCOEngine(gates.catalog, gates.rules)
        self.parts = [p for p in self.bom.parts if p.variant_id == self.cfg.variant_id]
        self.rows = {p.designator: p for p in self.parts}

    def with_catalog(self, catalog):
        project = copy(self)
        project._bind(self.gates.rebind(catalog, self.gates.rules))
        return project

    def check_inputs(self):
        if any(digest(path) != self.hashes[key] for key, path in self.paths.items()):
            raise ValueError("输入文件已变化，必须重新分析")

    def _scenario(self, name, changes, cfg, baseline, joints_per_board):
        ds = self.gates.evaluate(self.bom, changes, cfg)
        plan = estimate = None
        error = None
        if baseline and ds and all(_priceable(d) for d in ds):
            eco = any(d.eco_only for d in ds)
            try:
                plan = plan_for(self.parts, changes, name, revision=self.spec.revision_profile, eco=eco,
                                joints_per_board=joints_per_board)
                estimate = self.cost.quote(plan, cfg.boards)
                if not eco and estimate.total_cny < baseline.total_cny:
                    ds = self.gates._evaluate(self.bom, changes, cfg,
                                              savings=baseline.total_cny - estimate.total_cny)
                if eco and self.spec.revision_profile:
                    ds = tuple(d.model_copy(update={"revision_cost_profile": self.spec.revision_profile})
                               if d.eco_only else d for d in ds)
            except PricingError as exc:
                error, plan = exc, None
        return ds, plan, estimate, error

    def batch(self, n, *, joints_per_board=None):
        cfg = Constraints.model_validate(self.cfg.model_dump() | {"boards": n})
        warnings, quotes, plans, decisions, eligible = [], {}, {}, {}, {}
        missing_prices = set()
        base = None
        if (not any(p.variant_id == cfg.variant_id or p.designator is None for p in self.bom.issues)
                and any(not p.dnp for p in self.parts)
                and all(p.source_lcsc for p in self.parts if not p.dnp)):
            try:
                original = plan_for(self.parts, {}, "原方案", joints_per_board=joints_per_board)
                base = self.cost.quote(original, n)
                plans["原方案"], quotes["原方案"] = original, base
            except PricingError as exc:
                missing_prices.update(exc.missing_fields)
                warnings.append(str(exc))
        if not base:
            warnings.append("INSUFFICIENT_EVIDENCE · 原始 BOM 或快照不完整，暂停成本比较")
        risk_changes = {}
        for name, changes in self.spec.plans.items():
            ds, plan, estimate, error = self._scenario(name, changes, cfg, base, joints_per_board)
            decisions[name] = ds
            if error:
                missing_prices.update(error.missing_fields)
                warnings.append(f"{name} {error}")
            if estimate:
                plans[name], quotes[name] = plan, estimate
            for d in ds:
                if not d.eco_only and _priceable(d) and not d.review_gates:
                    eligible.setdefault(d.designator, []).append(d.candidate_lcsc)
                if d.verdict == Verdict.APPROVED_CANDIDATE and d.benefit == "risk":
                    risk_changes.setdefault(d.designator, d.candidate_lcsc)

        selected, evidence, best = {}, (), base
        if base and eligible:
            try:
                opt = optimize(self.gates, self.bom, eligible, cfg, joints_per_board=joints_per_board)
                selected, evidence, best = opt.replacements, opt.decisions, opt.optimum
                # 平价且确实消除生命周期风险时，独立重验全部入选位号。
                if not selected and risk_changes:
                    check = self.gates.evaluate(self.bom, risk_changes, cfg)
                    if all(d.verdict == Verdict.APPROVED_CANDIDATE for d in check):
                        alt = self.cost.quote(plan_for(self.parts, risk_changes, "风险改善",
                                                       joints_per_board=joints_per_board), n)
                        if alt.total_cny == base.total_cny:
                            selected, evidence, best = risk_changes, check, alt
            except PricingError as exc:
                missing_prices.update(exc.missing_fields)
                warnings.append(str(exc))

        chosen = "原方案" if base else "暂停比较"
        if selected:
            chosen = next((name for name, changes in self.spec.plans.items()
                           if changes == selected and name in quotes), "可执行组合")
            if chosen not in quotes:
                quotes[chosen] = best
                plans[chosen] = plan_for(self.parts, selected, chosen, joints_per_board=joints_per_board)
                known = {(d.designator, d.candidate_lcsc) for ds in decisions.values() for d in ds
                         if d.verdict == Verdict.APPROVED_CANDIDATE}
                extra = [d for d in evidence if (d.designator, d.candidate_lcsc) not in known]
                if extra:
                    decisions[chosen] = extra
        if best:
            threshold = cfg.stock_safety_factor or self.gates.stock_warn_threshold()
            warnings.extend(_supply_alerts(best, self.gates.index, threshold))
        eco = []
        for name, plan in plans.items():
            if not plan.cross_package or quotes[name].total_cny >= best.total_cny:
                continue
            eco.append(dict(boards=n, plan=name, level="L3", automatic_writeback=False,
                            changes=self.spec.plans[name], revision_cny=quotes[name].revision_cny,
                            compared_with=chosen, savings_cny=best.total_cny - quotes[name].total_cny,
                            checklist=["复核封装与焊盘", "人工改板并复查网表和 DRC", "确认改版预算及首板验证"]))
        counts = Counter(d.verdict.value for ds in decisions.values() for d in ds)
        batch = dict(boards=n, selected=chosen, recommended_plan=selected, evidence=evidence,
                     totals={k: _estimate_data(q, self.gates.index) for k, q in quotes.items()},
                     savings_cny=base.total_cny - best.total_cny if base else None,
                     decisions=decisions, verdict_counts=dict(counts), warnings=warnings, eco=eco)
        first = [d for ds in decisions.values() for d in ds if d.assignment_mode == "FIRST_ASSIGN"]
        if first and base is None:
            batch["first_assignments"] = {d.designator: d.candidate_lcsc for d in first
                                          if d.verdict == Verdict.APPROVED_CANDIDATE}
            basic = {d.candidate_lcsc for d in first
                     if d.verdict in (Verdict.APPROVED_CANDIDATE, Verdict.CONDITIONAL_REVIEW)
                     and not d.eco_only and self.gates.index[d.candidate_lcsc].library_tier == "basic"}
            limit = self.cost.mode.feeder_change_fee.extended * len(basic) if basic else None
            batch["avoidable_feeder_fee_upper_bound_cny"] = limit
            message = "首次指派：无原件价格，不计算 savings_cny"
            if limit is not None:
                message += f"；若原件均为扩展料，可避开换料费上限估算为 ¥{limit}（非实省金额）"
            warnings.append(message)
        if missing_prices:
            batch["missing_prices"] = sorted(missing_prices)
        return to_jsonable_python(batch), plans

    def analyze(self, quantities=None):
        sizes = tuple(dict.fromkeys(quantities or self.spec.quantities))
        snapshots = [dict(id=s.snapshot_id, source_type=s.source_type, captured_at=s.captured_at,
                          age_days=(self.cfg.eval_clock - s.captured_at).days,
                          sha256=s.fingerprint()) for s in (self.cost.catalog, self.cost.rules)]
        status = "未检测到 lceda-pro，已降级到模式 B" if not shutil.which("lceda-pro") else "已选择离线模式 B"
        for s in snapshots:
            age = self.cfg.eval_clock - s["captured_at"]
            if age > timedelta(days=self.cost.rules.snapshot_max_age_days):
                status += f"。STALE_SNAPSHOT · {s['id']} 已过期，金额仅供参考"
        batches, common = [], None
        with localcontext(MONEY_CONTEXT):
            for n in sizes:
                batch, plans = self.batch(n)
                batches.append(batch)
                common = plans if common is None else {k: p for k, p in common.items() if plans.get(k) == p}
            curve = None
            if len(common) >= 2:
                end = max(*sizes, self.spec.scan_end or 1)
                try:
                    frontier = scan_frontier(self.cost, tuple(common.values()), 1, end)
                    curve = dict(start=1, end=end, plans=list(common), segments=frontier.segments,
                                 strict_switches=frontier.strict_switches, switches=frontier.switches,
                                 events=frontier.events, curves_cny=frontier.curves_cny)
                except PricingError as exc:
                    status += f"。曲线缺证 {exc}"
        self.check_inputs()
        return to_jsonable_python(dict(
            title=self.spec.title, eval_clock=self.cfg.eval_clock, mode="B",
            status=status + "。跳过副本写回与 DRC", sources=snapshots,
            snapshot_max_age_days=self.cost.rules.snapshot_max_age_days,
            source_sha256=self.hashes, policy_id=self.gates.policy["policy_id"],
            policy_sha256=self.gates.trace["snapshot_fingerprints"][-1],
            input_issues=self.bom.issues, rows=self.parts, batches=batches, frontier=curve,
            eco=[eco for b in batches for eco in b["eco"]],
        ))
