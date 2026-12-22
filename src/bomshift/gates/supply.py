"""G14–G17。只判定能否供齐与是否需要复核，不计算成本或选择最优方案。"""

from datetime import timedelta

from bomshift.gates.context import Check


def freshness(c: Check, catalog):
    for snapshot in (catalog, c.rules):
        age = c.cfg.eval_clock - snapshot.captured_at
        if age < timedelta(0):
            c.lack("G17", "valid_captured_at")
        elif age > timedelta(days=c.rules.snapshot_max_age_days):
            c.warn("G17", f"STALE_SNAPSHOT {snapshot.snapshot_id} 已过去 {age.days} 天，请更新快照")


def _required_units(c: Check, need: int):
    """在快照有限分档中验证自洽的采购数量。多解或无解时禁止猜测损耗。"""
    part = c.new
    for name in ("price_tiers", "library_tier", "moq", "mpq"):
        if not getattr(part, name):
            c.lack("G16", "candidate." + name)
    if not (part.price_tiers and part.library_tier and part.moq and part.mpq):
        return None
    table = c.rules.attrition_loss_table
    if part.library_tier == "private_reel":
        if not c.rules.private_reel.enabled or not part.reel_qty:
            c.lack("G16", "private_reel.enabled", "reel_qty")
        c.warn("G16", "整盘私有库需确认整盘采购与入库")
        c.lack("G14", "private_reel_loss_policy")
        return None
    if part.library_tier == "basic":
        losses = {table.basic}
    else:
        if part.pin_count is None:
            c.lack("G14", "candidate.pin_count")
            return None
        group = next(g for g in table.extended
                     if g.min_pins <= part.pin_count and (g.max_pins is None or part.pin_count <= g.max_pins))
        if group.review:
            c.warn("G16", "大芯片需人工复核上机与损耗")
        losses = {band.loss for band in group.bands}

    matches = []
    for loss in sorted(losses):
        required = need + loss
        buy = max(part.moq, ((required + part.mpq - 1) // part.mpq) * part.mpq)
        tier = next((t for t in reversed(part.price_tiers) if t.min_qty <= buy), None)
        if tier is None:
            continue
        if part.library_tier == "extended":
            actual = next(b.loss for b in group.bands if b.price_lt is None or tier.unit_price < b.price_lt)
            if actual != loss:
                continue
        matches.append((loss, buy))
    if len(matches) != 1:
        c.lack("G16", "unique_price_loss_tier")
        return None
    loss, buy = matches[0]
    c.note("G14", f"合计需求 {need}，损耗 {loss}，需采购 {buy}")
    if buy > need + loss:
        c.warn("G16", f"MOQ/MPQ 导致额外采购 {buy - need - loss} 颗")
    return buy


def lifecycle(c: Check):
    part = c.new
    policy = c.gates["G15"]
    if part.eol_status in policy["reject"]:
        c.reject("G15", f"{part.lcsc} 已进入 {part.eol_status}")
    elif part.eol_status in policy["review"]:
        c.warn("G15", f"生命周期为 {part.eol_status}")
    elif part.eol_status != "ACTIVE":
        c.lack("G15", "candidate.eol_status")
    if c.old and c.old.eol_status in (None, "UNKNOWN"):
        c.lack("G15", "source.eol_status")
    if c.old and c.old.eol_status in policy["review"] + policy["reject"] and part.eol_status == "ACTIVE":
        c.risk_gain = True
        c.note("G15", f"原件 {c.old.eol_status}，候选 ACTIVE，降低停产风险")


def supply(c: Check, need: int):
    part = c.new
    if part.stock is None:
        c.lack("G14", "candidate.stock")
    elif part.stock < need:
        c.reject("G14", f"库存 {part.stock} 低于净需求 {need}")
    if part.tape_length_mm is None:
        c.lack("G16", "candidate.tape_length_mm")
    elif part.tape_length_mm < c.rules.min_tape_length_mm:
        c.warn("G16", "编带短于最小上机长度，请确认补量或手焊")
    buy = _required_units(c, need)
    if buy is not None and part.stock is not None:
        if part.stock < buy:
            c.reject("G14", f"库存 {part.stock} 不能覆盖采购量 {buy}")
        elif c.cfg.stock_safety_factor and part.stock < buy * c.cfg.stock_safety_factor:
            c.warn("G14", "库存未达到声明的安全倍数")
