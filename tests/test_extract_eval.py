import json
from collections import Counter
from pathlib import Path

import pytest

from bomshift.ingest.datasheet_extract import FIELDS

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "evals/extract"


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def test_manuals():
    parts = read(DIR / "manifest.json")["parts"]
    assert len(parts) == len({p["lcsc"] for p in parts}) == 10
    assert Counter(p["category"] for p in parts) == dict.fromkeys(FIELDS, 2)
    assert all(p["path"] == f"out/datasheets/{p['lcsc']}.pdf" for p in parts)
    assert not list((ROOT / "evals").rglob("*.pdf"))
    hashes = {p["lcsc"]: p["sha256"] for p in parts}
    assert hashes["C4109"] == hashes["C11702"]
    assert len(set(hashes.values())) == 9


def test_empty_template():
    truth = read(DIR / "truth_template.json")
    parts = read(DIR / "manifest.json")["parts"]
    assert truth.keys() == {p["lcsc"] for p in parts}
    for part in parts:
        row = truth[part["lcsc"]]
        assert row["human_verified"] is False
        assert row["fields"] == dict.fromkeys(FIELDS[part["category"]])
        assert "待人工对照 PDF 原文填写" in row["notes"]
        if part["category"] == "resistor":
            assert "按本器件 MPN 核对" in row["notes"]


def run(tmp_path, *args):
    from evals.extract.run_eval import main

    output, doc = tmp_path / "report.json", tmp_path / "report.md"
    main([*map(str, args), "--out-json", str(output), "--out-md", str(doc)])
    return read(output), doc.read_text(encoding="utf8")


def test_synthetic_scores(tmp_path):
    part = dict(lcsc="C1", category="resistor", mpn="TEST", pages=1, text_chars=20, sha256="a" * 64)
    manifest, truth = tmp_path / "parts.json", tmp_path / "truth.json"
    manifest.write_text(json.dumps({"parts": [part]}))
    fields = dict.fromkeys(FIELDS["resistor"])
    fields.update(value_base="10", temp_min_c="-20", temp_max_c="80", tempco_ppm="50")
    truth.write_text(json.dumps({"C1": dict(human_verified=True, fields=fields)}))
    assert run(tmp_path, "--manifest", manifest, "--truth", truth, "--drafts-dir", tmp_path)[0]["status"] == "PENDING_REAL_RUN"
    draft = dict(value_base=dict(value="10.0", verified=True), temp_min_c=dict(value="-10", verified=True),
                 temp_max_c=dict(value="80", verified=False), voltage_rating_v=dict(value="25", verified=True))
    (tmp_path / "C1.json").write_text(json.dumps(dict(lcsc="C1", fields=draft)))
    report, _ = run(tmp_path, "--manifest", manifest, "--truth", truth, "--drafts-dir", tmp_path)
    assert report["metrics"] == dict(anchor_pass_rate=3/4, field_accuracy=3/7, false_fills=2, recall=1/4)


@pytest.mark.parametrize("with_draft", [False, True])
def test_pending(tmp_path, with_draft):
    (tmp_path / "C4109.json").write_text("invalid draft must not be read")
    report, md = run(tmp_path, *(["--drafts-dir", tmp_path] if with_draft else []))
    assert report["status"] == "PENDING_REAL_RUN"
    assert all(value is None for value in report["metrics"].values())
    assert "10 个器件 / 9 份独立 PDF" in report["scope"]
    rows = [line for line in md.splitlines() if line.startswith("| C")]
    assert len(rows) == 10 and all(line.count("待实跑") == 5 for line in rows)
    assert "%" not in md
