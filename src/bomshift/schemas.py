"""BOMShift §3 数据契约。只验证输入与结论的一致性，不执行门禁或定价。"""

import hashlib
import json
import re
from decimal import ROUND_HALF_UP, Decimal, localcontext
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StrictBool,
    StrictInt, StringConstraints, model_serializer, model_validator,
)


def _exact(value: object) -> Decimal:
    if type(value) not in (str, int, Decimal):
        raise ValueError("十进制数应使用字符串、整数或 Decimal，禁止 float 和 bool")
    # Decimal 构造器会忽略任意位置的下划线，外部快照不允许这种隐式修复。
    if isinstance(value, str) and not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value
    ):
        raise ValueError("快照必须使用无分隔符的十进制或科学记数法")
    try:
        number = Decimal(value)
    except ArithmeticError as exc:
        raise ValueError("无效十进制数") from exc
    if not number.is_finite():
        raise ValueError("禁止 NaN 和 Infinity")
    return number


def round_cny(value: Decimal) -> Decimal:
    """只在金额结算时舍入到分，快照中的单价和阈值保留原精度。"""
    number = _exact(value)
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, number.adjusted() + 4)
        return number.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Lcsc = Annotated[str, Field(pattern=r"^C[0-9]+$")]
GateId = Annotated[str, Field(pattern=r"^G(0[1-9]|1[0-9]|2[0-2])$")]
Count = Annotated[StrictInt, Field(ge=0)]
PositiveCount = Annotated[StrictInt, Field(gt=0)]
Exact = Annotated[Decimal, BeforeValidator(_exact)]
Nonnegative = Annotated[Exact, Field(ge=0)]
Positive = Annotated[Exact, Field(gt=0)]
Unit = Literal["Ω", "F", "H"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class FieldProvenance(StrEnum):
    SOURCE_FILE = "SOURCE_FILE"
    SNAPSHOT = "SNAPSHOT"
    DATASHEET_VERIFIED = "DATASHEET_VERIFIED"
    USER_DECLARED = "USER_DECLARED"
    UNKNOWN = "UNKNOWN"


class SourceType(StrEnum):
    BASIC_REF_DB = "BASIC_REF_DB"
    OFFICIAL_API = "OFFICIAL_API"
    USER_EXPORT_CSV = "USER_EXPORT_CSV"
    USER_EXPORT_XLSX = "USER_EXPORT_XLSX"
    MANUAL_VERIFIED = "MANUAL_VERIFIED"
    DEMO_SYNTHETIC = "DEMO_SYNTHETIC"


class Specs(Contract):
    value_base: Nonnegative | None = None
    unit: Unit | None = None
    voltage_rating_v: Positive | None = None
    operating_voltage_v: Nonnegative | None = None
    dielectric: Text | None = None
    tolerance_pct: Nonnegative | None = None
    temp_min_c: Exact | None = None
    temp_max_c: Exact | None = None
    height_mm: Positive | None = None
    power_rating_w: Positive | None = None
    current_rating_a: Positive | None = None
    esr_ohm: Nonnegative | None = None
    dcr_ohm: Nonnegative | None = None
    saturation_current_a: Positive | None = None
    tempco_ppm: Nonnegative | None = None
    dc_bias_retention_pct: Annotated[Nonnegative, Field(le=100)] | None = None
    forward_voltage_v: Positive | None = None
    junction_capacitance_pf: Nonnegative | None = None
    supply_min_v: Nonnegative | None = None
    supply_max_v: Positive | None = None
    output_voltage_v: Positive | None = None
    enable_polarity: Literal["HIGH", "LOW", "NONE"] | None = None
    vih_min_v: Nonnegative | None = None
    vil_max_v: Nonnegative | None = None
    voh_min_v: Nonnegative | None = None
    vol_max_v: Nonnegative | None = None
    drive_current_a: Positive | None = None

    @model_validator(mode="after")
    def check_bounds(self) -> Self:
        if self.supply_min_v is not None and self.supply_max_v is not None:
            if self.supply_min_v > self.supply_max_v:
                raise ValueError("供电范围反向")
        if self.temp_min_c is not None and self.temp_max_c is not None:
            if self.temp_min_c > self.temp_max_c:
                raise ValueError("最低温度高于最高温度")
        if self.unit in ("F", "H") and self.value_base == 0:
            raise ValueError("电容、电感标称值应为正数")
        return self


class ParsedSpecs(Specs):
    category: Text

    @model_validator(mode="after")
    def check_unit(self) -> Self:
        if (self.value_base is None) != (self.unit is None):
            raise ValueError("归一化标称值和单位须同时提供")
        expected = {"resistor": "Ω", "mlcc_cap": "F", "capacitor": "F", "inductor": "H"}
        if self.unit is not None and expected.get(self.category, self.unit) != self.unit:
            raise ValueError("器件类别和单位不一致")
        return self


class NormalizedPart(Contract):
    designator: Text
    source_line: PositiveCount | None = None
    quantity: PositiveCount = 1
    variant_id: Text | None = None
    ref_group: Text | None = None
    source_lcsc: Lcsc | None = None
    source_footprint: Text | None = None
    raw_value: Text
    parsed_specs: ParsedSpecs
    dnp: StrictBool
    protected_lock: StrictBool
    lock_reason: Text | None = None
    net_refs: tuple[Text, ...] = ()
    field_provenance: dict[Text, FieldProvenance] = Field(min_length=1)

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        for key, origin in self.field_provenance.items():
            if key in type(self.parsed_specs).model_fields:
                if getattr(self.parsed_specs, key) is None and origin != FieldProvenance.UNKNOWN:
                    raise ValueError(f"{key} 缺值，来源只能是 UNKNOWN")
        return self


class Snapshot(Contract):
    snapshot_id: Text
    captured_at: AwareDatetime
    source_type: SourceType
    currency: Literal["CNY"]

    def fingerprint(self) -> str:
        """规范化契约内容的版本指纹，独立于 YAML/JSON 的缩进和键顺序。"""
        payload = json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class PriceTier(Contract):
    min_qty: PositiveCount
    unit_price: Nonnegative
    max_qty: PositiveCount | None = None

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        # 无上限的旧快照保留原序列化形式和证据指纹。
        data = handler(self)
        if self.max_qty is None:
            data.pop("max_qty", None)
        return data


class PadGeometry(Contract):
    length_mm: Positive
    width_mm: Positive
    pitch_mm: Positive


class CatalogPart(Contract):
    lcsc: Lcsc
    mpn: Text
    manufacturer: Text
    category: Text
    footprint: Text | None = None
    pin_count: PositiveCount | None = None
    pin_map: dict[Text, Text] | None = None
    pads: PadGeometry | None = None
    default_mux: dict[Text, Text] | None = None
    exposed_pad: Text | None = None
    internal_shorts: tuple[tuple[Text, ...], ...] | None = None
    pin1_mark: Text | None = None
    tape_rotation_deg: Exact | None = None
    tape_length_mm: Nonnegative | None = None
    specs: Specs
    library_tier: Literal["basic", "extended", "private_reel"] | None = None
    stock: Count | None = None
    moq: PositiveCount | None = None
    mpq: PositiveCount | None = None
    reel_qty: PositiveCount | None = None
    eol_status: Literal["ACTIVE", "EOL", "OBSOLETE", "NRND", "LAST_TIME_BUY", "UNKNOWN"] | None = None
    eol_source: Text | None = None
    price_tiers: tuple[PriceTier, ...] | None = None
    datasheet_ref: Text | None = None
    param_confidence: Text | None = None

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        # 未记录生命周期来源的旧快照保持原来的证据指纹。
        data = handler(self)
        if self.eol_source is None:
            data.pop("eol_source", None)
        return data

    @model_validator(mode="after")
    def check_tiers(self) -> Self:
        starts = [tier.min_qty for tier in self.price_tiers or ()]
        if starts != sorted(set(starts)):
            raise ValueError("阶梯价起订量必须严格递增")
        for i, tier in enumerate(self.price_tiers or ()):
            if tier.max_qty is not None and (tier.max_qty < tier.min_qty or
                    (i + 1 < len(starts) and tier.max_qty >= starts[i + 1])):
                raise ValueError("阶梯价范围反向或重叠")
        return self


class CatalogSnapshot(Snapshot):
    parts: tuple[CatalogPart, ...]

    @model_validator(mode="after")
    def unique_parts(self) -> Self:
        if len({item.lcsc for item in self.parts}) != len(self.parts):
            raise ValueError("快照内立创料号重复")
        return self


class FeederFees(Contract):
    basic: Nonnegative
    extended: Nonnegative
    private_reel: Nonnegative


class JointTier(Contract):
    min_joints: PositiveCount
    unit_price: Nonnegative


class ModeFees(Contract):
    engineering_fee_cny: Nonnegative | None
    stencil_fee_cny: Nonnegative | None
    feeder_change_fee: FeederFees
    solder_joint_fee_table: tuple[JointTier, ...] | None

    @model_validator(mode="after")
    def check_joint_tiers(self) -> Self:
        if self.solder_joint_fee_table is not None:
            starts = [tier.min_joints for tier in self.solder_joint_fee_table]
            if not starts or starts[0] != 1 or starts != sorted(set(starts)):
                raise ValueError("焊点数阶梯须从 1 开始且严格递增")
        return self


class PrivateReel(Contract):
    enabled: StrictBool
    require_full_reel: Literal[True]
    require_private_library: Literal[True]
    loss_tier: Literal["basic", "extended"] | None = None


class LossBand(Contract):
    price_lt: Positive | None
    loss: Count


class PinRange(Contract):
    min_pins: PositiveCount
    max_pins: PositiveCount | None
    review: StrictBool = False
    bands: tuple[LossBand, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_ranges(self) -> Self:
        if self.max_pins is not None and self.min_pins > self.max_pins:
            raise ValueError("引脚区间反向")
        limits = [band.price_lt for band in self.bands]
        if limits.pop() is not None or None in limits or limits != sorted(set(limits)):
            raise ValueError("价格上界须严格递增且仅末档为 null")
        return self


class AttritionTable(Contract):
    basic: Count
    extended: tuple[PinRange, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_coverage(self) -> Self:
        expected = 1
        for group in self.extended:
            if group.min_pins != expected:
                raise ValueError("引脚区间有空档或重叠")
            expected = group.max_pins + 1 if group.max_pins is not None else None
        if expected is not None:
            raise ValueError("末档引脚数不得设上界")
        return self


class RevisionCostProfile(Contract):
    require_confirmation: Literal[True]
    layout_labor_cny: Nonnegative | None
    pcb_reproto_cny: Nonnegative | None
    test_validation_cny: Nonnegative | None
    scrap_old_inventory_cny: Nonnegative | None
    recert_cny: Nonnegative | None


class PricingRuleSnapshot(Snapshot):
    snapshot_max_age_days: PositiveCount
    order_mode: Literal["economic", "standard"]
    modes: dict[Literal["economic", "standard"], ModeFees] = Field(min_length=2)
    private_reel: PrivateReel
    attrition_loss_table: AttritionTable
    min_tape_length_mm: Positive
    revision_cost_profile: RevisionCostProfile


class Verdict(StrEnum):
    APPROVED_CANDIDATE = "APPROVED_CANDIDATE"
    CONDITIONAL_REVIEW = "CONDITIONAL_REVIEW"
    REJECTED = "REJECTED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class DecisionEnvelope(Contract):
    """校验上游给出的证据摘要。硬拒绝优先，不能用待核或收益掩盖。"""

    assignment_mode: Literal["REPLACE", "FIRST_ASSIGN"] = "REPLACE"
    group_savings_cny: Nonnegative | None = None
    verdict: Verdict
    reasons: tuple[Text, ...] = Field(min_length=1)
    designator: Text | None = None
    candidate_lcsc: Lcsc | None = None
    source_line: PositiveCount | None = None
    variant_id: Text | None = None
    snapshot_ids: tuple[Text, ...] = ()
    snapshot_fingerprints: tuple[Text, ...] = ()
    source_types: tuple[SourceType, ...] = ()
    eval_clock: AwareDatetime | None = None
    policy_id: Text | None = None
    checked_gates: tuple[GateId, ...] = ()
    field_provenance: dict[Text, FieldProvenance] = Field(default_factory=dict)
    revision_cost_profile: RevisionCostProfile | None = None
    eco_only: StrictBool = False
    rejected_gates: tuple[GateId, ...] = ()
    review_gates: tuple[GateId, ...] = ()
    insufficient_gates: tuple[GateId, ...] = ()
    missing_fields: tuple[Text, ...] = ()
    next_action: Text | None = None
    all_gates_passed: StrictBool = False
    evidence_complete: StrictBool = False
    benefit: Literal["cost", "risk", "both"] | None = None

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        data = handler(self)
        if self.assignment_mode == "REPLACE":
            data.pop("assignment_mode", None)
        return data

    @model_validator(mode="after")
    def consistent_verdict(self) -> Self:
        insufficient = bool(self.missing_fields or self.insufficient_gates)
        if insufficient and self.evidence_complete:
            raise ValueError("缺证时不可声明证据完整")
        if self.all_gates_passed and (self.rejected_gates or self.review_gates or insufficient):
            raise ValueError("存在阻断或待核项时不可声明门禁全过")
        if "G21" in self.insufficient_gates and not self.missing_fields:
            raise ValueError("G21 必须列出 missing_fields")
        if self.rejected_gates:
            required = Verdict.REJECTED
        elif insufficient:
            required = Verdict.INSUFFICIENT_EVIDENCE
        elif self.review_gates:
            required = Verdict.CONDITIONAL_REVIEW
        elif self.all_gates_passed and self.evidence_complete and (self.benefit or self.assignment_mode == "FIRST_ASSIGN"):
            required = Verdict.APPROVED_CANDIDATE
        else:
            raise ValueError("没有支持该结论的门禁记录或收益证据")
        if self.verdict != required:
            raise ValueError(f"判定与证据不符，应为 {required.value}")
        if required in (Verdict.INSUFFICIENT_EVIDENCE, Verdict.CONDITIONAL_REVIEW):
            if self.next_action is None:
                raise ValueError("待核时必须提供补采或复核指引")
        return self
