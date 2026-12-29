"""Shared public quote requests, pacing and access challenge detection."""
import http.cookiejar
import json
import random
import re
import time
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
SEARCH = "https://easyeda.com/api/eda/product/search?keyword={keyword}&page=1&pageSize={limit}"
BLOCK_REASONS = {"HTTP_401", "HTTP_403", "HTTP_429", "ANTI_BOT_OR_LOGIN_REQUIRED"}


class Blocked(ValueError):
    """Stop the batch without attempting to renew the session."""


def block_reason(exc):
    if isinstance(exc, Blocked) or str(exc) in BLOCK_REASONS:
        return str(exc)
    status = getattr(exc, "code", None)
    if status in (401, 403, 429):
        return f"HTTP_{status}"
    if isinstance(exc, OSError) and (match := re.search(r"\b(401|403|429)\b", str(exc))):
        return f"HTTP_{match[1]}"
    return None


def check_access(text, url=""):
    if re.search(r"/(?:login|signin|captcha)(?:[./?#]|$)", url, re.I) or re.search(
        r"验证码|滑块验证|安全验证|人机验证|请(?:先)?登录|登录后(?:查看|访问)|captcha|"
        r"verify you are human|access denied|sign in to continue|<title[^>]*>[^<]*(?:登录|login)",
        text, re.I
    ):
        raise Blocked("ANTI_BOT_OR_LOGIN_REQUIRED")


class Pace:
    """One conservative interval across API, static GETs and page navigations."""

    def __init__(self, delay, *, jitter=None, stop_on_429=False):
        self.delay = delay
        self.jitter = delay * .25 if jitter is None else jitter
        self.stop_on_429 = stop_on_429
        self.next_start = 0

    def remaining(self):
        return max(0, self.next_start - time.monotonic())

    def started(self):
        self.next_start = time.monotonic() + self.delay + random.uniform(0, self.jitter)

    def wait(self, sleep):
        if remaining := self.remaining():
            sleep(remaining)
        self.started()


def check_response(text):
    if "__NEXT_DATA__" in text:
        text = re.sub(r"<script[^>]*>.*?</script>", "", text, flags=re.S | re.I)
    check_access(text)


def page_data(html, missing):
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)</script>', html)
    if not match:
        raise ValueError(missing)
    return json.loads(match.group(1))


def search_url(keyword, limit):
    return SEARCH.format(keyword=urllib.parse.quote(keyword), limit=limit)


def product_list(raw):
    data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    return (data.get("result") or {}).get("productList") or []


def quote_request(url, referer=None, *, reference=False):
    headers = {
        "User-Agent": UA,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8" if reference else "zh-CN,zh;q=0.9",
        "Accept": "application/json,text/html,*/*" if reference else "application/json,text/plain,*/*",
    }
    if "easyeda.com" in url:
        headers.update(Origin="https://easyeda.com", Referer="https://easyeda.com/")
    elif referer:
        headers["Referer"] = referer
    return urllib.request.Request(url, headers=headers)


class HttpGetter:
    def __init__(self, timeout=30.0):
        self.timeout = timeout
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def __call__(self, url, referer=None):
        request = quote_request(url, referer)
        with self.opener.open(request, timeout=self.timeout) as response:
            check_access("", response.geturl())
            return response.read()
