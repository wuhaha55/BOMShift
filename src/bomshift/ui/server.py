"""固定路由的回环工作台。没有静态目录映射、路径参数或工程写接口。"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import csv
from io import StringIO
import json
from pathlib import Path
import secrets
from threading import BoundedSemaphore
import webbrowser

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from bomshift.ingest.errors import diagnostic
from bomshift.ingest.supply_health import Boards, Market, Notices
from bomshift.agent.orchestrator import unique_json_pairs
from bomshift.ingest.catalog_importer import parse_catalog, checklist
from bomshift.report.renderer import DESIGN_TOKENS, BRAND_SVG
from bomshift.ui.custom import custom_analyze
from bomshift.ui.presets import Selection, analyze, CASES, EXAMPLES, MODES, LIMIT


class ScanUpload(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    name: str = Field(min_length=1, max_length=255)
    format: Literal["csv", "xlsx"]
    content_b64: str = Field(min_length=1)
    boards: Boards = 5
    market: Market = "normal"
    notices: Notices = Field(default_factory=list)


def page(*, packed=None, token=None):
    template = Path(__file__).with_name("workbench.html").read_text(encoding="utf-8")
    templates = {name: (EXAMPLES / "real_parts_demo" / name).read_text("utf-8")
                 for name in ("bom.csv", "quotes_template.csv")}
    config = json.dumps(dict(token=token, packed=packed, templates=templates), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return (template.replace("/*TOKENS*/", DESIGN_TOKENS).replace("<!--BRAND-->", BRAND_SVG)
            .replace("/*CONFIG*/null", config)).encode()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, data, media=None):
        html = isinstance(data, bytes)
        body = data if html else json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", (media or ("text/html" if html else "application/json")) + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)
        if self.command == "POST" and status in (403, 404, 413, 415, 503):
            # Windows can reset the socket if a rejected POST is closed while
            # the body is still in flight. Discard only a bounded, framed body
            # after sending the verdict. Never parse it or reuse this connection.
            self.close_connection = True
            sizes = self.headers.get_all("Content-Length", [])
            if (len(sizes) == 1 and "Transfer-Encoding" not in self.headers
                    and sizes[0].isascii() and sizes[0].isdigit() and len(sizes[0]) <= 4
                    and 0 < int(sizes[0]) <= 8192):
                self.connection.settimeout(0.25)
                try:
                    self.rfile.read(int(sizes[0]))
                except OSError:
                    pass

    def _route(self, allowed):
        if self.headers.get_all("Host") != [self.server.address]:
            self._send(403, {"error": "仅接受本机工作台地址"})
        elif self.path not in allowed or self.requestline.split()[1] != self.path:
            self._send(404, {"error": "无此路由"})
        else:
            return True
        return False

    def do_GET(self):
        if not self._route(("/", "/workbench.html", "/api/presets", "/api/stm32-demo", "/favicon.ico")):
            return
        if self.path == "/api/presets":
            self._send(200, dict(cases=list(CASES), modes=MODES, limit=LIMIT))
        elif self.path == "/api/stm32-demo":
            self._send(200, (EXAMPLES / "real_stm32_scan/bom.csv").read_bytes(), "text/csv")
        elif self.path == "/favicon.ico":
            self._send(204, b"")
        else:
            self._send(200, self.server.html)

    def do_POST(self):
        if not self._route(("/api/analyze", "/api/custom-analyze", "/api/import", "/api/scan-basic")):
            return
        if (self.headers.get("Origin") not in (None, "http://" + self.server.address)
                or self.headers.get_all("X-BOMShift-Token") != [self.server.token]):
            return self._send(403, {"error": "请重新打开本机工作台"})
        scan = self.path == "/api/scan-basic"
        quote = self.path == "/api/import"
        custom = self.path == "/api/custom-analyze"
        limit = 32 * 1024 * 1024 if custom else 8 * 1024 * 1024 if quote or scan else 2048
        media = self.headers.get_content_type()
        scan_json = scan and media == "application/json"
        if not scan_json and media != ("application/octet-stream" if quote or scan else "application/json"):
            return self._send(415, {"error": "请求类型无效"})
        length = self.headers.get("Content-Length", "")
        if ("Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1
                or not length.isascii() or not length.isdigit() or len(length) > 9
                or not 0 < int(length) <= limit):
            return self._send(413, {"error": "请求长度无效"})
        if not self.server.slots.acquire(blocking=False):
            return self._send(503, {"error": "工作台繁忙，请稍后重试"})
        filename = self.headers.get("X-Filename")
        try:
            self.connection.settimeout(10)
            raw = self.rfile.read(int(length))
            if len(raw) != int(length):
                raise ValueError
            if scan_json:
                from bomshift.ingest.basic_matcher import scan_basic
                request = ScanUpload.model_validate(json.loads(raw.decode("utf8"), object_pairs_hook=unique_json_pairs))
                filename = request.name
                data = scan_basic(base64.b64decode(request.content_b64, validate=True),
                                  xlsx=request.format == "xlsx", boards=request.boards,
                                  market=request.market, notices=request.notices)
            elif quote or scan:
                fmt = self.headers.get("X-Format")
                if fmt == "tsv" and quote:
                    converted = StringIO(newline="")
                    csv.writer(converted).writerows(csv.reader(
                        StringIO(raw.decode("utf-8-sig"), newline=""), delimiter="\t", strict=True))
                    raw = converted.getvalue().encode()
                elif fmt not in ("csv", "xlsx"):
                    raise ValueError
                if scan:
                    from bomshift.ingest.basic_matcher import scan_basic
                    data = scan_basic(raw, xlsx=fmt == "xlsx", boards=int(self.headers.get("X-Boards", "5")),
                                      market=self.headers.get("X-Market", "normal"))
                else:
                    snap = parse_catalog(raw, xlsx=fmt == "xlsx", captured_at=self.headers.get("X-Captured-At"))
                    data = dict(catalog=snap.model_dump(mode="json"), checklist=checklist(snap))
                    if fmt == "tsv":
                        data["converted_csv"] = raw.decode()
            else:
                obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_json_pairs)
                data = custom_analyze(obj) if custom else analyze(Selection.model_validate(obj))
        except Exception as exc:
            message = ("请核对 BOM 格式、批量、情景和公告 JSON。" if scan else
                       "请核对人民币报价、表头、带时区的采集时间及工作表静态值。" if quote
                       else "参数或样本无效。请检查批量、费率及改版权限。")
            error = diagnostic(exc, filename, message)
            if not isinstance(exc, (ValueError, csv.Error, ArithmeticError)):
                error["error"] = message
                error["file"] = filename
            elif error["error"] != message:
                error["error"] = message + " " + error["error"]
            return self._send(400, error)
        finally:
            self.server.slots.release()
        self._send(200, data)


class Workbench(ThreadingHTTPServer):
    def __init__(self, port=8765):
        self.token = secrets.token_hex(32)
        self.html = page(token=self.token)
        self.slots = BoundedSemaphore(2)
        super().__init__(("127.0.0.1", port), Handler)
        self.address = f"127.0.0.1:{self.server_port}"


def run(port, *, open_browser=True):
    if not 0 <= port <= 65535:
        raise ValueError("端口越界")
    with Workbench(port) as server:
        url = "http://" + server.address + "/"
        print(f"BOMShift 工作台  {url}  ·  Ctrl+C 停止", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
