from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from io import BytesIO
import json
from pathlib import Path

import pytest

from bomshift.agent import orchestrator
from bomshift.cli import main
from bomshift.ingest import basic_matcher as bm
from bomshift.report.analysis import Project
from test_v2_features import CASE1, LIST, ROOT, ready, request


def test_skill_and_prompts():
    handoff = (ROOT/"docs/ai_handoff_skill.md").read_text("utf8")
    skill = (ROOT/"skills/bomshift/SKILL.md").read_text("utf8")
    assert skill.strip() == handoff.split("```markdown\n")[1].split("```")[0].strip()
    for text in ("## 何时用", "## 工作流程", "## 硬规则", "## 输出模板", "不编造价格", "G01–G22",
                 "INSUFFICIENT_EVIDENCE", "as_of", "不写回原工程"):
        assert text in skill
    assert orchestrator.ROUTE in handoff and orchestrator.EXPLAIN in handoff


@pytest.fixture
def cache(tmp_path, monkeypatch):
    path = tmp_path/"cache.csv"
    path.write_bytes(b"old")
    path.with_suffix(".meta.json").write_bytes(b"old meta")
    raw = (bm.DATA/"basic_ref_parts.csv").read_bytes()

    def serve(content):
        class Fake:
            def open(self, url, timeout):
                if isinstance(content, Exception):
                    raise content
                response = BytesIO(content)
                response.headers = {"Last-Modified": bm.META["last_modified"]}
                return response
        monkeypatch.setattr(bm, "build_opener", lambda *_: Fake())

    serve(raw)
    return path, serve, raw


def unchanged(path):
    assert path.read_bytes() == b"old"
    assert path.with_suffix(".meta.json").read_bytes() == b"old meta"


def test_sync_success(cache, monkeypatch):
    path, _, raw = cache
    moves = []
    replace = Path.replace

    def track(src, dest):
        moves.append(dest)
        return replace(src, dest)

    monkeypatch.setattr(Path, "replace", track)
    bm._load(bm.DATA/"basic_ref_parts.csv", 0)
    result = bm.sync(out=path, sha256=bm.META["sha256"])
    assert path in moves and path.read_bytes() == raw and not bm._load.cache_info().currsize
    meta = json.loads(path.with_suffix(".meta.json").read_bytes())
    assert meta["sha256"] == result["sha256"] and meta["last_modified"] == bm.META["last_modified"]


@pytest.mark.parametrize("url", [
    "http://cdfer.github.io/a.csv", "https://evil.com/a.csv", "https://cdfer.github.io@evil.com/a.csv",
    "https://cdfer.github.io/a.csv?q=1", "https://user:secret@cdfer.github.io/a.csv",
    "https://cdfer.github.io:8443/a.csv", "https://cdfer.github.io/a.csv#test"])
def test_url(cache, url):
    path, _, _ = cache
    with pytest.raises(ValueError):
        bm.sync(url, path)
    unchanged(path)


def test_failed_refresh(cache, monkeypatch):
    path, serve, _ = cache
    with pytest.raises(ValueError):
        bm.sync(out=path, sha256="0"*64)
    unchanged(path)
    replace = Path.replace
    def fail_meta(src, dest):
        if dest == path.with_suffix(".meta.json"):
            raise OSError("metadata")
        return replace(src, dest)
    monkeypatch.setattr(Path, "replace", fail_meta)
    with pytest.raises(OSError):
        bm.sync(out=path)
    unchanged(path)
    for content in (OSError("HTTP"), b"wrong header"):
        serve(content)
        with pytest.raises((OSError, ValueError)):
            bm.sync(out=path)
        unchanged(path)


def test_status(tmp_path, monkeypatch):
    stamp = parsedate_to_datetime(bm.META["last_modified"])
    for days in (-1, 7, 8):
        info = bm.data_status(now=stamp + timedelta(days=days))["basic_db"]
        assert info["sha256_ok"] and info["age_days"] == max(days, 0) and info["stale"] == (days > 7)
    (tmp_path/"basic_ref_meta.json").write_text(json.dumps(bm.META), encoding="utf8")
    (tmp_path/"basic_ref_parts.csv").write_bytes(b"modified")
    monkeypatch.setattr(bm, "DATA", tmp_path)
    assert not bm.data_status()["basic_db"]["sha256_ok"]


def test_cli(capsys):
    assert main(["data-status", "--json", "--max-age-days", "9"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["basic_db"]["max_age_days"] == 9 and result["snapshots"][0]["source_type"] == "BASIC_REF_DB"
    with pytest.raises(SystemExit) as error:
        main(["data-status", "--json", "--max-age-days", "-1"])
    assert error.value.code and json.loads(capsys.readouterr().err)["error"]


def test_mcp(monkeypatch):
    project = Project(CASE1)
    server = ready(project)
    tools = {item["name"]: item for item in server.handle(LIST)["result"]["tools"]}
    calls = []
    monkeypatch.setattr(bm, "sync", lambda *args: calls.append(args) or {"count": 2})
    for name in ("data_status", "refresh_data"):
        tool = tools["bomshift_"+name]
        schema = tool["inputSchema"]
        assert not schema["properties"] and schema["additionalProperties"] is False
        assert "不得生成价格" in tool["description"] and "调用扫描前先看 data-status" in tool["description"]
        assert tool["annotations"] == dict(readOnlyHint=name == "data_status", openWorldHint=name == "refresh_data")
        for arg in ("url", "quote", "path"):
            assert server.handle(request(name, {arg: "x"}))["error"]["code"] == -32602
    status = server.handle(request("data_status", {}))["result"]["structuredContent"]
    snap = project.gates.catalog
    assert dict(source_type=snap.source_type, as_of=snap.captured_at.isoformat()) in status["snapshots"]
    assert not server.handle(request("refresh_data", {}))["result"]["isError"]
    assert calls == [(bm.META["source_url"], bm.CACHE)]
    def fail(*args):
        raise OSError("offline")
    monkeypatch.setattr(bm, "sync", fail)
    result = server.handle(request("refresh_data", {}))["result"]
    assert result["isError"] and "刷新失败" in result["structuredContent"]["error"]
