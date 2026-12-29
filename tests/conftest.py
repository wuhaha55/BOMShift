"""Shared fixtures. Quote isolation is opt-in for the offline fetch suites."""
from threading import Thread

import pytest

from bomshift.ingest import quote_fetch as qf
from bomshift.ui.server import Workbench


@pytest.fixture(scope="module")
def ui():
    with Workbench(0) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join(timeout=5)


@pytest.fixture
def client(tmp_path, monkeypatch):
    from test_mode_a import Client

    monkeypatch.setattr("bomshift.ingest.lceda_bridge.time.sleep", lambda _: None)
    return Client(tmp_path)


@pytest.fixture
def offline_quotes(tmp_path, monkeypatch):
    monkeypatch.setenv("BOMSHIFT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(qf.HttpGetter, "__call__", lambda *a: pytest.fail("network disabled"))
