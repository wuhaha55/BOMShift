"""Optional quote fetcher for public LCSC (szlcsc.com) product pages.

No login, no captcha bypass, no browser automation by default. The product page
is server-rendered with a ``__NEXT_DATA__`` payload (static display price,
stock, tier, parameters); ``--ladder`` may additionally render the page in
headless Edge/Chromium to read the full CNY price ladder (起订量+ / ￥单价) that
is fetched client-side. Values are page display values at capture time, not
order settlement prices.
"""
import csv
import http.cookiejar
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from bomshift.ingest.csv_parser import parse_csv
from bomshift.normalize.categories import normalize_category

CN = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
EASYEDA = "https://easyeda.com/api/products/{code}/components?version=6.4.19.5"
SEARCH = "https://easyeda.com/api/eda/product/search?keyword={keyword}&page=1&pageSize={limit}"
ITEM = "https://item.szlcsc.com/{pid}.html"
HOME = "https://www.szlcsc.com/"
COLUMNS = ["商品编号", "型号", "品牌", "封装", "分类", "单价(元)", "阶梯价", "币种", "库存", "最小起订量",
           "最小包装量", "整盘", "库类型", "采集时间", "描述", "规格参数", "数据手册"]
SOURCES = ["lcsc", "product_id", "url", "price", "tiers", "stock", "smt_label", "name", "fetched_at", "error"]
_CACHE = ".bomshift/quotes_cache.json"
LADDER_JS = r"""() => {
  const sec = document.querySelector('[data-anchor-id="gm"]');
  const rows = [];
  if (sec) for (const sp of sec.querySelectorAll('span')) {
    const t = sp.textContent.trim();
    if (/^\d+\+$/.test(t)) rows.push([parseInt(t), (sp.nextElementSibling?.textContent || '').trim()]);
  }
  const body = document.body.innerText;
  const moq = (body.match(/最小起订量\s*([\d,]+)\s*个/) || [])[1] || (body.match(/起订量：\s*([\d,]+)\s*个/) || [])[1] || null;
  const stock = (body.match(/现货：\s*([\d,]+)/) || [])[1] || null;
  return {rows, moq, stock};
}"""


def now_cn():
    return datetime.now(CN).replace(microsecond=0).isoformat()


class HttpGetter:
    """Cookie-holding GET client; one home visit gives the item pages a session."""

    def __init__(self, timeout=30.0):
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.warmed = False

    def __call__(self, url, referer=None):
        if not self.warmed:
            self.warmed = True
            try:
                self._get(HOME, None)
            except (OSError, urllib.error.HTTPError):
                pass
        return self._get(url, referer)

    def _get(self, url, referer):
        headers = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9",
                   "Accept": "application/json,text/plain,*/*"}
        if "easyeda.com" in url:
            headers["Origin"] = "https://easyeda.com"
            headers["Referer"] = "https://easyeda.com/"
        elif referer:
            headers["Referer"] = referer
        request = urllib.request.Request(url, headers=headers)
        with self.opener.open(request, timeout=self.timeout) as response:
            return response.read()


def product_id(code, getter):
    raw = getter(EASYEDA.format(code=code), None)
    data = json.loads(raw.decode("utf-8"))
    result = data.get("result") or {}
    pid = (result.get("lcsc") or {}).get("id")
    if not isinstance(pid, int) or pid <= 0:
        raise ValueError(f"{code} 商品页 ID 未找到")
    return pid


def search_codes(keyword, limit, getter):
    """Resolve a keyword/MPN to LCSC codes via the public easyeda search API."""
    if not 1 <= limit <= 50:
        raise ValueError("--limit 须为 1..50")
    url = SEARCH.format(keyword=urllib.parse.quote(keyword), limit=limit)
    data = json.loads(getter(url, None).decode("utf-8"))
    items = ((data.get("result") or {}).get("productList")) or []
    return [item["number"] for item in items if isinstance(item, dict) and item.get("number")]


