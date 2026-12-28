"""G07–G13。封装名称仅用于初筛，几何、逐脚功能与特殊焊盘独立判定。"""

from bomshift.gates.context import Check
from bomshift.normalize.categories import CAPS, DIODES, ICS, normalize_category
from bomshift.normalize.units import UnitParseError, normalize_footprint


def _package(c, raw, field):
    if not raw:
        c.lack("G07", field)
        return None
    try:
        return normalize_footprint(raw)
    except UnitParseError:
        c.ambiguous(f"封装名不明确 {raw!r}", field)
        return None


def _geometry(c: Check):
    c.mark_checked("G07")
    old = _package(c, c.part.source_footprint, "source_footprint")
    new = _package(c, c.new.footprint, "candidate.footprint")
    if c.old and c.old.footprint:
        saved = _package(c, c.old.footprint, "snapshot.footprint")
        if old and saved and old != saved:
            c.ambiguous("原件快照与 BOM 封装不符", "source_footprint")
    changed = bool(old and new and old != new)
    if changed:
        c.note("G07", f"封装从 {old} 变为 {new}")
    if not c.new.pads or (not c.first_assign and (not c.old or not c.old.pads)):
        c.warn("G07", "缺焊盘几何数据，仅能核对名称，需核实数据手册")
    elif not c.first_assign:
        tolerance = c.site.pad_tolerance_mm
        if tolerance is None:
            tolerance = c.gates["G07"]["pad_tolerance_mm"]
        for key in ("length_mm", "width_mm", "pitch_mm"):
            delta = abs(getattr(c.old.pads, key) - getattr(c.new.pads, key))
            if delta and tolerance is None:
                c.warn("G07", f"{key} 变化，缺少允许公差")
            elif tolerance is not None and delta > tolerance:
                changed = True
                c.note("G07", f"{key} 差值 {delta} mm 超限")
    if changed:
        allowed = c.cfg.allow_pkg_change
        if allowed is None:
            allowed = c.policy["allow_pkg_change"]
        c.eco_only = True
        if allowed:
            c.warn("G10", "仅允许 L3 ECO，必须确认全部改版费用，禁止 L2 写回")
        else:
            c.reject("G10", "跨封装改版未开启")
    return old, new


def _pins(c: Check):
    c.mark_checked("G08")
    for prefix, part in (("source", c.old), ("candidate", c.new)):
        if c.first_assign and prefix == "source":
            continue
        if not part or not part.pin_count:
            c.lack("G08", prefix + ".pin_count")
        if not part or not part.pin_map or len(part.pin_map) != part.pin_count:
            c.lack("G08", prefix + ".pin_map")
        elif any(fn.upper() in {"?", "UNKNOWN", "TBD"} for fn in part.pin_map.values()):
            c.lack("G08", prefix + ".pin_map")
        if part and part.pin_map:
            for pin, fn in part.pin_map.items():
                if "/" in fn and (not part.default_mux or pin not in part.default_mux):
                    c.lack("G08", prefix + ".default_mux")
    if not c.old:
        return
    a, b = c.old, c.new
    if a.pin_count and b.pin_count and a.pin_count != b.pin_count:
        c.reject("G08", "引脚数不同")
    if a.pin_map and b.pin_map:
        if len(a.pin_map) == a.pin_count and len(b.pin_map) == b.pin_count and a.pin_map.keys() != b.pin_map.keys():
            c.reject("G08", "引脚编号集合不一致")
        for pin in sorted(a.pin_map.keys() & b.pin_map.keys()):
            first, second = a.pin_map[pin], b.pin_map[pin]
            if first != second and not {first.upper(), second.upper()} & {"?", "UNKNOWN", "TBD"}:
                c.reject("G08", f"{pin} 脚功能不符 {first} → {second}")
                if "NC" in (first, second):
                    c.reject("G09", "NC 脚定义变化")
    if a.default_mux is not None and b.default_mux is not None:
        if a.default_mux != b.default_mux:
            c.reject("G08", "默认复用模式不同")
    elif a.default_mux or b.default_mux:
        c.lack("G08", "default_mux")
    c.mark_checked("G09")
    for field in ("exposed_pad", "internal_shorts"):
        x, y = getattr(a, field), getattr(b, field)
        if x is None or y is None:
            c.lack("G09", field)
        elif x != y:
            c.reject("G09", f"{field} 不一致")
    if c.site.bottom_copper_verified is not True:
        c.warn("G09", "需复核底层铜与散热焊盘")


def physical(c: Check):
    old, new = _geometry(c)
    _pins(c)
    c.mark_checked("G11")
    height = c.new.specs.height_mm
    if c.site.max_height_mm is not None:
        if height is None:
            c.lack("G11", "candidate.height_mm")
        elif height > c.site.max_height_mm:
            c.reject("G11", f"高度 {height} mm 超出净空")
    else:
        base = c.original("height_mm")
        if base is not None and height is not None:
            c.note("G11", f"未声明净空，候选高度变化 {height - base} mm")
        else:
            c.note("G11", "未声明净空，高度增量未知")
    category = normalize_category(c.new.category)
    oriented = category in CAPS | DIODES | ICS
    if oriented or c.old or c.first_assign:
        c.mark_checked("G12")
    nonpolar_mlcc = (category == "mlcc_cap" and c.new.pin1_mark == "NONPOLAR"
                     and (c.old is None or c.old.pin1_mark in (None, "NONPOLAR")))
    if oriented and not nonpolar_mlcc:
        mark_ok = bool(c.new.pin1_mark) and (c.first_assign or (c.old and c.old.pin1_mark == c.new.pin1_mark))
        if not c.site.orientation_verified or not mark_ok:
            c.warn("G12", "需在下单预览核对极性、Pin1 与丝印")
    if c.first_assign and c.new.tape_rotation_deg is None:
        c.warn("G12", "候选卷带角度未知，核对 CPL 旋转角")
    if c.old and (c.old.tape_rotation_deg is None or c.new.tape_rotation_deg is None
                  or c.old.tape_rotation_deg != c.new.tape_rotation_deg):
        c.warn("G12", "卷带角度有差异或未知，核对 CPL 旋转角")
    c.mark_checked("G13")
    dense = new and new.startswith(("QFN-", "BGA-")) and c.site.fine_pitch is not False
    if (new == "0201" and old != new) or dense or c.site.fine_pitch or c.site.double_sided_limit:
        c.warn("G13", "复核细间距、钢网与双面限制，确认附加工艺费用")
