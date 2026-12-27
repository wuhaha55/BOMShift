"""Offline tests for the reference-only alternative price sources (no network)."""
import json

import pytest

from bomshift.ingest import alt_quotes as alt


def lcsc_html(code="C25804", tiers=((100, "0.0014"), (1000, "0.0011"))):
    record = {"productCode": code, "productModel": "0603WAF1002T5E", "brandNameEn": "UNI-ROYAL",
              "encapStandard": "0603", "stockSz": 12655100, "minBuyNumber": 100,
              "productPriceList": [{"ladder": q, "productPrice": p} for q, p in tiers]}
    data = {"props": {"pageProps": {"webData": record}}}
    return ('<html><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps(data) + "</script></html>")


def search_json(code="C25804", prices=None):
    prices = prices if prices is not None else [[100, "0.0014"], [1000, "0.0011"]]
    return json.dumps({"result": {"productList": [
        {"number": code, "mpn": "0603WAF1002T5E", "manufacturer": "UNI-ROYAL", "package": "0603",
         "stock": 5, "price": [[q, p, p] for q, p in prices]},
        {"number": "C999", "mpn": "other", "price": [[1, "9.9"]]}]}}).encode()


def test_lcsc_global_parses_usd_ladder():
    result = alt.lcsc_global("C25804", getter=lambda url: lcsc_html().encode())
    assert result["source"] == "LCSC_GLOBAL_USD" and result["currency"] == "USD"
    assert result["tiers"] == [[100, "0.0014"], [1000, "0.0011"]]
    assert result["stock"] == 12655100 and result["moq"] == 100
    assert result["mpn"] == "0603WAF1002T5E" and result["brand"] == "UNI-ROYAL"
    assert result["price_basis"] == "USD_LADDER_REFERENCE" and result["url"].endswith("C25804.html")


def test_lcsc_global_marks_missing():
    with pytest.raises(ValueError, match="LCSC_GLOBAL_PRODUCT_MISSING"):
        alt.lcsc_global("C1", getter=lambda url: lcsc_html(code="C2").encode())
    with pytest.raises(ValueError, match="LCSC_GLOBAL_PRICE_MISSING"):
        alt.lcsc_global("C25804", getter=lambda url: lcsc_html(tiers=()).encode())


def test_easyeda_search_picks_matching_code():
    result = alt.easyeda_search("C25804", getter=lambda url: search_json())
    assert result["source"] == "EASYEDA_SEARCH_USD" and result["currency"] == "USD"
    assert result["tiers"] == [[100, "0.0014"], [1000, "0.0011"]]
    assert result["brand"] == "UNI-ROYAL" and result["package"] == "0603"


def test_reference_quotes_degrades_per_source():
    calls = []

    def getter(url):
        calls.append(url)
        if "lcsc.com" in url:
            raise OSError("403")
        return search_json()
    result = alt.reference_quotes(["C25804"], getter=getter, delay=0)
    item = result["C25804"]
    assert [s["source"] for s in item["sources"]] == ["EASYEDA_SEARCH_USD"]
    assert item["errors"][0].startswith("LCSC_GLOBAL_USD")


def test_reference_quotes_empty_code():
    assert alt.reference_quotes(["", "  "], getter=lambda url: b"", delay=0) == {}
