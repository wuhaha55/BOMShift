"""V2 展示与导出必须保留确定性内核的判定和金额。"""
from hashlib import sha256
import json
from pathlib import Path

import pytest

from bomshift.cli import main
from bomshift.report.analysis import Project
from bomshift.report.renderer import export, render, verify_amounts

ROOT = Path(__file__).resolve().parents[1]
CASE1 = ROOT / "examples/case1_passives_reversal/bom.csv"


def test_split_curve_cli_roundtrip(tmp_path):
    assert main(["analyze", "--bom", str(CASE1), "--split-curves", "--out", str(tmp_path)]) == 0
    data = json.loads((tmp_path / "report.json").read_bytes())
    frontier = data["frontier"]
    detail = frontier.pop("detail")
    assert "curves_cny" not in frontier and "events" not in frontier
    raw = (tmp_path / "curves.json").read_bytes()
    assert detail == {"file": "curves.json", "sha256": sha256(raw).hexdigest()}
    frontier.update(json.loads(raw))
    assert data == Project(CASE1).analyze()


def test_report_visual_integrity():
    data = Project(ROOT / "examples/case3_cross_pkg_writeback/bom.csv").analyze()
    md, html = render(data)
    assert '<div class="kpis">' in html and "L3 ECO" in html
    assert '<figure class="costs">' in html and '<rect x="' in html
    assert '<span class="badge">人工复核</span>' in html
    verify_amounts(data, md, html)
    with pytest.raises(ValueError, match="金额"):
        verify_amounts(data, md, html + "<b>¥0.00</b>")


def test_report_stale_and_traps():
    data = Project(ROOT / "examples/case2_trap_rejection/bom.csv").analyze()
    md, html = render(data | {"status": "STALE_SNAPSHOT"})
    assert '<div class="notice stale">' in html
    for verdict in ("通过", "拒绝", "缺证"):
        assert f'<span class="badge">{verdict}</span>' in html
    verify_amounts(data, md, html)


def test_split_without_curve(tmp_path):
    data = Project(ROOT / "examples/field_board/bom.csv").analyze()
    export(data, tmp_path, split_curves=True)
    assert not (tmp_path / "curves.json").exists()
    assert json.loads((tmp_path / "report.json").read_bytes()) == data
