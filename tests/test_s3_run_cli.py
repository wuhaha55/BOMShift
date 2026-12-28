"""S3 两份 CSV。真实料号，价格和板级证据仅为合成测试输入。"""
import base64
import csv
from datetime import datetime
import json
from pathlib import Path

import pytest

from bomshift.cli import main
from bomshift.ingest.basic_matcher import DATA
from bomshift.ui.custom import custom_analyze

DEMO = Path(__file__).parents[1] / "examples/real_stm32_scan"


def inputs(folder):
    bom, quote = folder/"bom.csv", folder/"quotes.csv"
    bom.write_text("Designator,Value,Footprint,DNP,LCSC,候选料号,orientation_verified,bottom_copper_verified,high_capacitance\n"
                   "C1,100nF,0805,0,C49678,C28233,1,1,0\n"
                   "C2,100nF,0805,0,C28233,C49678,1,1,0\n"
                   "C3,100nF,0805,0,C49678,C28233,1,1,1\n", encoding="utf8")
    with (DATA/"basic_ref_parts.csv").open(encoding="utf-8-sig") as stream:
        rows = {"C"+r["lcsc"]: r for r in csv.DictReader(stream)}
    with quote.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("LCSC MPN Brand Price Currency Stock MOQ MPQ Library Lifecycle captured_at source_type "
                         "pad_length_mm pad_width_mm pad_pitch_mm tape_length_mm tape_rotation_deg temp_min_c temp_max_c").split())
        for code, price in (("C49678", "0.20"), ("C28233", "0.10")):
            row = rows[code]
            writer.writerow([code, row["mfr"], row["manufacturer"], price, "CNY", 50000, 1, 1, "basic",
                             "ACTIVE", "2026-12-26T12:00:00Z", "DEMO_SYNTHETIC", "0.9", "1", "1.6", 200, 0, -55, 85])
    return bom, quote


@pytest.mark.parametrize("mode", ["both", "single", "directory", "legacy", "legacy_part", "draft", "ordinary",
                                  "mpn", "manufacturer", "temp_max_c"])
def test_run_specs(tmp_path, monkeypatch, mode, capsys):
    from bomshift.ingest.price_provider import FileSnapshotProvider
    from bomshift.schemas import CatalogPart

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, tzinfo=tz)
    monkeypatch.setattr("bomshift.report.analysis.datetime", Clock)
    bom, quote = inputs(tmp_path)
    snap = FileSnapshotProvider(quote).snapshot()
    folder = tmp_path/"specs"
    folder.mkdir()
    parts = []
    for row in snap.parts:
        part = CatalogPart(lcsc=row.lcsc, manufacturer=row.manufacturer, mpn=row.mpn, category="mlcc_cap",
                           footprint="0805", specs=row.specs, param_confidence="DATASHEET_AI_ACCEPTED")
        parts.append(part)
        path = folder/f"{row.lcsc}.json"
        path.write_text(part.model_dump_json(), encoding="utf8")
    if mode in ("both", "single"):
        lines = quote.read_text("utf8").splitlines(keepends=True)
        for i in range(1 if mode == "both" else 2, len(lines)):
            lines[i] = lines[i].replace("200,0,-55,85", "200,0,,")
        quote.write_text("".join(lines), encoding="utf8")
    data = json.loads(path.read_bytes())
    if mode == "draft":
        data = {"schema": "bomshift.datasheet_draft.v1"}
    elif mode == "ordinary":
        data["param_confidence"] = "MANUAL"
    elif mode in ("mpn", "manufacturer"):
        data[mode] = "Different"
    elif mode == "temp_max_c":
        data["specs"][mode] = 105
    path.write_text(json.dumps(data), encoding="utf8")
    out = tmp_path/"out"
    args = ["run", "--bom", str(bom), "--out", str(out), "--boards", "100"]
    if mode == "legacy_part":
        args += ["--quote", str(path)]
    elif mode == "legacy":
        path.write_text(snap.model_copy(update={"parts": tuple(parts)}).model_dump_json(), encoding="utf8")
        args += ["--quote", str(path)]
    else:
        args += ["--specs", str(path if mode == "single" else folder)]
        if mode != "directory":
            args += ["--quote", str(quote)]
    if mode in ("draft", "ordinary", "mpn", "manufacturer", "temp_max_c"):
        with pytest.raises(SystemExit):
            main(args)
        assert json.loads(capsys.readouterr().err)["error"]
        return
    assert main(args) == 0
    batch = json.loads((out/"report.json").read_bytes())["batches"][0]
    if mode in ("directory", "legacy", "legacy_part"):
        assert batch["savings_cny"] is None
    else:
        assert batch["recommended_plan"] == {"C1": "C28233"} and batch["savings_cny"] == "10.00"


