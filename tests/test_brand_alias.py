"""品牌别名比较：容忍同一厂商的不同写法，同时保留不同厂商的冲突拦截。"""
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from bomshift.ingest.price_provider import brands_match, overlay_prices
from bomshift.schemas import CatalogPart, CatalogSnapshot, PriceTier, SourceType, Specs


ALIAS_PAIRS = [
    ("UNI-ROYAL(厚声)", "UNI ROYAL Uniroyal Elec"),
    ("SAMSUNG(三星)", "Samsung Electro Mechanics"),
    ("YAGEO(国巨)", "YAGEO"),
]

DIFFERENT_PAIRS = [
    ("YAGEO", "UNI ROYAL"),
    ("TI", "ON Semi"),
    ("YAGEO(国巨)", "UNI-ROYAL(厚声)"),
]


@pytest.mark.parametrize("left,right", ALIAS_PAIRS)
def test_brand_aliases_match(left, right):
    assert brands_match(left, right)
    assert brands_match(right, left)


@pytest.mark.parametrize("left,right", DIFFERENT_PAIRS)
def test_different_brands_do_not_match(left, right):
    assert not brands_match(left, right)
    assert not brands_match(right, left)


def _tiers():
    return (
        PriceTier(min_qty=1, unit_price=Decimal("0.012")),
        PriceTier(min_qty=100, unit_price=Decimal("0.008")),
    )


def _snapshot(snapshot_id, manufacturer, *, captured_at, price_tiers=None, specs=None):
    part = CatalogPart(
        lcsc="C25804",
        mpn="RC0603FR-0710KL",
        manufacturer=manufacturer,
        category="resistor",
        specs=specs or Specs(value_base="10", unit="Ω"),
        price_tiers=price_tiers,
    )
    return CatalogSnapshot(
        snapshot_id=snapshot_id,
        captured_at=captured_at,
        source_type=SourceType.USER_EXPORT_CSV,
        currency="CNY",
        parts=(part,),
    )


@pytest.mark.parametrize("base_brand,quote_brand", ALIAS_PAIRS)
def test_overlay_accepts_brand_aliases_and_applies_prices(base_brand, quote_brand):
    base = _snapshot("base", base_brand, captured_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    quote = _snapshot("quote", quote_brand, captured_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
                      price_tiers=_tiers())
    merged = overlay_prices(base, quote)
    part, = merged.parts
    assert part.mpn == "RC0603FR-0710KL"
    assert part.manufacturer == base_brand
    assert part.price_tiers == _tiers()
    assert merged.snapshot_id == "base+quote"
    assert merged.captured_at == base.captured_at


@pytest.mark.parametrize("base_brand,quote_brand", DIFFERENT_PAIRS)
def test_overlay_rejects_different_manufacturers(base_brand, quote_brand):
    base = _snapshot("base", base_brand, captured_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    quote = _snapshot("quote", quote_brand, captured_at=datetime(2026, 1, 2, tzinfo=timezone.utc),
                      price_tiers=_tiers())
    with pytest.raises(ValueError, match="型号、品牌或类别"):
        overlay_prices(base, quote)


def test_overlay_keeps_mpn_and_specs_strict_with_brand_alias():
    base = _snapshot("base", "YAGEO(国巨)", captured_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    quote_part = base.parts[0].model_copy(update={"manufacturer": "YAGEO", "price_tiers": _tiers()})
    quote = base.model_copy(update={
        "snapshot_id": "quote",
        "captured_at": datetime(2026, 1, 2, tzinfo=timezone.utc),
        "parts": (quote_part,),
    })
    wrong_mpn = quote.model_copy(update={"parts": (quote_part.model_copy(update={"mpn": "OTHER-MPN"}),)})
    with pytest.raises(ValueError, match="型号、品牌或类别"):
        overlay_prices(base, wrong_mpn)
    wrong_specs = quote.model_copy(update={
        "parts": (quote_part.model_copy(update={"specs": Specs(value_base="100", unit="Ω")}),),
    })
    with pytest.raises(ValueError, match="value_base"):
        overlay_prices(base, wrong_specs)
