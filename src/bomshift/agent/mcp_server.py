"""MCP stdio。工程、规则与可选报价文件均由宿主在启动时绑定。"""
import json
import sys
from typing import Annotated

from pydantic import Field

from bomshift import __version__
from bomshift.agent.orchestrator import unique_json_pairs
from bomshift.agent.tools import Query, invoke, render
from bomshift.ingest import basic_matcher
from bomshift.ingest.price_provider import overlay_prices
from bomshift.ingest.catalog_importer import checklist, parse_catalog
from bomshift.schemas import Contract, PositiveCount

_VERSION = "2025-11-25"
MAX_CACHED_CATALOGS = 16
_LIMIT = 1024 * 1024
Quantity = Annotated[PositiveCount, Field(le=10000)]


class WithCatalog(Contract):
    catalog_ref: str | None = Field(default=None, min_length=1, description="本会话 import_catalog 返回的报价引用")


class Analyze(WithCatalog):
    boards: Quantity


class Inspect(Analyze):
    ref: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,31}$")


class Compare(WithCatalog):
    quantities: tuple[Quantity, ...] = Field(min_length=2, max_length=8)


class Import(Contract):
    csv_text: str | None = Field(default=None, min_length=1, max_length=262144)
    captured_at: str | None = Field(default=None, max_length=48)


class DataStatus(Contract):
    pass


class RefreshData(Contract):
    pass


_TOOLS = {
    "bomshift_data_status": (DataStatus, "只读 / 不得生成价格 / 调用扫描前先看 data-status。核对随包镜像与工程快照日期。"),
    "bomshift_refresh_data": (RefreshData, "不得生成价格 / 调用扫描前先看 data-status；仅刷新固定基础库镜像"
                              "（*.github.io 静态 CSV + SHA-256 校验，不接受任意 URL，不刷新报价文件，失败不改旧文件，非只读缓存写入）。"),
    "bomshift_analyze_bom": (Analyze, "分析宿主绑定的 BOM，按指定片数复核门禁及成本。"),
    "bomshift_inspect_ref": (Inspect, "查询单个位号的门禁依据，不能更改候选或解锁。"),
    "bomshift_compare_quantities": (Compare, "按严格递增的批量复算并返回成本切换点。"),
    "bomshift_import_catalog": (Import, "转换人民币报价 CSV 文本（需含时区的采集时间），或空参数读取宿主预绑定报价。"
                               "返回待核快照、清单及可在本会话分析时使用的 catalog_ref，不改工程。"),
}


def _result(data, failed=False):
    return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, allow_nan=False)}],
            "structuredContent": data, "isError": failed}


def _error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