@pytest.fixture
def priced(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, tzinfo=tz)

    for module in ("report.analysis", "ui.custom"):
        monkeypatch.setattr(f"bomshift.{module}.datetime", Clock)
    bom, quote = inputs(tmp_path)
    out = tmp_path/"result"
    assert main(["run", "--bom", str(bom), "--quote", str(quote), "--boards", "100", "--out", str(out)]) == 0
    return out, quote, json.loads((out/"report.json").read_bytes())["batches"][0]


def test_priced_run(priced):
    out, _, batch = priced
    for name in ("scan/scan.csv", "scan/catalog.json", "report.html", "report.md", "report.json", "optimized_bom.csv"):
        assert (out/name).stat().st_size
    assert batch["recommended_plan"] == {"C1": "C28233"} and batch["savings_cny"] == "10.00"
    decisions = {d["designator"]: d for d in batch["decisions"]["用户候选"]}
    assert "G01" in decisions["C2"]["rejected_gates"]
    assert decisions["C3"]["verdict"] == "INSUFFICIENT_EVIDENCE"


def test_web_parity(priced):
    out, quote, batch = priced

    def upload(path):
        return dict(format="csv", base64=base64.b64encode(path.read_bytes()).decode())

    web = custom_analyze(dict(boards=100, mode="economic", scope="subset", bom=upload(out/"scan/scan.csv"),
                              catalog=json.loads((out/"scan/catalog.json").read_bytes()), quote=upload(quote)))["result"]
    assert web["recommended_plan"] == batch["recommended_plan"] != {}
    assert web["savings_cny"] == batch["savings_cny"]
    assert web["optimized_csv"].encode() == (out/"optimized_bom.csv").read_bytes()


def test_no_quote(tmp_path, capsys):
    assert main(["run", "--bom", str(DEMO/"bom.csv"), "--out", str(tmp_path), "--json",
                 "--market", "shortage", "--eval-date", "2026-12-27",
                 "--notices", str(DEMO/"market_notices_demo.json")]) == 0
    result = json.loads(capsys.readouterr().out)
    assert all(Path(result[key]).exists() for key in ("report", "optimized_bom", "scan_csv", "catalog_json"))
    assert result["scan_summary"]["replaceable_unique_parts"] == 4
    assert not result["recommended_plan"] and result["savings_cny"] is None
    assert result["status"] == "INSUFFICIENT_EVIDENCE"
    assert "Applied_LCSC" not in Path(result["scan_csv"]).read_text("utf-8-sig")
    health = json.loads((tmp_path/"scan/scan.json").read_bytes())["supply_health"]
    assert health["scenario"] == "shortage" and health["matched_notices"] and health["age_days"] == 1
    batch = json.loads((tmp_path/"report.json").read_bytes())["batches"][0]
    ds = batch["decisions"]["用户候选"]
    assert len(ds) == 4 and all("candidate.stock" in d["missing_fields"] for d in ds)


def test_run_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as err:
        main(["run", "--bom", str(DEMO/"bom.csv"), "--out", str(tmp_path), "--json", "--boards", "0"])
    output = capsys.readouterr()
    assert err.value.code and not output.out
    problem = json.loads(output.err)
    assert set(problem) == {"error", "file", "row", "column", "expected"}
    assert problem["file"] == str(DEMO/"bom.csv")
