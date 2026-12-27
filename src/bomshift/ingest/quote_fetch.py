"""Optional quote fetcher for public LCSC (szlcsc.com) product pages.

Static display values may be supplemented by a rendered CNY ladder.
Stop on access challenges. Display prices are not settlement prices.
"""
import asyncio
import csv
import http.cookiejar
import json
import math
import random
import re
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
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
COLUMNS = ["商品编号", "型号", "品牌", "封装", "分类", "单价(元)", "阶梯价", "价格口径", "展示末档参考(非起订)", "币种", "库存", "最小起订量",
           "最小包装量", "整盘", "库类型", "采集时间", "描述", "规格参数", "数据手册"]
SOURCES = ["lcsc", "product_id", "url", "price", "static_last_tier_ref", "tiers", "stock", "smt_label", "name", "fetched_at", "error", "price_basis", "warning"]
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
  const stock = (body.match(/现货\s*[:：]?\s*([\d,]+)/) || [])[1] || null;
  return {rows, moq, stock};
}"""


def now_cn():
    return datetime.now(CN).replace(microsecond=0).isoformat()


class Blocked(ValueError):
    """Stop the batch without attempting to renew the session."""


def _check_access(text, url=""):
    if re.search(r"/(?:login|signin|captcha)(?:[./?#]|$)", url, re.I) or re.search(
        r"验证码|滑块验证|安全验证|人机验证|请(?:先)?登录|登录后(?:查看|访问)|captcha|"
        r"verify you are human|access denied|sign in to continue|<title[^>]*>[^<]*(?:登录|login)",
        text, re.I
    ):
        raise Blocked("ANTI_BOT_OR_LOGIN_REQUIRED")


def _backoff(index, headers):
    value = (headers or {}).get("Retry-After") or (headers or {}).get("retry-after")
    if value:
        try:
            seconds = float(value)
        except ValueError:
            try:
                seconds = parsedate_to_datetime(value).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                seconds = None
        if seconds is not None and math.isfinite(seconds):
            return min(60, max(0, seconds))
    return min(60, 2 ** (index + 1) + random.uniform(0, 1))


class Pace:
    """One conservative interval across API, static GETs and page navigations."""

    def __init__(self, delay):
        self.delay = delay
        self.next_start = 0

    def remaining(self):
        return max(0, self.next_start - time.monotonic())

    def started(self):
        self.next_start = time.monotonic() + self.delay + random.uniform(0, self.delay * .25)


class HttpGetter:
    def __init__(self, timeout=30.0):
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def __call__(self, url, referer=None):
        headers = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9",
                   "Accept": "application/json,text/plain,*/*"}
        if "easyeda.com" in url:
            headers["Origin"] = "https://easyeda.com"
            headers["Referer"] = "https://easyeda.com/"
        elif referer:
            headers["Referer"] = referer
        request = urllib.request.Request(url, headers=headers)
        with self.opener.open(request, timeout=self.timeout) as response:
            _check_access("", response.geturl())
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


def _count(value):
    text = str(value).strip()
    if re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", text):
        return int(text.replace(",", ""))
    if isinstance(value, float) and value.is_integer() and value >= 0:
        return int(value)
    return None


def parse_item(html):
    _check_access(re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.S | re.I))
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)</script>', html)
    if not match:
        raise ValueError("商品页缺少 __NEXT_DATA__")
    pp = (json.loads(match.group(1)).get("props") or {}).get("pageProps") or {}
    web = pp.get("webData") or {}
    rec = web.get("productRecord") or {}
    stock = _count(web.get("totalStockNumber"))
    if stock is None:
        stock = _count(rec.get("stockNumber"))
    moq = _count(web.get("limitNumberEncapPrice"))
    if moq is not None and moq <= 0:
        moq = None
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
        "stock": stock, "moq": moq,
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

    return {"tiers": tiers, "moq": _count(raw.get("moq")), "stock": _count(raw.get("stock"))}


READY_JS = r"""() => Array.from(document.querySelectorAll('[data-anchor-id="gm"] span'))
    .some(s => /^\d+\+$/.test(s.textContent.trim()) && s.nextElementSibling?.textContent.trim())"""


async def _read_page(page, url, timeout, navigate, pace=None):
    for index in range(4):
        response = await navigate(page, url)
        status = response.status if response else 0
        if status == 403:
            raise Blocked("HTTP_403")
        _check_access(await page.inner_text("body", timeout=timeout), page.url)
        if status != 429:
            break
        if index == 3:
            raise ValueError("HTTP_429")
        delay = _backoff(index, response.headers)
        if pace:
            pace.next_start = max(pace.next_start, time.monotonic() + delay)
        await asyncio.sleep(delay)
    if status >= 400:
        raise ValueError(f"HTTP_{status}")
    try:
        await page.wait_for_selector('[data-anchor-id="gm"]', timeout=timeout)
        await page.wait_for_function(READY_JS, timeout=timeout)
    except Exception as exc:
        _check_access(await page.inner_text("body", timeout=timeout), page.url)
        raise ValueError("LADDER_TIMEOUT") from exc
    _check_access(await page.inner_text("body", timeout=timeout), page.url)
    return parse_ladder(await page.evaluate(LADDER_JS))


async def _render(context, ids, pace, timeout, done):
    slots = asyncio.Semaphore(2)
    lock = asyncio.Lock()
    blocked = None

    async def navigate(page, url):
        async with lock:
            if pace.delay:
                while not blocked and (remaining := pace.remaining()):
                    await asyncio.sleep(remaining)
            else:
                await asyncio.sleep(0)
            if blocked:
                raise blocked
            pace.started()
        return await page.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)

    async def one(code, pid):
        nonlocal blocked
        async with slots:
            if blocked:
                done(code, {}, str(blocked))
                return
            page = None
            try:
                page = await context.new_page()
                data = await _read_page(page, ITEM.format(pid=pid), min(20000, timeout * 1000), navigate, pace)
            except Blocked as exc:
                blocked = exc
                done(code, {}, str(exc))
            except Exception as exc:
                done(code, {}, str(exc) if isinstance(exc, ValueError) else f"LADDER_{type(exc).__name__}")
            else:
                done(code, data, "")
            finally:
                if page:
                    await page.close()

    await asyncio.gather(*(one(code, pid) for code, pid in ids.items()))


async def browser_ladders(ids, pace, timeout, done):
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise ValueError("PLAYWRIGHT_UNAVAILABLE") from exc
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        try:
            context = await browser.new_context(user_agent=UA)
            await _render(context, ids, pace, timeout, done)
        finally:
            await browser.close()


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


def _request(getter, url, referer, pace, sleep):
    for index in range(4):
        wait = pace.remaining()
        if wait:
            sleep(wait)
        pace.started()
        try:
            raw = getter(url, referer)
            text = raw.decode("utf-8", "replace")
            if "__NEXT_DATA__" not in text:
                _check_access(text)
            return raw
        except OSError as exc:
            status = getattr(exc, "code", None)
            if status == 403 or (not status and re.search(r"\b403\b", str(exc))):
                raise Blocked("HTTP_403") from exc
            if (status and status != 429 and status < 500) or index == 3:
                if status:
                    raise ValueError(f"HTTP_{status}") from exc
                raise
            sleep(_backoff(index, getattr(exc, "headers", None)))


def _save_cache(path, cache):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            json.dump(cache, stream, ensure_ascii=False)
        Path(stream.name).replace(path)
    except OSError as exc:
        print(f"缓存写入失败: {exc}", file=sys.stderr)


def _category(part_category, item):
    value = normalize_category(part_category or "")
    return value if value != "unknown" else normalize_category(item.get("catalog") or "")


def fetch_quotes(bom=None, *, out, include_candidates=False, codes=None, search=None, limit=10, boards=5,
                 cache_hours=24.0, refresh=False, delay=2.0, timeout=30.0, ladder="auto", sources=None,
                 getter=None, sleep=None, now=None, cache_path=None, ladder_getter=None):
    """Fetch public product-page quotes for BOM codes, explicit codes and/or a keyword search.

    Auto mode marks static fallbacks per code in the source file and summary.
    """
    if boards <= 0:
        raise ValueError("--boards 须为正整数")
    if not math.isfinite(delay) or delay < 0 or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("--delay 须非负，--timeout 须为正数")
    sleep = sleep or time.sleep
    if getter is None and delay < 1.5:
        print("--delay 已提高到 1.5 秒", file=sys.stderr)
        delay = 1.5
    pace = Pace(delay)
    client = getter or HttpGetter(timeout)

    def request(url, referer=None):
        return _request(client, url, referer, pace, sleep)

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
        try:
            matches = search_codes(search, limit, request)
        except Blocked as exc:
            raise ValueError(f"{exc}，请稍后重试或改用手动导出的 CSV") from exc
        for code in matches:
            wanted.setdefault(code, "unknown")
    if not wanted:
        raise ValueError("没有可抓取的 LCSC 料号（给 --bom / --codes / --search 之一）")
    out = Path(out)
    if bom and out.exists() and out.resolve() == Path(bom).resolve():
        raise ValueError("--out 不能与 BOM 相同")
    cache_file = Path(cache_path) if cache_path else Path.home() / _CACHE
    cache = _load_cache(cache_file)
    items, failed, cached = {}, [], []
    pending, ladders, warnings, bases = {}, {}, {}, {}
    blocked = None

    def progress(code, message):
        print(f"[{len(bases) + len(failed)}/{len(wanted)}] {code} {message}", file=sys.stderr, flush=True)

    def fail(code, reason):
        failed.append(dict(code=code, reason=reason))
        items.pop(code, None)
        progress(code, f"FAIL {reason}")

    def finish(code, data, reason=""):
        if reason in ("HTTP_403", "ANTI_BOT_OR_LOGIN_REQUIRED", "HTTP_429"):
            fail(code, reason)
            return
        item = items[code]
        notes = []
        if data:
            ladders[code] = data
        if data.get("tiers"):
            bases[code] = "RENDERED_LADDER"
            message = f"阶梯{len(data['tiers'])}档"
        elif item.get("price") in (None, ""):
            fail(code, "PRICE_MISSING" + (f": {reason}" if reason else ""))
            return
        else:
            bases[code] = "LAST_TIER_STATIC_FALLBACK"
            notes.append(reason or "LADDER_MISSING")
            message = "静态回退 仅最后一档展示价，非起订价"
        stock = data.get("stock")
        if stock is None:
            stock = item.get("stock")
        if stock is None:
            notes.append("STOCK_MISSING")
        if notes:
            warnings[code] = ", ".join(notes)
        hit = "缓存命中 " if code in cached else ""
        progress(code, f"{hit}{message} 库存{stock if stock is not None else '未知'} {warnings.get(code, '')}".rstrip())

    for code in wanted:
        entry = cache.get(code) or {}
        if not refresh and _fresh(entry, cache_hours, now) and entry.get("item"):
            items[code] = entry["item"]
            cached.append(code)
        elif blocked:
            fail(code, blocked)
            continue
        else:
            try:
                pid = product_id(code, request)
                url = ITEM.format(pid=pid)
                item = parse_item(request(url, HOME).decode("utf-8", "replace"))
            except Blocked as exc:
                blocked = str(exc)
                fail(code, blocked)
                continue
            except (ValueError, OSError, TypeError, AttributeError) as exc:
                fail(code, str(exc) or type(exc).__name__)
                continue
            item.update(product_id=pid, url=url, fetched_at=now.isoformat())
            items[code] = item
            entry = cache[code] = {"fetched_at": now.isoformat(), "item": item}
            _save_cache(cache_file, cache)
        if not ladder:
            finish(code, {}, "LADDER_DISABLED")
        elif (entry.get("ladder") or {}).get("tiers"):
            finish(code, entry["ladder"])
        else:
            pending[code] = items[code]["product_id"]
            print(f"[{len(items) + len(failed)}/{len(wanted)}] {code} 等待阶梯价", file=sys.stderr, flush=True)

    def done(code, data, reason=""):
        pending.pop(code)
        if data.get("tiers"):
            cache[code]["ladder"] = data
            _save_cache(cache_file, cache)
        finish(code, data, reason)

    if pending and not blocked:
        try:
            if ladder_getter:
                results = ladder_getter(list(pending), dict(pending)) or {}
                for code in list(pending):
                    done(code, results.get(code) or {})
            else:
                asyncio.run(browser_ladders(dict(pending), pace, timeout, done))
        except Blocked as exc:
            for code in list(pending):
                done(code, {}, str(exc))
        except Exception as exc:
            if ladder is True:
                raise ValueError(f"--ladder 需要 playwright 与本机 Edge: {exc}") from exc
            detail = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            for code in list(pending):
                done(code, {}, f"RENDER_UNAVAILABLE: {detail}")
    elif pending:
        for code in pending:
            finish(code, {}, "RENDER_SKIPPED_AFTER_" + blocked)
    if any(f["reason"] in ("HTTP_403", "ANTI_BOT_OR_LOGIN_REQUIRED") for f in failed):
        print("访问受限，请稍后重试或改用手动导出的 CSV", file=sys.stderr)

    rows = []
    for code, category in wanted.items():
        item = items.get(code)
        if item is None:
            continue
        lad = ladders.get(code, {})
        tiers = lad.get("tiers") or []
        basis_code = bases[code]
        static_ref = "" if tiers or item.get("price") is None else str(item.get("price"))
        row = {
            "商品编号": code, "型号": item.get("mpn") or "", "品牌": item.get("brand") or "",
            "封装": item.get("package") or "", "分类": _category(category, item),
            # 静态回退的 price 仅为末档展示价，不得填入单价列进入 TCO 计算。
            "单价(元)": "",
            "阶梯价": ";".join(f"{q}+:{p}" for q, p in tiers),
            "价格口径": basis_code,
            "展示末档参考(非起订)": static_ref,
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
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    if sources:
        Path(sources).parent.mkdir(parents=True, exist_ok=True)
        with Path(sources).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=SOURCES)
            writer.writeheader()
            for row in rows:
                item = items[row["商品编号"]]
                writer.writerow(dict(lcsc=row["商品编号"], product_id=item.get("product_id", ""),
                                     url=item.get("url", ""), price=row["单价(元)"],
                                     static_last_tier_ref=row["展示末档参考(非起订)"], tiers=row["阶梯价"],
                                     stock=row["库存"], smt_label=item.get("smt_label", ""), name=row["描述"],
                                     fetched_at=row["采集时间"], error="", price_basis=bases[row["商品编号"]],
                                     warning=warnings.get(row["商品编号"], "")))
            for failure in failed:
                writer.writerow(dict(lcsc=failure["code"], error=failure["reason"]))
    modes = set(bases.values())
    basis = "MIXED" if len(modes) > 1 else next(iter(modes), "NONE")
    return dict(requested=list(wanted), ok=len(rows), failed=failed, cached=cached, ladder=sum(v == "RENDERED_LADDER" for v in bases.values()),
                ladder_mode=ladder, price_basis=basis, warnings=warnings,
                captured_at=now.isoformat(), out=str(out))
