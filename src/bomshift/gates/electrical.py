"""G01–G06。只按已声明的工作条件、原件和候选规格比较。"""

from operator import eq, ge, le

from bomshift.gates.context import Check
from bomshift.normalize.categories import CAPS, DIODES, ICS, PASSIVES, normalize_category
from bomshift.schemas import FieldProvenance


def _ratings(c: Check, kind: str):
    s = c.site
    op = c.original("operating_voltage_v")
    if s.operating_voltage_v is not None:
        if op is not None and op != s.operating_voltage_v:
            c.ambiguous("工作电压声明冲突", "operating_voltage_v")
        op = s.operating_voltage_v
        c.origins["operating_voltage_v"] = FieldProvenance.USER_DECLARED
    if kind in CAPS | DIODES or op is not None or c.original("voltage_rating_v") is not None:
        c.compare("G01", "voltage_rating_v", ge)
        if op is not None:
            factor = s.k_v or c.gates["G01"]["k_v"]
            if factor is None:
                c.lack("G01", "k_v")
            elif c.new.specs.voltage_rating_v is not None and c.new.specs.voltage_rating_v < factor * op:
                c.reject("G01", f"耐压低于降额要求 {factor * op} V")

    checks = [
        ("power", "power_rating_w", s.operating_power_w,
         s.max_power_utilization or c.gates["G02"]["max_power_utilization"], kind in DIODES | {"resistor"}),
        ("current", "current_rating_a", s.operating_current_a, s.max_current_utilization,
         kind in DIODES | {"inductor", "ldo", "buck"}),
    ]
    for name, key, load, limit, required in checks:
        if required or load is not None or c.original(key) is not None:
            c.compare("G02", key, ge)
            if load is not None:
                rating = getattr(c.new.specs, key)
                if limit is None:
                    c.lack("G02", f"max_{name}_utilization")
                if rating is not None and (load > rating or (limit and load > rating * limit)):
                    c.reject("G02", f"{key} 不满足实际负载或降额要求")
    if s.ambient_c is not None:
        c.mark_checked("G02")
        if s.ambient_c > c.gates["G02"]["review_above_temp_c"]:
            c.warn("G02", "高温环境，复核降额曲线")
    if s.pulse_or_sulfur:
        c.warn("G02", "需签核脉冲耐受或抗硫化能力")


def _nominal(c: Check, kind: str):
    s = c.site
    if kind in PASSIVES:
        expected = {"resistor": "Ω", "inductor": "H"}.get(kind, "F")
        if c.new.specs.unit not in (None, expected) or c.original("unit") not in (None, expected):
            c.reject("G03", "标称量纲不匹配")
        old, new = c.pair("G03", "value_base")
        if new is not None:
            if kind != "resistor" and new == 0:
                c.reject("G03", "容值和感值必须为正")
            if s.nominal_range and not s.precision:
                low, high = s.nominal_range
                if not low <= new <= high:
                    c.reject("G03", "标称值超出声明区间")
            elif old is not None and old != new:
                c.reject("G03", f"标称值不同，原件 {old}，候选 {new}")
        relax = s.relax_tolerance if s.relax_tolerance is not None else c.policy["relax_tolerance"]
        if relax and not s.precision:
            c.pair("G03", "tolerance_pct")
        else:
            c.compare("G03", "tolerance_pct", le)
    if kind == "resistor":
        c.compare("G03", "tempco_ppm", le)
    if kind in CAPS:
        old, new = c.pair("G04", "dielectric")
        ranks = {name: rank for rank, group in enumerate(c.gates["G04"]["dielectric_best_first"])
                 for name in group}
        if old and new:
            if old not in ranks or new not in ranks:
                c.lack("G04", "dielectric_rank")
            elif ranks[new] > ranks[old]:
                c.reject("G04", f"介质从 {old} 降为 {new}")
        if c.old and c.old.manufacturer != c.new.manufacturer and s.high_capacitance is not False:
            c.warn("G04", "跨品牌，请核对实际容量和 DC-Bias 曲线")
    c.compare("G04", "temp_min_c", le)
    c.compare("G04", "temp_max_c", ge)
    if s.ambient_c is not None:
        low, high = c.new.specs.temp_min_c, c.new.specs.temp_max_c
        if (low is not None and s.ambient_c < low) or (high is not None and s.ambient_c > high):
            c.reject("G04", "环境温度超出候选温区")


def _dynamic(c: Check, kind: str):
    s = c.site
    if kind == "inductor":
        c.compare("G05", "saturation_current_a", ge)
        c.compare("G05", "dcr_ohm", le)
    if kind in CAPS:
        if s.dcdc_filter or s.high_voltage_or_ripple:
            c.warn("G05", "主滤波或高压高纹波位置需人工签核")
        if s.dcdc_filter and not s.esr_range_ohm:
            c.lack("G05", "esr_range_ohm")
        if s.dcdc_filter or s.esr_range_ohm:
            c.mark_checked("G05")
            esr = c.new.specs.esr_ohm
            if esr is None:
                c.lack("G05", "candidate.esr_ohm")
            elif s.esr_range_ohm and not s.esr_range_ohm[0] <= esr <= s.esr_range_ohm[1]:
                c.reject("G05", "ESR 超出允许区间")
        if s.require_dc_bias or s.dcdc_filter or s.high_capacitance or s.high_voltage_or_ripple:
            c.compare("G05", "dc_bias_retention_pct", ge)
    if kind in DIODES:
        c.compare("G05", "forward_voltage_v", le)
        if s.high_speed:
            c.compare("G05", "junction_capacitance_pf", le)
        c.warn("G05", "复核恢复时间、热特性与钳位曲线")


def _ic(c: Check, kind: str):
    for field, compare in (
        ("supply_min_v", le), ("supply_max_v", ge), ("enable_polarity", eq),
        ("vih_min_v", le), ("vil_max_v", ge), ("voh_min_v", ge),
        ("vol_max_v", le), ("drive_current_a", ge),
    ):
        c.compare("G06", field, compare)
    if kind in {"ldo", "buck"} or c.original("output_voltage_v") is not None:
        c.compare("G06", "output_voltage_v", eq)
    if c.old:
        if c.old.manufacturer != c.new.manufacturer or c.site.firmware_change:
            c.warn("G06", "跨品牌或涉及固件兼容性变更")
        if c.old.mpn != c.new.mpn and c.new.lcsc not in c.site.pin_whitelist:
            c.warn("G06", "不同 MPN 且未列入逐脚兼容白名单")


def _matches_category(declared, actual):
    return (declared == actual or declared == "capacitor" and actual in CAPS
            or declared == "ic" and actual in ICS or declared == "diode" and actual in DIODES)


def electrical(c: Check):
    c.mark_checked("G06")
    declared = normalize_category(c.part.parsed_specs.category)
    kind = normalize_category(c.old.category) if c.old else declared
    candidate = normalize_category(c.new.category)
    if declared == "unknown" or kind not in PASSIVES | ICS | DIODES | set(c.gates["G18"]["protected_categories"]):
        c.lack("G06", "supported_category")
    if not _matches_category(declared, kind):
        c.ambiguous("BOM 与原件快照类别不一致", "category")
    if candidate != kind and (c.old or not _matches_category(kind, candidate)):
        c.reject("G06", f"器件类别不兼容 {kind} → {c.new.category}")
    _ratings(c, kind)
    _nominal(c, kind)
    _dynamic(c, kind)
    if kind in ICS:
        _ic(c, kind)
