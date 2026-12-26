"""§5.1 成本核算。只做算术估算，不能用估算结果代替 G01–G22 的准入。"""

from collections import Counter
from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_UP, localcontext
from math import lcm
from typing import Annotated, Literal, Self

from pydantic import Field, StrictBool, TypeAdapter, model_validator

from bomshift.schemas import (
    CatalogPart, CatalogSnapshot, Contract, Count, Lcsc, Nonnegative, PositiveCount,
    PricingRuleSnapshot, RevisionCostProfile, SourceType, Text, round_cny,
)

MONEY_CONTEXT = Context(prec=64, rounding=ROUND_HALF_UP)
ZERO = Decimal("0.00")
Fraction = Annotated[Nonnegative, Field(le=1)]
_FRACTION = TypeAdapter(Fraction)
_COUNT = TypeAdapter(PositiveCount)


class PricingError(ValueError):
    """缺报价、损耗不收敛或关键成本缺失时中止计算，禁止用零填补。"""

    def __init__(self, *fields: str):
        self.missing_fields = fields
        super().__init__("INSUFFICIENT_EVIDENCE: " + ", ".join(fields))


class CostLine(Contract):
    designator: Text
    lcsc: Lcsc
    quantity: PositiveCount
    dnp: StrictBool = False


class CostPlan(Contract):
    name: Text
    lines: tuple[CostLine, ...] = Field(min_length=1)
    scope: Literal["subset", "board"]
    joints_per_board: Count | None = None
    extra_fixed_cny: Nonnegative = ZERO
    extra_per_board_cny: Nonnegative = ZERO
    cross_package: StrictBool = False
    revision_cny: Nonnegative | None = None
    revision_profile: RevisionCostProfile | None = None
    original: StrictBool = False

    @model_validator(mode="after")
    def check_plan(self) -> Self:
        if len({line.designator for line in self.lines}) != len(self.lines):
            raise ValueError("G22 重复位号")
        if self.scope == "board" and self.joints_per_board is None:
            raise ValueError("整板估算必须声明每板总焊点数")
        if self.revision_cny is not None and self.revision_profile is not None:
            raise ValueError("改版总额与分项只能提供一种")
        if self.original and self.cross_package:
            raise ValueError("基准方案不能是改版方案")
        return self

    def quantities(self) -> dict[str, int]:
        quantities = Counter()
        for line in self.lines:
            if not line.dnp:
                quantities[line.lcsc] += line.quantity
        return dict(sorted(quantities.items()))


@dataclass(frozen=True, slots=True)
class Purchase:
    need: int
    loss: int
    buy: int
    unit_price: Decimal
    tier_start: int
    iterations: int
    review: bool
    ambiguous: bool

    @property
    def excess(self):
        return self.buy - self.need - self.loss


def _tier(part, quantity):
    for tier in reversed(part.price_tiers):
        if tier.min_qty <= quantity:
            if tier.max_qty is not None and quantity > tier.max_qty:
                raise PricingError("price_tiers.max_qty")
            return tier
    raise PricingError("price_tiers.min_qty")