def parse_item(html):
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)</script>', html)
    if not match:
        raise ValueError("商品页缺少 __NEXT_DATA__")
    pp = (json.loads(match.group(1)).get("props") or {}).get("pageProps") or {}
    web = pp.get("webData") or {}
    rec = web.get("productRecord") or {}
    params = []
    for item in web.get("paramList") or []:
        name, value = item.get("parameterName"), item.get("parameterDetailValue")
        if name and value is not None:
            params.append(f"{name}={value}")
    pdfs = [detail.get("fileUrl") for group in (rec.get("fileTypeVOList") or [])
            if group.get("fileType") == "pdf_property" for detail in (group.get("detailVOList") or [])]
    pdf = (rec.get("pdfFileDetailVO") or {}).get("fileUrl") or (pdfs[0] if pdfs else "") or ""
    pdf = "https://atta.szlcsc.com" + pdf if pdf.startswith("/") else pdf
    label = str(rec.get("smtLabel") or "")
    tier = "基础库" if "基础" in label else "扩展库" if "扩展" in label else ""
    return {
        "mpn": rec.get("productModel") or "", "brand": (web.get("brandVO") or {}).get("brandName") or "",
        "package": rec.get("encapsulationModel") or "", "catalog": (web.get("currentCatalog") or {}).get("catalogName") or "",
        "stock": rec.get("stockNumber"), "moq": rec.get("minBuyNumber"),
        "mpq": rec.get("productMinEncapsulationNumber"), "reel": rec.get("productMinEncapsulationNumber"),
        "smt_label": label, "tier": tier, "price": pp.get("price"), "name": rec.get("productName") or "",
        "params": "; ".join(params), "datasheet": pdf,
    }


def parse_ladder(raw):
    """Normalise the DOM ladder result: rows [qty, "￥0.0083"] -> [[qty, "0.0083"], ...]."""
    tiers = []
    for qty, price in raw.get("rows") or []:
        text = str(price).replace("￥", "").replace("¥", "").replace(",", "").strip()
        if isinstance(qty, int) and qty > 0 and re.fullmatch(r"\d+(?:\.\d+)?", text):
            tiers.append([qty, text])
    def number(name):
        text = str(raw.get(name) or "").replace(",", "").strip()
        return int(text) if text.isdigit() else None
    return {"tiers": tiers, "moq": number("moq"), "stock": number("stock")}


