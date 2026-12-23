"""本机嘉立创 CLI 的固定操作集。禁止外部 JavaScript、用户会话和全局模式切换。"""

import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from bomshift.schemas import Contract
from pydantic import Field


class BridgeError(ValueError):
    pass


class Export(Contract):
    sch: list[dict]
    pcb: list[dict]
    netlist: dict
    erc: list[dict]
    drc: list[dict]
    written: list = Field(default_factory=list)


def _direct(args):
    exe = shutil.which("lceda-pro")
    if not exe:
        raise BridgeError("未安装 lceda-pro，请使用模式 B")
    try:
        result = subprocess.run([exe, *args], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=200, shell=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BridgeError("客户端启动或通信失败，请检查日志目录权限或使用模式 B") from exc
    return result.returncode, result.stdout.decode("utf-8-sig", "replace")


def desktop_pipe(args):
    """PowerShell 父进程持有桌面 CLI，Python 只接收标准 JSON 返回值。"""
    print(json.dumps({"argv": args}, ensure_ascii=True), flush=True)
    line = sys.stdin.readline()
    if not line:
        raise BridgeError("PowerShell 客户端通道断开")
    packet = json.loads(line)
    return packet["exit"], packet["stdout"]


class LcedaBridge:
    def __init__(self, transport=_direct):
        self._send = transport
        self.session = None
        self.version = None

    def _command(self, *args):
        code, output = self._send(args)
        try:
            envelope = json.loads(output)
        except ValueError as exc:
            raise BridgeError("lceda-pro 未返回 JSON，请检查权限或降级到模式 B") from exc
        if code or not isinstance(envelope, dict) or envelope.get("ok") is not True:
            error = envelope.get("error", {}) if isinstance(envelope, dict) else {}
            raise BridgeError(f"客户端操作失败 {str(error)[:400]}，可降级到模式 B")
        if envelope.get("value") is None:
            raise BridgeError("客户端未返回业务结果")
        return envelope["value"]

    def doctor(self):
        state = self._command("doctor")
        if not isinstance(state, dict) or not all(state.get(k) is True for k in
                                                 ("connected", "versionMatch", "resultChannel")):
            raise BridgeError("客户端未连接或版本不匹配，请先启动专业版或降级到模式 B")
        version = state.get("bridgeVersion") or ""
        match = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:\.|$)", version)
        if not match or tuple(map(int, match.groups())) < (4, 1, 70):
            raise BridgeError("客户端须为 4.1.70+，请升级或降级到模式 B")
        self.version = version
        return version

    def _invoke(self, action, edits):
        if action not in ("read", "apply") or not self.session:
            raise BridgeError("非法调用")
        payload = json.dumps({"action": action, "edits": edits}, ensure_ascii=True, separators=(",", ":"))
        if len(payload) > 20000:
            raise BridgeError("补丁过大，请拆分独立批次")
        return self._command("invoke", "--session", self.session, "--code-file",
                             Path(__file__).with_name("client.js").resolve().as_posix(),
                             "--args", payload, "--timeout", "150000")

    def visit(self, project_copy, prepare=None):
        """一次打开、导出、可选写入、关闭。复验须另开新会话。"""
        path = Path(project_copy).resolve(strict=True)
        if not self.version or self.session or path.suffix.lower() != ".eprj3":
            raise BridgeError("客户端尚未探测或工程不符合要求")
        if path.parent.name != "copy" or path.parent.parent.parent.name != ".bomshift_work":
            raise BridgeError("只允许打开隔离副本")
        opened = self._command("open", "--path", path.as_posix(), "--headless", "true")
        if (not isinstance(opened, dict) or opened.get("headless") is not True
                or not opened.get("sessionId") or Path(opened.get("path") or "").resolve() != path):
            raise BridgeError("客户端返回的会话与副本路径不符")
        self.session = str(opened["sessionId"])
        try:
            # 空白窗口 ready 与工程树 ready 之间可能相隔数秒。
            time.sleep(5)
            for attempt in range(5):
                try:
                    raw = self._invoke("read", [])
                    break
                except BridgeError as exc:
                    if "project not ready" not in str(exc) or attempt == 4:
                        raise
                    time.sleep(4)
            export = Export.model_validate(raw)
            if prepare is not None:
                edits = prepare(export)
                if not edits or any(e["field"] not in {"MPN", "LCSC Part #", "Value"} for e in edits):
                    raise BridgeError("写回清单为空或含非白名单字段")
                written = self._invoke("apply", edits)
                expected = sorted([side, ref] for side in ("sch", "pcb")
                                  for ref in {e["designator"] for e in edits})
                if not isinstance(written, dict) or sorted(written.get("written", [])) != expected:
                    raise BridgeError("客户端写入回执不完整")
            return export
        finally:
            result = self._command("session", "close", "--session", self.session, "--destroy", "true")
            if result.get("status") != "closed" or str(result.get("sessionId")) != self.session:
                raise BridgeError("未能确认副本会话已关闭")
            self.session = None