def _pack(part, required):
    if part.library_tier == "private_reel":
        step = lcm(part.reel_qty, part.mpq)
        return ((max(required, part.moq) + step - 1) // step) * step
    return max(part.moq, ((required + part.mpq - 1) // part.mpq) * part.mpq)


def _loss_policy(part, rules):
    library = part.library_tier
    if library == "private_reel":
        if not rules.private_reel.enabled or not part.reel_qty:
            raise PricingError("private_reel.enabled", "reel_qty")
        library = rules.private_reel.loss_tier
        if library is None:
            raise PricingError("private_reel_loss_policy")
    if library == "basic":
        return None
    if part.pin_count is None:
        raise PricingError("pin_count")
    return next(group for group in rules.attrition_loss_table.extended
                if group.min_pins <= part.pin_count and
                (group.max_pins is None or part.pin_count <= group.max_pins))


def solve_purchase(part: CatalogPart, need: int, rules: PricingRuleSnapshot) -> Purchase:
    """按验算器从净需求档起算，最多五轮。另查多解，禁止把歧义用于自动推荐。"""
    _COUNT.validate_python(need)
    missing = [key for key in ("library_tier", "price_tiers", "moq", "mpq") if not getattr(part, key)]
    if missing:
        raise PricingError(*missing)
    group = _loss_policy(part, rules)

    def loss_at(price):
        if group is None:
            return rules.attrition_loss_table.basic
        return next(b.loss for b in group.bands if b.price_lt is None or price < b.price_lt)

    # MOQ 可能已高于净需求，且报价表只从 MOQ 起列。
    tier = _tier(part, max(need, part.price_tiers[0].min_qty))
    for iteration in range(1, 6):
        loss = loss_at(tier.unit_price)
        buy = _pack(part, need + loss)
        actual = _tier(part, buy)
        if actual.unit_price == tier.unit_price:
            break
        tier = actual
    else:
        raise PricingError("loss_fixed_point")

    ambiguous = False
    if group and len(part.price_tiers) > 1:
        for band in group.bands:
            if band.loss == loss:
                continue
            other = _pack(part, need + band.loss)
            if other < part.price_tiers[0].min_qty:
                continue
            if loss_at(_tier(part, other).unit_price) == band.loss:
                ambiguous = True
                break
    return Purchase(need, loss, buy, actual.unit_price, actual.min_qty, iteration,
                    bool(group and group.review), ambiguous)


@dataclass(frozen=True, slots=True)
class ItemCost:
    lcsc: str
    per_board: int
    purchase: Purchase
    buy_cny: Decimal
    excess_cny: Decimal
    salvage_cny: Decimal
    feeder_cny: Decimal
    reel_amortized_unit_cny: Decimal | None
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Estimate:
    name: str
    boards: int
    scope: str
    items: tuple[ItemCost, ...]
    buy_cny: Decimal
    salvage_cny: Decimal
    setup_cny: Decimal
    engineering_cny: Decimal
    stencil_cny: Decimal
    solder_cny: Decimal
    extra_cny: Decimal
    revision_cny: Decimal
    cash_cny: Decimal
    total_cny: Decimal
    unit_cny: Decimal
    snapshot_ids: tuple[str, str]
    source_types: tuple[SourceType, SourceType]
    warnings: tuple[str, ...]


def _revision(plan, rules):
    if plan.revision_cny is not None:
        return round_cny(plan.revision_cny)
    profile = plan.revision_profile
    if not profile and not plan.cross_package:
        return ZERO
    profile = profile or rules.revision_cost_profile
    fields = profile.model_dump(exclude={"require_confirmation"})
    missing = [name for name, value in fields.items() if value is None]
    if missing:
        raise PricingError(*missing)
    return round_cny(sum(fields.values(), ZERO))


class TCOEngine:
    """对明确指定的配置估算成本。跨封装及其他待复核方案只供比较。"""

    def __init__(self, catalog: CatalogSnapshot, rules: PricingRuleSnapshot, *, alpha=ZERO):
        self.catalog, self.rules = catalog, rules
        self.index = {part.lcsc: part for part in catalog.parts}
        self.alpha = _FRACTION.validate_python(alpha)
        self.mode = rules.modes[rules.order_mode]

    def _item(self, code, quantity, boards):
        part = self.index.get(code)
        if part is None:
            raise PricingError(code)
        p = solve_purchase(part, boards * quantity, self.rules)
        cost = round_cny(p.buy * p.unit_price)
        feeder = round_cny(getattr(self.mode.feeder_change_fee, part.library_tier))
        leftover = p.excess * p.unit_price
        salvage = round_cny(self.alpha * leftover)
        warnings = []
        if p.ambiguous:
            warnings.append("MULTIPLE_LOSS_FIXED_POINTS")
        if p.review:
            warnings.append("LARGE_IC_REVIEW")
        if p.excess:
            warnings.append("EXCESS_INVENTORY")
        if part.stock is None:
            warnings.append("UNKNOWN_STOCK")
        elif p.buy > part.stock:
            warnings.append("INSUFFICIENT_STOCK")
        amortized = None
        if part.library_tier == "private_reel":
            warnings.append("PRIVATE_REEL_FULL_PURCHASE")
            # 整盘最终全部用完时，单颗分摊本次入料现金支出及换料费。
            amortized = ((cost + feeder) / p.buy).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return ItemCost(code, quantity, p, cost, round_cny(leftover), salvage, feeder, amortized, tuple(warnings))

    def quote(self, plan: CostPlan, boards: int) -> Estimate:
        _COUNT.validate_python(boards)
        with localcontext(MONEY_CONTEXT):
            return self.quote_plan(plan, plan.quantities(), boards)

    def quote_plan(self, plan, quantities, boards):
        items = tuple(self._item(code, q, boards) for code, q in quantities.items())
        buy = sum((item.buy_cny for item in items), ZERO)
        salvage = sum((item.salvage_cny for item in items), ZERO)
        setup = sum((item.feeder_cny for item in items), ZERO)
        engineering = stencil = solder = ZERO
        if plan.scope == "board":
            mode = self.mode
            if mode.engineering_fee_cny is None or mode.stencil_fee_cny is None:
                raise PricingError("engineering_fee_cny/stencil_fee_cny")
            engineering, stencil = round_cny(mode.engineering_fee_cny), round_cny(mode.stencil_fee_cny)
            joints = boards * plan.joints_per_board
            if joints:
                if not mode.solder_joint_fee_table:
                    raise PricingError("solder_joint_fee_table")
                tier = next(t for t in reversed(mode.solder_joint_fee_table) if t.min_joints <= joints)
                solder = round_cny(joints * tier.unit_price)
        revision = _revision(plan, self.rules)
        extra = round_cny(plan.extra_fixed_cny + plan.extra_per_board_cny * boards)
        cash = engineering + stencil + solder + buy + setup + extra + revision
        total = cash - salvage
        warnings = [f"{i.lcsc}:{w}" for i in items for w in i.warnings]
        if plan.cross_package:
            warnings.append("G10_L3_ECO_ONLY")
        return Estimate(plan.name, boards, plan.scope, items, buy, salvage, setup, engineering,
                        stencil, solder, extra, revision, cash, total, round_cny(total / boards),
                        (self.catalog.snapshot_id, self.rules.snapshot_id),
                        (self.catalog.source_type, self.rules.source_type), tuple(warnings))

    _quote = quote_plan
