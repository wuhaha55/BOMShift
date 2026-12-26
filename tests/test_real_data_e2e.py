"""真实镜像身份与电气属性；测试 CNY 快照及板级条件不代表实时报价或实物认证。"""
import csv
from decimal import Decimal
from io import StringIO
import json

import pytest

from bomshift.gates.context import Check, Constraints, Site
from bomshift.gates.engine import GateEngine
from bomshift.ingest.basic_matcher import DATA
from bomshift.ingest.catalog_importer import parse_catalog
from bomshift.ingest.csv_parser import parse_stream
from bomshift.normalize.categories import normalize_category
from bomshift.pricing.optimizer import optimize
from bomshift.schemas import CatalogSnapshot, Verdict

STAMP = "2026-12-22T10:00:00+08:00"


def imported(*rows):
    stream = StringIO()
    writer = csv.writer(stream)
    writer.writerow(["商品编号", "型号", "制造商", "封装", "分类", "描述", "库存", "库类型",
                     "单价", "来源类型", "手册链接"])
    for code, mpn, brand, package, category, description, stock, tier, price, link in rows:
        writer.writerow([code, mpn, brand, package, category, description, stock, tier,
                         price, "DEMO_SYNTHETIC", link])
    return parse_catalog(stream.getvalue().encode(), captured_at=STAMP)


def real_caps(old, new):
    with (DATA / "basic_ref_parts.csv").open(encoding="utf-8-sig", newline="") as f:
        records = {"C"+r["lcsc"]: r for r in csv.DictReader(f)}
    rows = []
    # CNY 单价只用于驱动真实 TCO 比较，绝不把镜像外币价格当成人民币。
    for code, price in [(old, "0.20"), (new, "0.10")]:
        r = records[code]
        attrs = json.loads(r["attributes"])
        assert r["basic"] == "1" and attrs["Temperature Coefficient"] in {"X5R", "X7R"}
        description = " ".join(attrs[k] for k in ("Capacitance", "Voltage Rating",
                                                  "Tolerance", "Temperature Coefficient"))
        rows.append((code, r["mfr"], r["manufacturer"], r["package"], "多层陶瓷电容",
                     description, r["stock"], "基础库", price, r["datasheet"]))
    catalog = imported(*rows)
    parts = []
    for p in catalog.parts:
        assert p.category == "mlcc_cap" and p.param_confidence.endswith("PENDING_VERIFY")
        assert p.specs.unit == "F" and p.specs.voltage_rating_v and p.specs.tolerance_pct
        # 镜像不提供焊盘、编带、生命周期及温区证据。仅在测试工程内显式补充假设，
        # 不改导入器状态，不跳过门禁，也不在测试中直接指定收益。
        fields = p.model_dump()
        fields.update(moq=1, mpq=1, eol_status="ACTIVE", tape_length_mm=200, tape_rotation_deg=0,
                      pin_count=2, pin_map={"1": "PASSIVE", "2": "PASSIVE"}, pin1_mark="NONPOLAR",
                      exposed_pad="NONE", internal_shorts=[],
                      pads=dict(length_mm="0.9", width_mm="1", pitch_mm="1.6"))
        fields["specs"].update(temp_min_c=-55, temp_max_c=85)
        parts.append(fields)
    return CatalogSnapshot.model_validate({**catalog.model_dump(), "parts": parts})


@pytest.mark.parametrize("old,new,pkg,value,relax", [
    ("C19702", "C96446", "0603", "10uF", True),
    ("C49678", "C28233", "0805", "100nF", False),
])
def test_real_cap_gate_path(old, new, pkg, value, relax):
    catalog = real_caps(old, new)
    assert all(p.footprint == pkg for p in catalog.parts)
    engine = GateEngine(catalog)
    bom = parse_stream(StringIO(f"Designator,Value,Package,LCSC,DNP\nC1,{value},{pkg},{old},0\n"))
    site = Site(orientation_verified=True, bottom_copper_verified=True, high_capacitance=False,
                relax_tolerance=relax)
    cfg = Constraints(boards=100, eval_clock=STAMP, sites={"C1": site})
    if relax:
        # 0603 唯一同容值对为 10V ±10% → 25V ±20%，仅适合明确允许放宽的位号。
        strict = Constraints(boards=100, eval_clock=STAMP, sites={"C1": Site(relax_tolerance=False)})
        assert "G03" in engine.evaluate(bom, {"C1": new}, strict)[0].rejected_gates
    result = optimize(engine, bom, {"C1": (new,)}, cfg)
    assert result.replacements == {"C1": new}
    decision, = result.decisions
    assert decision.verdict == Verdict.APPROVED_CANDIDATE and decision.group_savings_cny > 0
    assert set(decision.checked_gates) == set(engine.policy["gates"]) - {"G02", "G05", "G10"}
    print(old, "→", new, decision.verdict.value, "checked_gates", decision.checked_gates)


def test_category_and_original_reads():
    for raw, category, ref in [("贴片电阻", "resistor", "R1"), ("线性稳压器(LDO)", "ldo", "U1"),
                               ("神秘定制件", "unknown", "U1")]:
        assert normalize_category(raw) == category
        engine = GateEngine(imported(*[(code, code, "测试", "0603", raw,
                                      "10kΩ ±1% 1/10W ±100ppm/℃", 100, "基础库", "1", "")
                                      for code in ("C1", "C2")]))
        cfg = Constraints(boards=1, eval_clock=STAMP)
        bom = parse_stream(StringIO(f"Designator,Value,Package,LCSC,DNP\n{ref},1K,0603,C1,0\n"))
        decision, = engine.evaluate(bom, {ref: "C2"}, cfg)
        assert ("supported_category" in decision.missing_fields) == (category == "unknown")
        if category == "unknown":
            assert "G06" in decision.insufficient_gates and not decision.all_gates_passed
        if category == "resistor":
            c = Check(bom.parts[0], *engine.catalog.parts, engine.rules, engine.policy, cfg)
            assert "value_base" in c.missing and c.origins["power_rating_w"] == "SNAPSHOT"
            before = (dict(c.origins), set(c.missing), dict(c.messages), set(c.executed_gates))
            assert c.original("power_rating_w") == Decimal("0.1")
            assert c.original("tempco_ppm") == 100 and c.original("value_base") == 1000
            assert before == (c.origins, c.missing, dict(c.messages), c.executed_gates)


def test_explicit_columns_and_ambiguity():
    text = ("LCSC,MPN,Brand,分类,价格,规格,参数,额定电压\n"
            "C1,A,B,贴片电容,1,0.1uF X7R,±10% 16V,50V\n"
            "C2,A,B,厚膜电阻,1,10kΩ ±1%,100mW ±100ppm/℃,\n"
            "C3,A,B,电容,1,104 0603,16V 50V,\n")
    a, b, c = parse_catalog(text.encode(), captured_at=STAMP).parts
    assert a.specs.voltage_rating_v == 50 and a.specs.value_base == Decimal("1e-7")
    assert a.specs.dielectric == "X7R" and a.specs.tolerance_pct == 10
    assert b.specs.value_base == 10000 and b.specs.power_rating_w == Decimal("0.1")
    assert b.specs.tempco_ppm == 100 and b.specs.tolerance_pct == 1
    assert c.specs.value_base is c.specs.voltage_rating_v is None
