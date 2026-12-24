"""Compile fixed demo plans and Python gate decisions into compact, auditable breakpoints."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
import json
from math import lcm
from pathlib import Path

from bomshift.pricing.tco import solve_purchase
from bomshift.ui.presets import CASES, COMPONENTS, LIMIT, MODES, Selection, metadata, preset, sample


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def cents(value):
    if value * 100 != int(value * 100):
        raise ValueError("成本分项不是整数分")
    return int(value * 100)


def material(engine, code, quantity):
    """Python resolves attrition, price tiers and ambiguous fixed points before export."""
    part = engine.index[code]
    reel = part.library_tier == "private_reel"
    step = lcm(part.reel_qty, part.mpq) if reel else part.mpq
    minimum = ((part.moq + step - 1) // step) * step if reel else part.moq
    tiers = []
    for n in range(1, LIMIT + 1):
        p = solve_purchase(part, n * quantity, engine.rules)
        values = [p.loss, *(p.unit_price * 100).as_integer_ratio()]
        if not tiers or tiers[-1][1:] != values:
            tiers.append([n, *values])
    return dict(code=code, quantity=quantity, minimum=minimum, step=step, tiers=tiers)


def plan_spec(project, plan, parts, n):
    if plan.scope != "subset" or plan.extra_per_board_cny:
        raise ValueError("离线样本仅支持可控子集和固定附加费")
    q = project.cost.quote(plan, n)
    items = []
    for code, quantity in plan.quantities().items():
        key = f"{code}/{quantity}"
        if key not in parts:
            parts[key] = material(project.cost, code, quantity)
        items.append(key)
    return dict(items=items, setup=cents(q.setup_cny), revision=cents(q.revision_cny), extra=cents(q.extra_cny))


def transitions(states):
    # MPQ may cause periodic review (e.g. only multiples of five are eligible).
    # Choose the smallest exact run table over the residue classes, never interpolate.
    def runs(period):
        result = []
        for offset in range(period):
            seq = states[offset::period]
            result.append([[offset + 1 + i * period, v] for i, v in enumerate(seq)
                           if not i or seq[i - 1] != v])
        return result
    return min((runs(i) for i in range(1, 17)), key=lambda t: sum(map(len, t)) + len(t))


def pack(selection):
    with preset(selection) as project:
        meta = metadata(project)
        curve = meta.pop("curve")
        digest = sha256()
        if curve:
            digest.update(encode(curve["views"]))
            curve["plans"] = list(curve.pop("views")["5000"]["lines"])
        parts, plans, audits, warnings, policies, states = {}, {}, [], [], [], []

        def intern(table, value):
            if value not in table:
                table.append(value)
            return table.index(value)

        for n in range(1, LIMIT + 1):
            row = sample(project, n)
            costs = row["costs"]
            if costs.keys() - plans.keys():
                _, active = project.batch(n)
                for name in costs.keys() - plans.keys():
                    plans[name] = plan_spec(project, active[name], parts, n)
            amounts = [[name, item["total_cny"], *(item[k] for k in COMPONENTS)]
                       for name, item in costs.items()]
            digest.update(encode([amounts, row["savings_cny"], row["selected"], row["recommended_plan"],
                                  row["checks"], row["warnings"], row["eco"]]))
            policy = dict(selected=row["selected"], recommended_plan=row["recommended_plan"],
                          active=list(costs), eco=row["eco"], audit=intern(audits, row["checks"]),
                          warnings=[intern(warnings, w) for w in row["warnings"]])
            states.append(intern(policies, policy))
        data = dict(meta=meta, curve=curve, parts=parts, plans=plans, alpha=project.cost.alpha.as_integer_ratio(),
                    audits=audits, warnings=warnings, policies=policies, runs=transitions(states))
        return selection.key(), data, digest.hexdigest()


def build(target, proofs=None):
    from bomshift.ui.server import page
    selections = [Selection(case=case, mode=mode, g10=g10, boards=5)
                  for case in CASES for mode in (MODES if case != "field" else ("economic",))
                  for g10 in ((False, True) if case == "case3" else (False,))]
    packed, checks = {}, {}
    with ProcessPoolExecutor(max_workers=4) as pool:
        for name, data, digest in pool.map(pack, selections):
            packed[name], checks[name] = data, digest
            print(name, LIMIT, len(encode(data)), flush=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    html = page(packed=packed)
    if len(html) >= 300000:
        raise ValueError(f"离线工作台超出大小限制 {len(html)}")
    with target.open("xb") as f:
        f.write(html)
    if proofs:
        with proofs.open("xb") as f:
            f.write(encode(checks))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--proofs", type=Path)
    args = parser.parse_args()
    build(args.out, args.proofs)
