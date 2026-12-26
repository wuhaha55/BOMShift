"""The bundled mirror refresher must validate before it replaces anything."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import update_basic_db as updater  # noqa: E402

RAW = (b"lcsc,mfr,package,attributes,stock,datasheet,basic,preferred\n"
       b"C999,DEMO-1,0603,\"{}\",100,https://example.com/a.pdf,1,0\n"
       b"C998,DEMO-2,0805,\"{}\",50,https://example.com/b.pdf,0,1\n")


def _setup(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    csv_path, meta_path = data / "basic_ref_parts.csv", data / "basic_ref_meta.json"
    csv_path.write_bytes(b"old")
    meta_path.write_text(json.dumps(dict(
        source_url="https://example.github.io/parts.csv", last_modified="Sat, 26 Dec 2026 05:55:37 GMT",
        sha256="old", basic_count=0, preferred_count=0, notice="demo")), encoding="utf-8")
    monkeypatch.setattr(updater, "DATA", data)
    monkeypatch.setattr(updater, "CSV", csv_path)
    monkeypatch.setattr(updater, "META", meta_path)
    monkeypatch.setattr(updater, "fetch", lambda url, timeout=90: (RAW, "Sat, 26 Dec 2026 05:55:37 GMT"))
    return csv_path, meta_path


def test_dry_run_leaves_files_untouched(tmp_path, monkeypatch):
    csv_path, meta_path = _setup(tmp_path, monkeypatch)
    assert updater.main(["--dry-run"]) == 0
    assert csv_path.read_bytes() == b"old"
    assert json.loads(meta_path.read_text(encoding="utf-8"))["sha256"] == "old"


def test_update_replaces_and_validates(tmp_path, monkeypatch):
    csv_path, meta_path = _setup(tmp_path, monkeypatch)
    assert updater.main([]) == 0
    assert csv_path.read_bytes() == RAW
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["sha256"] == hashlib.sha256(RAW).hexdigest()
    assert (meta["basic_count"], meta["preferred_count"], meta["notice"]) == (1, 1, "demo")
    assert updater.main([]) == 0  # second run is a no-op


def test_check_flags_stale_mirror(tmp_path, monkeypatch):
    _, meta_path = _setup(tmp_path, monkeypatch)
    meta_path.write_text(json.dumps(dict(
        source_url="https://example.github.io/parts.csv",
        last_modified="Sat, 01 Nov 2026 00:00:00 GMT",
        sha256="old", basic_count=0, preferred_count=0)), encoding="utf-8")
    assert updater.main(["--check", "--max-age-days", "7"]) == 2
    assert updater.main(["--check", "--max-age-days", "9999"]) == 0
