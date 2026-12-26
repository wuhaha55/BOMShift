"""Common file diagnostics for CLI and in-memory uploads."""
import json
import re

from pydantic import ValidationError

from bomshift.normalize.units import UnitParseError


def diagnostic(exc, file=None, expected=None):
    message = str(exc)
    row = column = None
    if isinstance(exc, UnitParseError):
        row = exc.decision.source_line
        column = exc.decision.missing_fields[0]
        expected = f"可唯一解析的 {column}（请检查数值与单位）"
    elif isinstance(exc, ValidationError):
        issue = exc.errors(include_input=False, include_url=False)[0]
        column = ".".join(map(str, issue["loc"])) or None
        message = expected = issue["msg"]
    elif isinstance(exc, json.JSONDecodeError):
        row, column, expected = exc.lineno, exc.colno, "有效 JSON"
    elif match := re.search(r"第\s*(\d+)\s*行(?:\s+([\w.]+)[:：])?", message):
        row, column = int(match[1]), match[2]
        expected = message[match.end():].lstrip("：") or expected
    if column in {"DNP", "Populate", "Protected_Lock"}:
        expected = "0 或 1，DNP 与 Populate 不能冲突"
    elif column == "Quantity":
        expected = "装配数量为正整数，合并行数量与位号数一致"
    if isinstance(exc, OSError) and exc.filename:
        file = exc.filename
    return dict(error=message or expected or "输入无效", file=str(file) if file else None,
                row=row, column=column, expected=expected or message or "请检查输入")