def browser_ladders(codes, ids, *, timeout=45):
    """Render each product page once in headless Edge/Chromium and read the CNY ladder."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ValueError("--ladder 需要 playwright 与本机 Edge（pip install playwright）") from exc
    result = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(user_agent=UA)
        try:
            for code in codes:
                pid = ids.get(code)
                if not pid:
                    continue
                try:
                    page.goto(ITEM.format(pid=pid), wait_until="domcontentloaded", timeout=timeout * 1000)
                    page.wait_for_selector('[data-anchor-id="gm"]', timeout=20000)
                    page.wait_for_timeout(3500)
                    result[code] = parse_ladder(page.evaluate(LADDER_JS))
                except Exception:
                    continue
        finally:
            browser.close()
    return result


def _load_cache(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _fresh(entry, hours, now):
    if not hours or hours <= 0:
        return False
    try:
        stamp = datetime.fromisoformat(entry["fetched_at"])
    except (KeyError, TypeError, ValueError):
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=CN)
    return now - stamp <= timedelta(hours=hours)


def _retry(call, attempts=4, sleep=None, waits=(6, 12, 20)):
    sleep = sleep or time.sleep
    for index in range(attempts):
        try:
            return call()
        except Exception:
            if index == attempts - 1:
                raise
            sleep(waits[min(index, len(waits) - 1)] + random.uniform(0, 2))


def _category(part_category, item):
    value = normalize_category(part_category or "")
    return value if value != "unknown" else normalize_category(item.get("catalog") or "")


def fetch_quotes(bom=None, *, out, include_candidates=False, codes=None, search=None, limit=10, boards=5,
                 cache_hours=24.0, refresh=False, delay=2.0, timeout=30.0, ladder=False, sources=None,
                 getter=None, sleep=None, now=None, cache_path=None, ladder_getter=None):
    """Fetch public product-page quotes for BOM codes, explicit codes and/or a keyword search.

    With ``ladder=True`` the rendered CNY tier ladder is read as well; the
    output then puts tiers in ``阶梯价`` and leaves ``单价(元)`` empty (BOMShift
    accepts only one price basis per file). Returns a summary with
    requested/ok/failed/cached lists and one shared capture timestamp.
    """
    if boards <= 0:
        raise ValueError("--boards 须为正整数")
    if delay < 0:
        raise ValueError("--delay 不得小于 0")
    sleep = sleep or time.sleep
    getter = getter or HttpGetter(timeout)
    now = now or datetime.now(CN).replace(microsecond=0)
    wanted = {}
    if bom:
        bom = Path(bom)
        parsed = parse_csv(bom)
        for part in parsed.parts:
            if part.dnp or not part.source_lcsc:
                continue
            wanted.setdefault(part.source_lcsc.upper(), normalize_category(part.parsed_specs.category))
        if include_candidates:
            from bomshift.ingest.basic_matcher import scan_basic
            result = scan_basic(bom.read_bytes(), xlsx=bom.suffix.lower() == ".xlsx", boards=boards)
            for row in result["rows"]:
                code = (row.get("suggested_lcsc") or "").upper()
                if code:
                    wanted.setdefault(code, normalize_category(row.get("category") or ""))
    for code in codes or ():
        code = str(code).strip().upper()
        if code:
            wanted.setdefault(code, "unknown")
    if search:
        for code in search_codes(search, limit, getter):
            wanted.setdefault(code, "unknown")
    if not wanted:
        raise ValueError("没有可抓取的 LCSC 料号（给 --bom / --codes / --search 之一）")
    out = Path(out)
    if bom and out.exists() and out.resolve() == Path(bom).resolve():
        raise ValueError("--out 不能与 BOM 相同")
    cache_file = Path(cache_path) if cache_path else Path.home() / _CACHE
    cache = _load_cache(cache_file)
    items, failed, cached = {}, [], []
    for code, category in wanted.items():
        entry = cache.get(code) or {}
        if not refresh and _fresh(entry, cache_hours, now):
            items[code] = entry["item"]
            cached.append(code)
            continue

        def one(code=code):
            pid = product_id(code, getter)
            html = getter(ITEM.format(pid=pid), HOME).decode("utf-8", "replace")
            item = parse_item(html)
            item.update(product_id=pid, url=ITEM.format(pid=pid))
            return item

        try:
            item = _retry(one, sleep=sleep)
        except Exception:
            failed.append(code)
            continue
        item["fetched_at"] = now.isoformat()
        items[code] = item
        cache[code] = {"fetched_at": now.isoformat(), "item": item}
        cached.append(code)
        if delay:
            sleep(delay + random.uniform(0, delay * 0.5))
    ladders = {}
    if ladder and items:
        ids = {code: item.get("product_id") for code, item in items.items()}
        fetch_ladders = ladder_getter or browser_ladders
        try:
            ladders = fetch_ladders(list(items), ids) or {}
        except ValueError:
            if not ladder_getter:
                raise
        for code, data in ladders.items():
            if code in cache:
                cache[code].setdefault("ladder", data)
    rows = []
    for code, category in wanted.items():
        item = items.get(code)
        if item is None:
            continue
        lad = ladders.get(code) or (cache.get(code) or {}).get("ladder") or {}
        tiers = lad.get("tiers") or []
        row = {
            "商品编号": code, "型号": item.get("mpn") or "", "品牌": item.get("brand") or "",
            "封装": item.get("package") or "", "分类": _category(category, item),
            "单价(元)": "" if item.get("price") is None or tiers else str(item.get("price")),
            "阶梯价": ";".join(f"{q}+:{p}" for q, p in tiers),
            "币种": "CNY",
            "库存": lad.get("stock") if lad.get("stock") is not None else
                    ("" if item.get("stock") is None else item.get("stock")),
            "最小起订量": lad.get("moq") if lad.get("moq") is not None else
                      ("" if item.get("moq") is None else item.get("moq")),
            "最小包装量": "" if item.get("mpq") is None else item.get("mpq"),
            "整盘": "" if item.get("reel") is None else item.get("reel"),
            "库类型": item.get("tier") or "", "采集时间": now.isoformat(),
            "描述": item.get("name") or "", "规格参数": item.get("params") or "",
            "数据手册": item.get("datasheet") or "",
        }
        rows.append(row)
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        temp = cache_file.with_suffix(".tmp")
        temp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(cache_file)
    except OSError:
        pass  # cache is an optimisation; a read-only home must not fail the fetch
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    if sources:
        with Path(sources).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=SOURCES)
            writer.writeheader()
            for row in rows:
                item = items[row["商品编号"]]
                writer.writerow(dict(lcsc=row["商品编号"], product_id=item.get("product_id", ""),
                                     url=item.get("url", ""), price=row["单价(元)"], tiers=row["阶梯价"],
                                     stock=row["库存"], smt_label=item.get("smt_label", ""), name=row["描述"],
                                     fetched_at=row["采集时间"], error=""))
            for code in failed:
                writer.writerow(dict(lcsc=code, error="fetch failed"))
    return dict(requested=list(wanted), ok=len(rows), failed=failed, cached=cached, ladder=len(ladders),
                captured_at=now.isoformat(), out=str(out))
