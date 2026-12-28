"""Reference-only price probes from other public sources.

These helpers never produce the CNY quote CSV that BOMShift's TCO consumes:
they return labelled reference data (source, currency, tiers, fetched_at) for
"no price" hints. LCSC global (USD) and the EasyEDA search API (USD ladder)
are the two low-cost, same-family sources; no login or captcha is involved.
"""
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

CN = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
GLOBAL = "https://www.lcsc.com/product-detail/{code}.html"
SEARCH = "https://easyeda.com/api/eda/product/search?keyword={keyword}&page=1&pageSize=5"
SOURCES = ("LCSC_GLOBAL_USD", "EASYEDA_SEARCH_USD")


def _now():
    return datetime.now(CN).replace(microsecond=0).isoformat()


def _getter(url):
    headers = {"User-Agent": UA, "Accept": "application/json,text/html,*/*",
               "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if "easyeda.com" in url:
        headers.update({"Origin": "https://easyeda.com", "Referer": "https://easyeda.com/"})
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def _money(value):
    text = str(value).replace("$", "").replace(",", "").strip()
    return text if re.fullmatch(r"\d+(?:\.\d+)?", text) else None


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
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)</script>', html)
    if not match:
        raise ValueError("LCSC_GLOBAL_NO_NEXT_DATA")
    record = _walk(json.loads(match.group(1)))
    if record is None or record.get("productCode", code) != code:
        raise ValueError("LCSC_GLOBAL_PRODUCT_MISSING")
    tiers = []
    for item in record.get("productPriceList") or []:
        ladder, price = item.get("ladder"), _money(item.get("productPrice") or item.get("usdPrice"))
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
        "fetched_at": _now(), "price_basis": "USD_LADDER_REFERENCE",
    }


def easyeda_search(code, getter=None):
    """Parse the price array of the matching product from the EasyEDA search API."""
    url = SEARCH.format(keyword=urllib.parse.quote(code))
    raw = (getter or _getter)(url)
    data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    items = ((data.get("result") or {}).get("productList")) or []
    item = next((x for x in items if isinstance(x, dict) and x.get("number") == code), None)
    if item is None:
        raise ValueError("EASYEDA_SEARCH_PRODUCT_MISSING")
    tiers = []
    for row in item.get("price") or []:
        if isinstance(row, (list, tuple)) and len(row) >= 2 and isinstance(row[0], int) and row[0] > 0:
            price = _money(row[1])
            if price is not None:
                tiers.append([row[0], price])
    if not tiers:
        raise ValueError("EASYEDA_SEARCH_PRICE_MISSING")
    return {
        "source": "EASYEDA_SEARCH_USD", "currency": "USD", "tiers": sorted(tiers),
        "stock": item.get("stock"), "moq": tiers[0][0], "mpn": item.get("mpn") or "",
        "brand": item.get("manufacturer") or "", "package": item.get("package") or "",
        "url": url, "fetched_at": _now(), "price_basis": "USD_LADDER_REFERENCE",
    }


def reference_quotes(codes, getter=None, sleep=None, delay=1.5, *, pace=None):
    """Return reference ladders for codes; never raises for a single missing part."""
    from bomshift.ingest.quote_fetch import Pace, _block_reason, _check_access

    sleep = sleep or time.sleep
    pace = pace or Pace(max(1.5, delay) if getter is None else delay)
    out, blocked = {}, {}

    def request(url):
        if wait := pace.remaining():
            sleep(wait)
        pace.started()
        raw = (getter or _getter)(url)
        text = raw.decode("utf8", "replace") if isinstance(raw, bytes) else raw
        if "__NEXT_DATA__" in text:
            text = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.S | re.I)
        _check_access(text)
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
                reason = _block_reason(exc)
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