class Server:
    def __init__(self, project, catalog=None):
        self.project = project
        self.catalog = catalog
        self.catalogs = {}
        self.state = "new"

    def _call(self, args):
        if isinstance(args, DataStatus):
            catalog = self.project.gates.catalog
            return basic_matcher.data_status(extra_snapshots=[
                dict(source_type=catalog.source_type, as_of=catalog.captured_at.isoformat())])
        if isinstance(args, RefreshData):
            return basic_matcher.sync(basic_matcher.META["source_url"], basic_matcher.CACHE)
        if isinstance(args, Import):
            if args.csv_text is None:
                if self.catalog is None or args.captured_at is not None:
                    raise ValueError("需要报价文本或已绑定报价")
                snapshot = self.catalog
            else:
                snapshot = parse_catalog(args.csv_text.encode("utf-8"), captured_at=args.captured_at)
            ref = snapshot.snapshot_id
            self.catalogs.pop(ref, None)
            self.catalogs[ref] = snapshot
            if len(self.catalogs) > MAX_CACHED_CATALOGS:
                self.catalogs.pop(next(iter(self.catalogs)))
            return {"catalog_ref": ref, "snapshot": snapshot.model_dump(mode="json"),
                    "missing_evidence_checklist": checklist(snapshot)}
        if isinstance(args, Inspect):
            query = Query(tool="inspect", boards=(args.boards,), refs=(args.ref,))
        elif isinstance(args, Compare):
            query = Query(tool="compare", boards=args.quantities, refs=())
        else:
            query = Query(tool="quote", boards=(args.boards,), refs=())
        project = self.project
        if args.catalog_ref:
            snapshot = self.catalogs.get(args.catalog_ref)
            if snapshot is None:
                raise ValueError("报价引用不在当前会话")
            project = project.with_catalog(overlay_prices(project.gates.catalog, snapshot, eval_clock=project.cfg.eval_clock))
        data = invoke(project, query)
        if args.catalog_ref:
            data["catalog_ref"] = args.catalog_ref
            data["notes"].append(f"叠加待核报价 {snapshot.snapshot_id}，采集时间 {snapshot.captured_at.isoformat()}。")
        return {"tool_result": data, "report": render(data)}

    def handle(self, obj):
        if (not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0"
                or not isinstance(obj.get("method"), str)
                or set(obj) - {"id", "jsonrpc", "method", "params"}):
            return _error(None, -32600, "无效 JSON-RPC 请求")
        method, params = obj["method"], obj.get("params", {})
        if "id" not in obj:
            if method == "notifications/initialized" and self.state == "starting" and isinstance(params, dict):
                self.state = "ready"
            return None
        rid = obj["id"]
        if type(rid) not in (int, str):
            return _error(None, -32600, "请求 ID 无效")
        if not isinstance(params, dict):
            return _error(rid, -32602, "参数应为对象")
        if method == "initialize":
            if self.state != "new":
                return _error(rid, -32600, "请勿重复初始化")
            version = params.get("protocolVersion")
            if (not isinstance(version, str) or not isinstance(params.get("capabilities"), dict)
                    or not isinstance(params.get("clientInfo"), dict)):
                return _error(rid, -32602, "缺少客户端信息或协议版本")
            self.state = "starting"
            result = {"protocolVersion": version if version in ("2025-06-18", _VERSION) else _VERSION,
                      "serverInfo": {"name": "bomshift", "version": __version__},
                      "capabilities": {"tools": {"listChanged": False}}}
        elif method == "ping":
            result = {}
        elif self.state != "ready":
            return _error(rid, -32002, "请先完成初始化握手")
        elif method == "tools/list":
            result = {"tools": [
                {"name": name, "description": desc, "inputSchema": schema.model_json_schema(),
                 "annotations": {"readOnlyHint": schema is not RefreshData, "openWorldHint": schema is RefreshData}}
                for name, (schema, desc) in _TOOLS.items()]}
        elif method == "tools/call":
            name = params.get("name")
            if (not isinstance(name, str) or name not in _TOOLS
                    or set(params) - {"name", "arguments", "_meta"}):
                return _error(rid, -32602, "工具未授权或参数无效")
            try:
                args = _TOOLS[name][0].model_validate(params.get("arguments", {}))
            except ValueError:
                return _error(rid, -32602, "工具参数不符合契约")
            try:
                result = _result(self._call(args))
            except (ValueError, OSError, ArithmeticError):
                message = ("基础库镜像刷新失败，旧缓存未更新。请检查网络、镜像格式和缓存写入权限。"
                           if isinstance(args, RefreshData) else "无法核验输入，请核对批量顺序、位号、报价或宿主绑定文件。")
                result = _result({"error": message}, True)
        else:
            return _error(rid, -32601, "不支持该方法")
        return {"jsonrpc": "2.0", "id": rid, "result": result}


def _invalid_constant(value):
    raise ValueError("无效 JSON 数值")


def serve(project, catalog=None, *, reader=None, writer=None):
    """UTF-8 单行帧。stdout 不得出现日志、提示、路径和异常堆栈。"""
    reader = reader if reader is not None else sys.stdin.buffer
    writer = writer if writer is not None else sys.stdout.buffer
    server = Server(project, catalog)
    while line := reader.readline(_LIMIT + 1):
        if len(line) > _LIMIT:
            while line and not line.endswith(b"\n"):
                line = reader.readline(_LIMIT + 1)
            reply = _error(None, -32600, "请求过长")
        else:
            try:
                obj = json.loads(line.decode("utf-8"), object_pairs_hook=unique_json_pairs, parse_constant=_invalid_constant)
            except (ValueError, RecursionError):
                reply = _error(None, -32700, "无效 JSON")
            else:
                try:
                    reply = server.handle(obj)
                except Exception:
                    reply = _error(obj.get("id") if isinstance(obj, dict) else None, -32603, "工具执行失败")
        if reply is not None:
            writer.write(json.dumps(reply, ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n")
            writer.flush()
    return 0
