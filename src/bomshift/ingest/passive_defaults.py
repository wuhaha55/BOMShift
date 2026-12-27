"""两脚片式无源件的同封装估算，不代表原厂封装图或供料方向。"""
from bomshift.normalize.units import passive_package
from bomshift.schemas import CatalogPart, PadGeometry

# 参照 IPC-7351 片式端头焊盘的几何定义，采用项目参考尺寸，非标准原文或厂商实测。
# 英制封装 -> 单焊盘长、宽、两焊盘中心距（mm）。
_PADS = {
    "0402": ("0.60", "0.60", "1.00"),
    "0603": ("0.90", "0.95", "1.60"),
    "0805": ("1.00", "1.40", "2.00"),
    "1206": ("1.20", "1.80", "3.20"),
}
_MARK = "|STD_DEFAULT:"


def default_fields(part):
    marked = (part.param_confidence or "").partition(_MARK)[2].split(",")
    return set(marked) & {"pads", "tape_length_mm", "tape_rotation_deg", "pin_map",
                          "pin1_mark", "exposed_pad", "internal_shorts"}


def confidence(part, fields):
    base = (part.param_confidence or "").partition(_MARK)[0]
    return base + _MARK + ",".join(sorted(fields)) if fields else base or None


def apply_defaults(part: CatalogPart) -> CatalogPart:
    pkg = passive_package(part.footprint or "")
    if (pkg not in _PADS or part.category not in {"resistor", "mlcc_cap", "inductor"}
            or part.pin_count != 2 or part.specs.value_base is None):
        return part
    length, width, pitch = _PADS[pkg]
    values = dict(pads=PadGeometry(length_mm=length, width_mm=width, pitch_mm=pitch),
                  tape_length_mm=200, tape_rotation_deg=0,
                  pin_map={"1": "PASSIVE", "2": "PASSIVE"}, pin1_mark="NONPOLAR",
                  exposed_pad="NONE", internal_shorts=())
    added = {key: value for key, value in values.items() if getattr(part, key) is None}
    if not added:
        return part
    added["param_confidence"] = confidence(part, default_fields(part) | added.keys())
    return CatalogPart.model_validate(part.model_dump() | added)
