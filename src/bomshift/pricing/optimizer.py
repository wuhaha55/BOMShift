"""§5.2 独立候选簇精确枚举与指定方案的整数批量最优前沿。"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, localcontext
from itertools import combinations_with_replacement, product

from bomshift.gates.context import Constraints, Site
from bomshift.gates.engine import GateEngine
from bomshift.ingest.csv_parser import ParsedBom
from bomshift.pricing.tco import (
    MONEY_CONTEXT, ZERO, CostLine, CostPlan, Estimate, PricingError, TCOEngine,
)
from bomshift.schemas import DecisionEnvelope, Verdict


@dataclass(frozen=True, slots=True)
class Segment:
    start: int
    end: int
    winner: str
    tied: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Event:
    boards: int
    plan: str
    lcsc: str
    changes: tuple[str, ...]
    buy_before: int
    buy_after: int
    item_delta_cny: Decimal
    plan_delta_cny: Decimal


@dataclass(frozen=True, slots=True)
class Frontier:
    segments: tuple[Segment, ...]
    switches: tuple[int, ...]
    strict_switches: tuple[int, ...]
    events: tuple[Event, ...]
    curves_cny: dict[str, tuple[Decimal, ...]]


def _events(engine, before, after):
    for a, b in zip(before.items, after.items, strict=True):
        x, y = a.purchase, b.purchase
        part = engine.index[b.lcsc]
        changes = []
        if x.buy <= part.moq < y.buy and part.moq > 1:
            changes.append("MOQ_EXIT")
        if y.buy != x.buy and (part.mpq > 1 or part.library_tier == "private_reel"):
            changes.append("PACK_JUMP" if y.buy > x.buy else "PACK_DROP")
        if x.tier_start != y.tier_start:
            changes.append("PRICE_TIER")
        if x.loss != y.loss:
            changes.append("LOSS")
        if x.ambiguous != y.ambiguous:
            changes.append("AMBIGUITY")
        if changes:
            delta = (b.buy_cny - b.salvage_cny) - (a.buy_cny - a.salvage_cny)
            yield Event(after.boards, after.name, b.lcsc, tuple(changes), x.buy, y.buy,
                        delta, after.total_cny - before.total_cny)


def scan_frontier(engine: TCOEngine, plans: tuple[CostPlan, ...], start: int, end: int) -> Frontier:
    """给定的完整配置之间作成本比较，含 ECO 参考估算，不产生推荐或写回权限。"""
    if type(start) is not int or type(end) is not int or not 1 <= start <= end:
        raise ValueError("须指定有效的正整数闭区间")
    if not plans or len({p.name for p in plans}) != len(plans):
        raise ValueError("请提供非空且名称唯一的配置")
    if len({p.scope for p in plans}) != 1 or sum(p.original for p in plans) > 1:
        raise ValueError("成本口径须一致且只能有一个原方案")
    if plans[0].scope == "subset" and len({p.joints_per_board for p in plans}) > 1:
        raise ValueError("焊点不同的方案必须比较整板成本")
    ordered = sorted(plans, key=lambda p: (not p.original, p.name))
    curves, events = {}, []
    with localcontext(MONEY_CONTEXT):
        # 先保留每个方案的断点，非最优方案的整包跳变也不可丢弃。
        for plan in ordered:
            quantities = plan.quantities()
            curve = curves[plan.name] = []
            previous = None
            for n in range(start, end + 1):
                current = engine.quote_plan(plan, quantities, n)
                if previous is not None:
                    events.extend(_events(engine, previous, current))
                curve.append(current.total_cny)
                previous = current
    segments, switches, strict_switches = [], [], []
    last_strict = None
    first = start
    previous_best = ()
    for i, n in enumerate(range(start, end + 1)):
        lowest = min(curve[i] for curve in curves.values())
        best = tuple(key for key, curve in curves.items() if curve[i] == lowest)
        if previous_best and previous_best[0] != best[0]:
            switches.append(n)
        if len(best) == 1:
            if last_strict is not None and last_strict != best[0]:
                strict_switches.append(n)
            last_strict = best[0]
        if previous_best != best:
            if previous_best:
                segments.append(Segment(first, n - 1, previous_best[0], previous_best[1:]))
            first, previous_best = n, best
    segments.append(Segment(first, end, previous_best[0], previous_best[1:]))
    events.sort(key=lambda e: (e.boards, e.plan, e.lcsc))
    return Frontier(tuple(segments), tuple(switches), tuple(strict_switches), tuple(events),
                    {key: tuple(curve) for key, curve in curves.items()})


@dataclass(frozen=True, slots=True)
class Optimization:
    baseline: Estimate
    optimum: Estimate
    replacements: dict[str, str]
    decisions: tuple[DecisionEnvelope, ...]
    savings_cny: Decimal
    clusters: int
    evaluated: int


def _clusters(options, groups):
    """相同原料、候选料或配对组均连边。固定不换的行也参与共享用量。"""
    graph = defaultdict(set)
    owners = defaultdict(list)
    for ref, choices in options.items():
        for code in choices:
            owners[code].append(ref)
    for members in (*owners.values(), *groups.values()):
        refs = sorted(set(members).intersection(options))
        if refs:
            for ref in refs[1:]:
                graph[refs[0]].add(ref)
                graph[ref].add(refs[0])
    remaining = set(options)
    while remaining:
        queue = [min(remaining)]
        cluster = set()
        while queue:
            ref = queue.pop()
            if ref in remaining:
                remaining.remove(ref)
                cluster.add(ref)
                queue.extend(graph[ref])
        yield sorted(cluster)


def _plan(parts, changes, original, joints):
    return CostPlan(
        name="original" if original else "optimum", original=original,
        scope="subset" if joints is None else "board", joints_per_board=joints,
        lines=tuple(CostLine(designator=p.designator, quantity=p.quantity,
                             lcsc=changes.get(p.designator, p.source_lcsc)) for p in parts),
    )


def _assignments(refs, parts, options, groups, constraints):
    """同一 BOM 合并行拆出的等价位号只枚举分配数量，不枚举排列。

    只有候选、原件、数量、证据、约束完全一致且不涉及配对和锁定的位号才可交换。
    """
    grouped = {ref for members in groups.values() for ref in members}
    # G20 要求配对组全换或全留。重叠组传递合并，不按共享料号合并。
    blocks = list(_clusters({r: () for r in refs if r in grouped}, groups))
    toggles = [(True, False) if all(len(options[r]) > 1 for r in block) else (False,)
               for block in blocks]
    buckets = defaultdict(list)
    for ref in refs:
        if ref in grouped:
            continue
        row = parts[ref]
        if ref in constraints.locked_refs or row.protected_lock:
            key = (ref,)
        else:
            key = (options[ref], row.model_dump_json(exclude={"designator", "source_line"}),
                   constraints.sites.get(ref, Site()).model_dump_json())
        buckets[key].append(ref)
    members = tuple(buckets.values())
    # 固定排序使并列时优先选择字典序最小的变更集合。
    choices = [combinations_with_replacement((*options[rs[0]][1:], options[rs[0]][0]), len(rs))
               for rs in members]
    for allocation in product(*choices):
        free = {ref: code for rs, codes in zip(members, allocation, strict=True)
                for ref, code in zip(rs, codes, strict=True) if code != parts[ref].source_lcsc}
        for mask in product(*toggles):
            active = [r for block, on in zip(blocks, mask, strict=True) if on for r in block]
            for codes in product(*(options[r][1:] for r in active)):
                picked = free | dict(zip(active, codes, strict=True))
                yield {r: picked[r] for r in refs if r in picked}


def optimize(gates: GateEngine, bom: ParsedBom, candidates: dict[str, tuple[str, ...]],
             constraints: Constraints, *, alpha=ZERO, joints_per_board=None) -> Optimization:
    """在拟选料号中找全局最低的可自动推荐成本。逐组合重跑供货、组约束和硬门禁。

    同封装且无工艺待核项的组合才可自动推荐，整板共同费用不影响簇间独立性。
    """
    variant = constraints.variant_id
    if any(i.variant_id == variant or i.designator is None for i in bom.issues):
        raise PricingError("invalid_bom_rows")
    rows = [p for p in bom.parts if p.variant_id == variant]
    parts = {p.designator: p for p in rows if not p.dnp}
    if len({p.designator for p in rows}) != len(rows) or not parts:
        raise PricingError("unique_populated_designators")
    if set(candidates) - {p.designator for p in rows}:
        raise PricingError("unknown_designator")
    if any(not p.source_lcsc for p in parts.values()):
        raise PricingError("source_lcsc")
    cost = TCOEngine(gates.catalog, gates.rules, alpha=alpha)
    options = {}
    groups = defaultdict(set, {name: set(refs) for name, refs in constraints.groups.items()})
    for ref, part in sorted(parts.items()):
        if part.ref_group:
            groups[part.ref_group].add(ref)
        codes = candidates.get(ref, ())
        if isinstance(codes, str):
            raise ValueError("每个位号的候选必须是料号序列")
        valid = set(codes).intersection(cost.index) - {part.source_lcsc}
        options[ref] = (part.source_lcsc, *sorted(valid))
    for v, name, ref in bom.group_members:
        if v == variant:
            groups[name].add(ref)
    boards = constraints.boards
    baseline = cost.quote(_plan(parts.values(), {}, True, joints_per_board), boards)
    chosen, evidence = {}, []
    evaluated = clusters = 0
    with localcontext(MONEY_CONTEXT):
        for refs in _clusters(options, groups):
            clusters += 1
            subset = [parts[r] for r in refs]
            original = cost.quote(_plan(subset, {}, True, None), boards)
            best_key = (original.total_cny, 0, ())
            best, decisions = {}, ()
            if any(i.purchase.ambiguous for i in original.items):
                raise PricingError("ambiguous_baseline_loss")
            for changes in _assignments(refs, parts, options, groups, constraints):
                evaluated += 1
                if not changes:
                    continue
                if any(set(changes).intersection(group) and not group.issubset(changes)
                       for group in groups.values()):
                    continue
                try:
                    estimate = cost.quote(_plan(subset, changes, False, None), boards)
                except PricingError:
                    continue
                key = (estimate.total_cny, len(changes), tuple(changes.items()))
                if key >= best_key or any(i.purchase.ambiguous for i in estimate.items):
                    continue
                results = gates._evaluate(bom, changes, constraints,
                                          savings=original.total_cny - estimate.total_cny)
                if (len(results) == len(changes) and
                        all(d.verdict == Verdict.APPROVED_CANDIDATE and not d.eco_only for d in results)):
                    best_key, best, decisions = key, changes, results
            chosen.update(best)
            evidence.extend(decisions)
        optimum = cost.quote(_plan(parts.values(), chosen, False, joints_per_board), boards)
        savings = baseline.total_cny - optimum.total_cny
        return Optimization(baseline, optimum, chosen, tuple(evidence), savings, clusters, evaluated)
