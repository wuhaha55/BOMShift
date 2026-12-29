"""Reference-only price probes from other public sources.

These helpers never produce the CNY quote CSV that BOMShift's TCO consumes:
they return labelled reference data (source, currency, tiers, fetched_at) for
"no price" hints. LCSC global (USD) and the EasyEDA search API (USD ladder)
are the two low-cost, same-family sources; no login or captcha is involved.
"""
import json
import time
import urllib.request

from bomshift.ingest.net import (Pace, block_reason, check_response, page_data, product_list, quote_request, search_url)
from bomshift.ingest.quote_util import USD_REFERENCE, display_price, now_cn

GLOBAL = "https://www.lcsc.com/product-detail/{code}.html"
SOURCES = ("LCSC_GLOBAL_USD", "EASYEDA_SEARCH_USD")


def _getter(url):
    request = quote_request(url, reference=True)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def _walk(obj):
    """Depth-first search for the product record holding productPriceList."""
    if isinstance(obj, dict):
        if isinstance(obj.get("productPriceList"), list):
            return obj
        for value in obj.values():
            found = _walk(value)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = _walk(value)
            if found is not None:
                return found
    return None


def lcsc_global(code, getter=None):
    """Parse the USD ladder from the public LCSC global product page."""
    raw = (getter or _getter)(GLOBAL.format(code=code))
    html = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    record = _walk(page_data(html, "LCSC_GLOBAL_NO_NEXT_DATA"))
    if record is None or record.get("productCode", code) != code:
        raise ValueError("LCSC_GLOBAL_PRODUCT_MISSING")
    tiers = []
    for item in record.get("productPriceList") or []:
        ladder, price = item.get("ladder"), display_price(item.get("productPrice") or item.get("usdPrice"), "$")
        if isinstance(ladder, int) and ladder > 0 and price is not None:
            tiers.append([ladder, price])
    if not tiers:
        raise ValueError("LCSC_GLOBAL_PRICE_MISSING")
    stock = record.get("stockSz") if record.get("stockSz") is not None else record.get("stockNumber")
    return {
        "source": "LCSC_GLOBAL_USD", "currency": "USD", "tiers": sorted(tiers), "stock": stock,
        "moq": record.get("minBuyNumber"), "mpn": record.get("productModel") or "",
        "brand": record.get("brandNameEn") or record.get("brandName") or "",
        "package": record.get("encapStandard") or "", "url": GLOBAL.format(code=code),
        "fetched_at": now_cn(), "price_basis": USD_REFERENCE,
    }


def easyeda_search(code, getter=None):
    """Parse the price array of the matching product from the EasyEDA search API."""
    url = search_url(code, 5)
    items = product_list((getter or _getter)(url))
    item = next((x for x in items if isinstance(x, dict) and x.get("number") == code), None)
    if item is None:
        raise ValueError("EASYEDA_SEARCH_PRODUCT_MISSING")
    tiers = []
    for row in item.get("price") or []:
        if isinstance(row, (list, tuple)) and len(row) >= 2 and isinstance(row[0], int) and row[0] > 0:
            price = display_price(row[1], "$")
            if price is not None:
                tiers.append([row[0], price])
    if not tiers:
        raise ValueError("EASYEDA_SEARCH_PRICE_MISSING")
    return {
        "source": "EASYEDA_SEARCH_USD", "currency": "USD", "tiers": sorted(tiers),
        "stock": item.get("stock"), "moq": tiers[0][0], "mpn": item.get("mpn") or "",
        "brand": item.get("manufacturer") or "", "package": item.get("package") or "",
        "url": url, "fetched_at": now_cn(), "price_basis": USD_REFERENCE,
    }


def reference_quotes(codes, getter=None, sleep=None, delay=1.5, *, pace=None):
    """Return reference ladders for codes; never raises for a single missing part."""
    sleep = sleep or time.sleep
    pace = pace or Pace(max(1.5, delay) if getter is None else delay)
    out, blocked = {}, {}

    def request(url):
        pace.wait(sleep)
        raw = (getter or _getter)(url)
        check_response(raw.decode("utf8", "replace") if isinstance(raw, bytes) else raw)
        return raw

    for code in codes:
        code = str(code).strip().upper()
        if not code:
            continue
        sources, errors = [], []
        for name, probe in (("LCSC_GLOBAL_USD", lcsc_global), ("EASYEDA_SEARCH_USD", easyeda_search)):
            if name in blocked:
                errors.append(f"{name}:{blocked[name]}")
                continue
            try:
                sources.append(probe(code, request))
            except Exception as exc:  # each source is best-effort reference data
                reason = block_reason(exc)
                if reason:
                    # A fetch batch shares its stop policy across reference providers.
                    if pace.stop_on_429:
                        blocked.update(dict.fromkeys(SOURCES, reason))
                    else:
                        blocked[name] = reason
                errors.append(f"{name}:{reason or exc}")
        out[code] = {"code": code, "sources": sources, "errors": errors}
    return out


def _main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="其他平台参考价（只读、非报价）：LCSC 国际 USD / EasyEDA 搜索 USD")
    parser.add_argument("codes", nargs="+")
    parser.add_argument("--delay", type=float, default=1.5)
    args = parser.parse_args(argv)
    print(json.dumps(reference_quotes(args.codes, delay=args.delay), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _main()
