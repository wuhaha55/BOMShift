"""Offline PDF + OpenAI-compatible recorded responses."""
import hashlib
import json
from unittest.mock import MagicMock

import pytest

from bomshift.cli import main
from bomshift.schemas import CatalogPart, CatalogSnapshot


def pdf(path, text):
    writer = pytest.importorskip("pypdf").PdfWriter()
    from pypdf.generic import DecodedStreamObject, NameObject, DictionaryObject
    page = writer.add_blank_page(width=500, height=200)
    if text:
        font = DictionaryObject({NameObject(k): NameObject(v) for k, v in
                                 [("/Type", "/Font"), ("/Subtype", "/Type1"), ("/BaseFont", "/Helvetica")]})
        page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 10 100 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = stream
    writer.write(path)


@pytest.fixture
def local(tmp_path, monkeypatch):
    for name, value in dict(BASE_URL="https://example.invalid/v1", MODEL="mock", API_KEY="offline").items():
        monkeypatch.setenv("OPENAI_" + name, value)
    http = MagicMock()
    monkeypatch.setattr("http.client.HTTPSConnection", http)
    conn = http.return_value
    conn.getresponse.return_value.status = 200
    path, out = tmp_path/"input.pdf", tmp_path/"draft.json"
    pdf(path, "10kOhm 100mW 100nF X7R 4.7uH 50V 2.1V 0V")
    args = ["extract-part", "--datasheet", str(path), "--out", str(out), "--part", "C25804"]

    def run(*answers, cat="resistor", code="C25804", extra=()):
        conn.getresponse.return_value.read.side_effect = [
            json.dumps({"choices": [{"message": {"content": a if isinstance(a, str) else
                        json.dumps({"fields": a})}}]}).encode() for a in answers]
        assert main(args[:-1] + [code, "--category", cat, *extra]) == 0
        request = json.loads(conn.request.call_args.args[2])
        assert request["temperature"] == 0 and request["response_format"]["type"] == "json_object"
        return json.loads(out.read_bytes())
    return run, conn, path, out


def field(value="10000", unit="Ω", quote="10kOhm", page=1):
    return dict(value=value, unit=unit, page=page, quote=quote)


@pytest.mark.parametrize("medium", ["X7R", "X7S"])
def test_quote_selects_family_row_and_signed_lifecycle(local, monkeypatch, tmp_path, medium):
    from bomshift.cli import _merge_specs
    from bomshift.ingest.catalog_importer import import_catalog
    from bomshift.ingest.price_provider import overlay_prices

    run, conn, _, draft = local
    quote = tmp_path/"prices.csv"
    quote.write_text("LCSC,MPN,Brand,Category,Package,Price,规格参数,生命周期,captured_at\n"
                     "C990001001,0603B104K500NT,FH,mlcc_cap,0603,1,容值=100nF; 温度系数=X7R,UNKNOWN,"
                     "2026-12-25T00:00:00Z\n", encoding="utf8")
    header, row = "工作温度范围 Operation Temperature Range", f"{medium} 25°C ±15% -55℃～125℃"
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: [header + "\n" + row])
    result = run({key: dict(field(value, "℃", row), header=header)
                  for key, value in (("temp_min_c", "-55"), ("temp_max_c", "125"))},
                 cat="mlcc_cap", code="C990001001", extra=["--quote", str(quote)])
    content = json.loads(conn.request.call_args.args[2])["messages"][-1]["content"]
    assert "目录介质 X7R" in content and not result["conflicts"]
    if medium != "X7R":
        assert {r["field"] for r in result["rejected"]} == {"temp_min_c", "temp_max_c"}
        assert not any(result["fields"].values())
        return
    assert not result["rejected"]
    signed = tmp_path/"signed.json"
    args = ["accept-part", "--yes", "--draft", str(draft), "--out", str(signed), "--eol-status", "ACTIVE"]
    with pytest.raises(SystemExit):
        main(args)
    assert main(args + ["--eol-source", "productCycle=normal"]) == 0
    prices = import_catalog(quote)
    base = _merge_specs(prices.model_copy(update={"parts": ()}), signed)
    part, = overlay_prices(base, prices).parts
    assert part.eol_status == "ACTIVE" and part.eol_source == "productCycle=normal"
    assert result["source_sha256"] in part.datasheet_ref
    assert (part.specs.temp_min_c, part.specs.temp_max_c) == (-55, 125)
    assert part.pin_count == 2 and part.pin_map == {"1": "PASSIVE", "2": "PASSIVE"}
    other = prices.parts[0].model_copy(update={"eol_status": "EOL"})
    with pytest.raises(ValueError, match="eol_status"):
        overlay_prices(base, prices.model_copy(update={"parts": (other,)}))


SERIES = "PARAMETER SYMBOL UNIT SS32 SS33 SS34 SS35 SS36 SS38 SS310 SS315 SS320"
VOLTAGES = "Maximum Repetitive Peak Reverse Voltage VRRM V 20 30 40 50 60 80 100 150 200"
CURRENT = "Maximum Average Forward Rectified Current @ 60Hz sinewave, Resistance load,TL (Fig.1) IF(AV) A 3.0"
STORAGE = "Storage temperature Tstg ℃ -55 ~ +150"
LIMITS = "最小值 Min. 代表值 Typ. 最大值 Max. 单位 Unit"
VF = "正向电压 Forward Voltage VF 1.8 2.4 V IF = 20mA"


def test_v3_series_and_signoff(local, monkeypatch, tmp_path):
    from bomshift.ingest.datasheet_extract import accept_draft
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages",
                        lambda _: ["\n".join([SERIES, VOLTAGES, CURRENT, STORAGE])])
    draft = local[0]({
        "voltage_rating_v": dict(field("30", "V", VOLTAGES), header=SERIES),
        "current_rating_a": dict(field("3.0", "A", CURRENT), header=SERIES),
        "temp_min_c": field("-55", "℃", STORAGE),
        "temp_max_c": field("150", "℃", STORAGE),
    }, cat="diode", code="C28646294", extra=["--mpn", "SS33"])
    assert draft["rejected"] == []
    assert draft["prompt_version"] == "ds-extract-v5"
    for key in ("voltage_rating_v", "current_rating_a"):
        assert draft["fields"][key]["evidence"] == "MODEL_COLUMN"
        assert draft["fields"][key]["header"] == SERIES
    part = accept_draft(local[3], tmp_path/"signed.json", approved=True)
    assert (part.specs.voltage_rating_v, part.specs.current_rating_a) == (30, 3)
    assert (part.specs.temp_min_c, part.specs.temp_max_c) == (-55, 150)


@pytest.mark.parametrize("header,row,value,reason", [
    (SERIES, VOLTAGES, "40", "VALUE_NOT_IN_QUOTE"),
    (None, SERIES + " " + VOLTAGES, "40", "VALUE_NOT_IN_QUOTE"),
    (SERIES, "VRRM V 20 30", "30", "AMBIGUOUS_QUOTE"),
    (SERIES.replace("SS33 ", "SS330 "), CURRENT, "3", "AMBIGUOUS_QUOTE"),
    (None, "SS33 20V 30V", "30", None),
])
def test_v3_columns(header, row, value, reason):
    from bomshift.ingest.datasheet_extract import validate, FIELDS
    key, unit = ("current_rating_a", "A") if row == CURRENT else ("voltage_rating_v", "V")
    entry = dict(field(value, unit, row), header=header)
    assert validate(key, entry, FIELDS["diode"], [(header or "") + " " + row], "SS33") == reason


@pytest.mark.parametrize("value", ["1.8", "2.4"])
def test_v4_limits(local, monkeypatch, value):
    temp = "Operating Temperature Range Topr -40°C  ~  + 85°C"
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages",
                        lambda _: ["", "", "\n".join([LIMITS, VF, temp])])
    draft = local[0]({"forward_voltage_v": dict(field(value, "V", VF, 3), header=LIMITS),
                      "temp_min_c": field("-40", "℃", temp, 3),
                      "temp_max_c": field("85", "℃", temp, 3)},
                     cat="led", code="C2286", extra=["--mpn", "KT-0603R"])
    if value == "2.4":
        assert draft["rejected"] == []
        assert draft["fields"]["forward_voltage_v"]["evidence"] == "RANGE_TABLE"
    else:
        assert draft["fields"]["forward_voltage_v"] is None
        assert draft["rejected"] == [dict(field="forward_voltage_v", reason="VALUE_NOT_IN_QUOTE")]


@pytest.mark.parametrize("header,row", [
    (LIMITS, "Forward Voltage VF 2.6 3.1 V IF = 5mA"),
    ("Min Typ Max", "VF 2.6 3.1 3.5 V"),
    ("Min / Typ", "VF 2.6V 3.1V"),
    ("典型值 最小值 最大值", "VF 3.1 2.6 3.5 V"),
    (None, "VF Min 2.6 V Typ 3.1 V Max 3.5 V"),
    (None, "VF Min 2.6 Typ 3.1 Max 3.5 V"),
    ("Min Typ Max", "VF -- 3.1 3.5 V"),
])
def test_v4_typ_column(header, row):
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    pages = [(header or "") + " " + row]
    for value in ("2.6", "3.1", "3.5"):
        entry = dict(field(value, "V", row), header=header)
        meta = {}
        reason = validate("forward_voltage_v", entry, FIELDS["led"], pages, "KT-0603W", metadata=meta)
        if value == "3.1":
            assert reason is None and meta["evidence"] == "RANGE_TABLE"
        else:
            assert reason == "VALUE_NOT_IN_QUOTE"


@pytest.mark.parametrize("header,row", [
    ("Min Max", "VF 2.6 3.5 V"),
    ("Min Typ Max", "VF 2.6 -- 3.5 V"),
    ("Min Typ", "VF 2.6 3.1 3.5 V"),
    ("Min Typ Max", "VF 2.6 V"),
])
def test_v4_ambiguous_limits(header, row):
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    entry = dict(field("2.6", "V", row), header=header)
    assert validate("forward_voltage_v", entry, FIELDS["led"], [header+" "+row]) == "AMBIGUOUS_QUOTE"


@pytest.mark.parametrize("header,row,value,unit,key,reason", [
    ("Type Power Rating", "0402 1/16W", "0.0625", "W", "power_rating_w", None),
    ("0402", "Power Rating 1/16 W", "0.0625", "W", "power_rating_w", None),
    ("Type Power Rating", "0603 1/16W", "0.0625", "W", "power_rating_w", "AMBIGUOUS_QUOTE"),
    ("Max. Working Voltage Max. Overload Voltage", "0402 50V 100V", "50", "V", "voltage_rating_v", None),
    ("Max. Working Voltage Max. Overload Voltage", "0402 50V 100V", "100", "V", "voltage_rating_v", "VALUE_NOT_IN_QUOTE"),
    ("Type", "0402 50V 100V", "50", "V", "voltage_rating_v", "AMBIGUOUS_QUOTE"),
    ("Type", "0402 50 100V", "100", "V", "voltage_rating_v", "AMBIGUOUS_QUOTE"),
    ("Resistance Range", "0402 1/16W 1Ω-10MΩ", "1", "Ω", "value_base", "AMBIGUOUS_QUOTE"),
    ("Dimensions", "0402 50", "50", "V", "voltage_rating_v", "AMBIGUOUS_QUOTE"),
    ("Type", "0402 50V 100V 100V <50mΩ 1A 2A -55℃~155℃", "-55", "℃", "temp_min_c", None),
    ("0402:", ">10Ω: ±100PPM/℃", "100", "ppm/℃", "tempco_ppm", None),
])
def test_v4_package_rating(header, row, value, unit, key, reason):
    from bomshift.ingest.datasheet_extract import FIELDS, normalize, validate
    pages = [normalize(header+" "+row+" 0805 1/16W 50V ±100PPM/℃")]
    entry = dict(field(value, unit, row), header=header)
    assert validate(key, entry, FIELDS["resistor"], pages, "0402WGF2001TCE") == reason


@pytest.mark.parametrize("header,row", [
    ("Ordering", "0402 1/16W"), ("Part Numbering", "0402WGF2001TCE 1/16W"),
    ("0402", "7th code 1/16W"), ("0402", "D=±0.5% F=±1% 1/16W"),
])
def test_v4_ordering_wins_over_model(header, row):
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    entry = dict(field("0.0625", "W", row), header=header)
    assert validate("power_rating_w", entry, FIELDS["resistor"], [header+" "+row],
                    "0402WGF2001TCE") == "AMBIGUOUS_QUOTE"


@pytest.mark.parametrize("mpn,row,key,value,unit", [
    ("CL05B104KO5NNNC", "CL05 X7R 16V", "voltage_rating_v", "16", "V"),
    ("0402B102K500NT", "X7R 25°C ±15% -55℃～125℃", "temp_min_c", "-55", "℃"),
    ("CMI201209U2R2KT", "CMI201209U 2.2μH", "value_base", "0.0000022", "H"),
    ("MLF2012C101KT000", "MLF2012 100μH", "value_base", "0.0001", "H"),
])
def test_v4_series_rows(mpn, row, key, value, unit):
    from bomshift.ingest.datasheet_extract import FIELDS, normalize, validate
    cat = "inductor" if unit == "H" else "mlcc_cap"
    assert validate(key, field(value, unit, row), FIELDS[cat], [normalize(row+" "+row)], mpn) is None


def test_v4_clipped_ordering():
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    entry = field("0.0625", "W", "0402 1/16W")
    assert validate("power_rating_w", entry, FIELDS["resistor"], ["Ordering: 0402 1/16W"],
                    "0402WGF2001TCE") == "AMBIGUOUS_QUOTE"
    entry["header"] = "0402:"
    assert validate("power_rating_w", entry | {"quote": "1/16W"}, FIELDS["resistor"],
                    ["0402: 1/32W 0603: 1/16W"], "0402WGF2001TCE") == "AMBIGUOUS_QUOTE"


def test_v4_column_major_product_lineup():
    from bomshift.ingest.datasheet_extract import FIELDS, _page_text, normalize, validate
    header = "Part Number (mm) Capacitance Voltage Tolerance Max.(mm) (Vdc)"
    models = [f"CL05B10{i}KO5NNN" for i in range(5)]
    rows = [f"{i}   {model}   100ʇ  16  \x0110%   0.55" for i, model in enumerate(models)]
    page = MagicMock()
    page.extract_text.side_effect = ["Rated Voltage\n" + "\n".join(models), "\n".join([header, *rows])]
    source = normalize(_page_text(page))
    row = "4 CL05B104KO5NNN 100ʇ 16 10% 0.55"
    for key, value, unit, reason in [
        ("voltage_rating_v", "16", "V", None), ("tolerance_pct", "10", "%", None),
        ("tolerance_pct", "16", "%", "VALUE_NOT_IN_QUOTE"),
    ]:
        entry = dict(field(value, unit, row), header=header)
        assert validate(key, entry, FIELDS["mlcc_cap"], [source], "CL05B104KO5NNNC") == reason


def test_v4_inductor_trailing_model():
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    row = "100 ±10%±20% 25 45 1 0.1 7 12 3.10 2.50 2 1.25 MLF2012C101 ɗ T000"
    pages = ["(μH) min. typ. (MHz) (mA) " + row]
    entry = dict(field("0.0001", "H", row), header="(μH)")
    assert validate("value_base", entry, FIELDS["inductor"], pages, "MLF2012C101KT000") is None
    entry["value"] = "0.000025"
    assert validate("value_base", entry, FIELDS["inductor"], pages, "MLF2012C101KT000") == "VALUE_NOT_IN_QUOTE"


def test_v4_inductor_units_and_column_alignment():
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    header = "Tolerance (%) Inductance (μH) Q (min) RDC (Ω)max Test (MHz) Test (mV) SRF (MHz) Rated current (mA)"
    row = "CMI201209U2R2KT ±10 2.2 35 0.60 10 50 50 40"
    for key, value, unit, reason in [
        ("value_base", "0.0000022", "H", None), ("dcr_ohm", "0.60", "Ω", None),
        ("current_rating_a", "0.04", "A", None), ("current_rating_a", "0.05", "A", "VALUE_NOT_IN_QUOTE"),
    ]:
        entry = dict(field(value, unit, row), header=header)
        assert validate(key, entry, FIELDS["inductor"], [header+" "+row], "CMI201209U2R2KT") == reason
        assert validate(key, entry, FIELDS["inductor"], [header+" "+row], "CMI201209U2R7KT") == "AMBIGUOUS_QUOTE"


@pytest.mark.parametrize("row,quote", [
    ("2.3 7th code: Tolerance. E.g.: D=±0.5% F=±1% G=±2% J=±5%", None),
    ("7th code: F=±1%", "±1%"),
    ("Ordering Information F=±1%", None),
    ("Part Numbering Tolerance 1%", None),
    ("A ±1% B ±1%", "±1%"),
    ("Tolerance ±1% ±2%", None),
])
def test_v3_c4109(local, monkeypatch, row, quote):
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: ["", row])
    draft = local[0]({"tolerance_pct": field("1", "%", quote or row, 2)},
                     code="C4109", extra=["--mpn", "0402WGF2001TCE"])
    assert draft["fields"]["tolerance_pct"] is None
    assert draft["rejected"] == [dict(field="tolerance_pct", reason="AMBIGUOUS_QUOTE")]


@pytest.mark.parametrize("header,page,block", [
    ("Min", "2V Min", "2V Min"), ("Min", "Min 2V", "2V"), ("Min", "2V", "Min 2V"),
    (42, "2V", "2V"), (" ", "2V", "2V"), ("x"*201, "x"*201+" 2V", "x"*201+" 2V"),
])
def test_v3_header_anchor(header, page, block):
    from bomshift.ingest.datasheet_extract import validate, FIELDS
    entry = dict(field("2", "V", "2V"), header=header)
    assert validate("forward_voltage_v", entry, FIELDS["led"], [page], block={1: block}) == "ANCHOR_NOT_FOUND"


@pytest.mark.parametrize("row,value,reason", [
    ("-55 to +150 ℃", "150", None),
    ("-55 至 +150 ℃", "-55", "VALUE_NOT_IN_QUOTE"),
    ("+150 ℃ ~ -55 ℃", "150", "AMBIGUOUS_QUOTE"),
])
def test_v3_temperature_endpoints(row, value, reason):
    from bomshift.ingest.datasheet_extract import validate, normalize, FIELDS
    entry = dict(field(value, "℃", row), header=SERIES)
    assert validate("temp_max_c", entry, FIELDS["diode"], [normalize(SERIES+" "+row)], "SS33") == reason


def test_v3_missing_limits_header():
    from bomshift.ingest.datasheet_extract import validate, FIELDS
    entry = field("2.4", "V", VF)
    assert validate("forward_voltage_v", entry, FIELDS["led"], [VF], "KT-0603R") == "AMBIGUOUS_QUOTE"


@pytest.mark.parametrize("cat,key,entry", [
    ("resistor", "value_base", field()),
    ("resistor", "power_rating_w", field("0.1", "W", "100mW")),
    ("mlcc_cap", "value_base", field("1e-7", "F", "100nF")),
    ("mlcc_cap", "dielectric", field("X7R", "", "X7R")),
    ("inductor", "value_base", field("0.0000047", "H", "4.7uH")),
    ("diode", "voltage_rating_v", field("50", "V", "50V")),
    ("led", "forward_voltage_v", field("2.1", "V", "2.1V")),
])
def test_valid(local, cat, key, entry):
    run, _, path, _ = local
    draft = run({key: entry}, cat=cat, code="C990001001", extra=["--mpn", "TEST"])
    assert draft["fields"][key] == dict(entry, verified=True)
    assert draft["source_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert draft["param_confidence"] == "DATASHEET_AI_DRAFT"


@pytest.mark.parametrize("entry,reason", [
    (field(quote="fabricated"), "ANCHOR_NOT_FOUND"), (field(page=2), "ANCHOR_NOT_FOUND"),
    (field(quote="10kOhm" + " "*200), "ANCHOR_NOT_FOUND"), (field("10"), "VALUE_NOT_IN_QUOTE"),
    (field(unit="F"), "UNIT_INVALID"), (field("-10000"), "OUT_OF_RANGE"),
])
def test_reject(local, entry, reason):
    draft = local[0]({"value_base": entry})
    assert draft["fields"]["value_base"] is None
    assert draft["rejected"] == [{"field": "value_base", "reason": reason}]


def test_conflict(local):
    draft = local[0]({"voltage_rating_v": field("50", "V", "50V")}, extra=["--mpn", "OTHER"])
    assert {"mpn", "voltage_rating_v"} <= {c["field"] for c in draft["conflicts"] if c["reason"] == "CONFLICT"}


def test_retry(local):
    run, conn, _, _ = local
    assert run("bad", {"value_base": field()})["fields"]["value_base"]["verified"]
    assert conn.request.call_count == 2


@pytest.mark.parametrize("problem", ["NO_TEXT_LAYER", "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL", "JSON"])
def test_failure(local, problem, monkeypatch, capsys):
    run, conn, path, out = local
    if problem.startswith("OPENAI"):
        monkeypatch.delenv(problem)
    elif problem == "NO_TEXT_LAYER":
        pdf(path, "")
    with pytest.raises(SystemExit) as e:
        run("bad", "{")
    assert e.value.code and problem in json.loads(capsys.readouterr().err)["error"]
    assert not out.exists() and conn.request.call_count == (2 if problem == "JSON" else 0)


def test_accept(local, tmp_path, monkeypatch):
    run, _, _, path = local
    draft = run({"value_base": field()})
    target = tmp_path/"part.json"
    args = ["accept-part", "--draft", str(path), "--out", str(target)]
    monkeypatch.setattr("builtins.input", lambda *a: "n")
    with pytest.raises(SystemExit):
        main(args)
    assert not target.exists()
    for change in ("digest", "verified"):
        bad = json.loads(json.dumps(draft))
        if change == "verified":
            bad["fields"]["value_base"]["verified"] = False
            from bomshift.ingest.datasheet_extract import draft_digest
            bad["draft_sha256"] = draft_digest(bad)
        else:
            bad["draft_sha256"] = "0"*64
        path.write_text(json.dumps(bad), encoding="utf8")
        with pytest.raises(SystemExit):
            main(args + ["--yes"])
        assert not target.exists()
    path.write_text(json.dumps(draft), encoding="utf8")
    assert main(args + ["--yes"]) == 0
    with pytest.raises(SystemExit):
        main(args + ["--yes"])
    part = CatalogPart.model_validate_json(target.read_bytes())
    assert part.param_confidence == "DATASHEET_AI_ACCEPTED" and part.specs.value_base == 10000
    assert all(getattr(part, k) is None for k in ("stock", "moq", "mpq", "price_tiers", "eol_status"))
    print(draft["model"], draft["fields"]["value_base"], part.lcsc, part.param_confidence)
    snapshot = CatalogSnapshot(snapshot_id="test", captured_at=draft["extracted_at"], source_type="MANUAL_VERIFIED",
                               currency="CNY", parts=(part,))
    snap = tmp_path/"catalog.json"
    snap.write_text(snapshot.model_dump_json(), encoding="utf8")
    bom = tmp_path/"bom.csv"
    bom.write_text("Designator,Value,Footprint,DNP,候选料号\nR1,10K 1% 0.1W,0603,0,C25804\n", encoding="utf8")
    for cmd in ("scan", "run", "import-catalog"):
        opts = ["--input", str(path)] if cmd == "import-catalog" else ["--bom", str(bom), "--quote", str(path)]
        with pytest.raises(SystemExit):
            main([cmd, *opts, "--out", str(tmp_path/cmd)])
    report = tmp_path/"report"
    assert main(["analyze", "--bom", str(bom), "--snapshot", str(snap), "--qty", "10", "--out", str(report)]) == 0
    decision = json.loads((report/"report.json").read_bytes())["batches"][0]["decisions"]["用户候选"][0]
    assert decision["verdict"] == "INSUFFICIENT_EVIDENCE" and "candidate.stock" in decision["missing_fields"]

    out = tmp_path/"signed-run"
    assert main(["run", "--bom", str(bom), "--quote", str(snap), "--boards", "10", "--out", str(out)]) == 0
    d = json.loads((out/"report.json").read_bytes())["batches"][0]["decisions"]["用户候选"][0]
    assert d["verdict"] == "INSUFFICIENT_EVIDENCE" and "candidate.stock" in d["missing_fields"]


def test_unicode_and_science():
    from bomshift.ingest.datasheet_extract import validate, normalize, FIELDS

    for text in ("10kΩ", "1e4 Ω", "１０ kΩ"):
        assert validate("value_base", field(quote=text), FIELDS["resistor"], [normalize(text)]) is None
    assert validate("value_base", field("10", quote="10 kΩ"), FIELDS["resistor"], ["10 kΩ"]) == "VALUE_NOT_IN_QUOTE"


@pytest.mark.parametrize("key,value,unit,text,reason", [
    ("tolerance_pct", "1", "%", "D=±0.5% F=±1% G=±2% J=±5%", "AMBIGUOUS_QUOTE"),
    ("value_base", "10000", "Ω", "10kOhm 11kΩ", "AMBIGUOUS_QUOTE"),
    ("voltage_rating_v", "50", "V", "50V/100V", "AMBIGUOUS_QUOTE"),
    ("dielectric", "X7R", "", "X7R/X5R/C0G", "AMBIGUOUS_QUOTE"),
    ("dielectric", "X7Z", "", "X7Z", "UNIT_INVALID"),
    ("dielectric", "X9B", "", "X9B", "UNIT_INVALID"),
] + [("power_rating_w", v, "W", q, r) for q, v, r in [
    ("1/16 W", "0.0625", None), ("1/8W", "0.125", None), ("1/10W", "0.1", None),
    ("1/8mW", "0.000125", None), ("3/4W", "0.75", None), ("1/2W", "0.5", None),
    ("1/4W", "0.25", None), ("1/8W", "0.13", "VALUE_NOT_IN_QUOTE"),
    ("1/8W", "8", "VALUE_NOT_IN_QUOTE"), ("1/0W", "1", "VALUE_NOT_IN_QUOTE"),
    ("1/3W", "0.333", "VALUE_NOT_IN_QUOTE"), ("1/8W 250mW", "0.125", "AMBIGUOUS_QUOTE"),
]])
def test_anchor_units(key, value, unit, text, reason):
    from bomshift.ingest.datasheet_extract import validate, FIELDS
    allowed = FIELDS["mlcc_cap" if key == "dielectric" else "resistor"]
    assert validate(key, field(value, unit, text), allowed, [text]) == reason


@pytest.mark.parametrize("mpn,quote,ok", [("AB1", "10kOhm", False), ("AB1", "ab1 10kOhm", True),
                                         (None, "10kOhm", True)])
def test_repeated_on_page(local, monkeypatch, mpn, quote, ok):
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: ["ab1 10kOhm ZZ 10000Ω"])
    d = local[0]({"value_base": field(quote=quote)}, code="C990001001", extra=["--mpn", mpn] if mpn else [])
    assert bool(d["fields"]["value_base"]) == ok
    assert d["rejected"] == ([] if ok else [{"field": "value_base", "reason": "AMBIGUOUS_QUOTE"}])


def test_large_pdf(local, monkeypatch):
    import re
    run, conn, _, _ = local
    pages = ["x"*1700 + " 10kOhm 100mW" for _ in range(84)]
    pages[10] = "10kOhm 200mW"
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: pages)
    conn.request.side_effect = [None, TimeoutError(), *([None]*16)]
    answers = [dict(value_base=field("10000.0" if i else "10000", page=i+1),
                    power_rating_w=field("0.2" if i == 10 else "0.1", "W",
                                         "200mW" if i == 10 else "100mW", i+1)) for i in range(0, 84, 5)]
    draft = run(*answers, code="C990001001")
    texts = [json.loads(c.args[2])["messages"][1]["content"] for c in conn.request.call_args_list]
    assert len(texts) == 18 and texts.pop(1) == texts[1]
    for i, text in enumerate(texts):
        assert len(text) <= 30000
        assert list(map(int, re.findall(r"=== PAGE (\d+) ===", text))) == list(range(5*i+1, min(5*i+7, 85)))
    assert draft["fields"]["value_base"]["verified"] and not draft["fields"]["power_rating_w"]
    conflict, = draft["conflicts"]
    assert conflict["field"] == "power_rating_w" and conflict["reason"] == "CONFLICT"
    assert len(conflict["values"]) == 2


def test_long_page(local, monkeypatch):
    run, conn, _, _ = local
    page = "a"*35000 + "\n" + "line\n"*6500 + "10kOhm"
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: [page])
    draft = run(*([{"value_base": field()}]*6), extra=["--timeout", "153"])
    chunks = [json.loads(c.args[2])["messages"][1]["content"] for c in conn.request.call_args_list]
    assert 3 <= len(chunks) <= 6 and all("=== PAGE 1 ===" in t and len(t) <= 30000 for t in chunks)
    assert draft["fields"]["value_base"] and draft["rejected"][0]["reason"] == "ANCHOR_NOT_FOUND"
    assert conn._mock_new_parent.call_args.kwargs["timeout"] == 153


def test_network_failure(local):
    run, conn, _, out = local
    conn.request.side_effect = TimeoutError()
    with pytest.raises(SystemExit):
        run({})
    assert conn.request.call_count == 2 and not out.exists()
    assert conn._mock_new_parent.call_args.kwargs["timeout"] == 120


def test_chunk_boundaries():
    from bomshift.ingest.datasheet_extract import _chunks
    pages = ["a"*18000, "b"*20000, "c"*45000, "d"*17000]
    chunks = list(_chunks(pages, 30000))
    for left, right in zip(chunks, chunks[1:]):
        assert len(left.keys() & right.keys()) == 1
    for chunk in chunks:
        assert sum(len(t) + len(f"=== PAGE {n} ===\n") + 1 for n, t in chunk.items()) <= 30000
    for i, page in enumerate(pages, 1):
        assert sum(len(c.get(i, "")) for c in chunks) >= len(page)


def test_mpn_and_other_dimensions():
    from bomshift.ingest.datasheet_extract import validate, FIELDS
    text = "ABC 0603 10kOhm 100mW"
    assert validate("value_base", field(quote=text), FIELDS["resistor"], [text], "ABC") is None


@pytest.mark.parametrize("code", ["C990001001", "C25804"])
def test_accept_manufacturer(local, code):
    run, _, _, path = local
    draft = run({"value_base": field()}, code=code, extra=["--mpn", "ABC", "--footprint", "0603"]
                if code != "C25804" else [])
    out = path.with_name("accepted.json")
    args = ["accept-part", "--draft", str(path), "--out", str(out), "--yes", "--manufacturer"]
    if draft["manufacturer"]:
        with pytest.raises(SystemExit):
            main(args + ["Different"])
        assert not out.exists()
    name = draft["manufacturer"] or "Acme"
    assert main(args + [name]) == 0
    assert json.loads(out.read_bytes())["manufacturer"] == name


MLCC_CODES = (
    "How To Order Size Code 0402 Dielectric Code B X7R X X5R "
    "Nominal Capacitance (pF) 102 10×102 Note: the first two digits are significant; "
    "third digit denotes number of zeros; Capacitance Tolerance D ±0.5pF K ±10% J ±5% "
    "Rated Voltage (unit):V 500 50×100 Note: the first two digits are significant; "
    "third digit denotes number of zeros; Terminal Material Styles N Package Styles T D"
)


@pytest.mark.parametrize("mpn,values", [
    ("0402B102K500NT", ("X7R", "0.000000001", "10", "50")),
    ("0402X104J201NT", ("X5R", "0.0000001", "5", "200")),
])
def test_mpn_code_mlcc(local, monkeypatch, mpn, values):
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    pages = ["", MLCC_CODES]
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: pages)
    draft = local[0]({}, cat="mlcc_cap", code="C990001001", extra=["--mpn", mpn])
    assert not draft["conflicts"] and not draft["rejected"]
    keys = ("dielectric", "value_base", "tolerance_pct", "voltage_rating_v")
    for key, value, code in zip(keys, values, (mpn[4], mpn[5:8], mpn[8], mpn[9:12])):
        item = draft["fields"][key]
        assert item["verified"] and item["evidence"] == "MPN_CODE"
        assert (item["value"], item["code"], item["page"]) == (value, code, 2)
        assert item["quote"] in MLCC_CODES
        assert validate(key, item, FIELDS["mlcc_cap"], pages, mpn) is None


def test_mpn_code_parameter_table_wins(local, monkeypatch):
    mpn = "0402B102K500NT"
    row = f"{mpn} ±5%"
    pages = [MLCC_CODES, "", "", "", "", "", "Tolerance " + row]
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: pages)
    code = dict(field("10", "%", "K ±10%"), evidence="MPN_CODE", code="K")
    draft = local[0]({"tolerance_pct": code}, {"tolerance_pct": field("5", "%", row, 7)},
                     cat="mlcc_cap", code="C990001001", extra=["--mpn", mpn])
    assert not draft["conflicts"] and not draft["rejected"]
    assert draft["fields"]["tolerance_pct"] == dict(field("5", "%", row, 7), verified=True, evidence="MODEL_COLUMN")


@pytest.mark.parametrize("mpn,change", [
    (None, {}),
    ("0402B102J500NT", {}),
    ("0402B102K500NT", {"value": "5"}),
    ("0402B102K500NT", {"code": "J"}),
    ("0402B102K500NT", {"quote": "J ±5%"}),
    ("0402B102K500NT", {"quote": "K ±9%"}),
    ("0402B102D500NT", {"code": "D", "quote": "D ±0.5pF", "value": "0.5"}),
])
def test_mpn_code_rejects_misuse(mpn, change):
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    item = dict(field("10", "%", "K ±10%"), evidence="MPN_CODE", code="K")
    assert validate("tolerance_pct", item | change, FIELDS["mlcc_cap"], [MLCC_CODES], mpn)


def test_mpn_code_resistor(local, monkeypatch):
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    page = ("Part No. includes 14 codes 1st~4th codes: Part name. 0402 5th~6th codes: Power rating. WG "
            "7th code: Tolerance. E.g.: D=±0.5% F=±1% G=±2% J=±5% 8th~11th codes: Resistance Value. "
            "If value belongs to standard value of ≤2% series, 8th~10th codes are significant figures "
            "of the resistance, and 11th code is the power of ten.")
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: [page])
    mpn = "0402WGF2001TCE"
    draft = local[0]({}, code="C990001001", extra=["--mpn", mpn])
    assert draft["fields"]["value_base"]["value"] == "2000"
    tolerance = draft["fields"]["tolerance_pct"]
    assert (tolerance["code"], tolerance["value"], tolerance["quote"]) == ("F", "1", "F=±1%")
    assert validate("tolerance_pct", tolerance, FIELDS["resistor"], [page], mpn) is None
    wrong = dict(field("0.5", "%", "D=±0.5%"), evidence="MPN_CODE", code="D")
    for target in (mpn, "0402WGF2001TDE"):  # D in packaging is not the tolerance code.
        assert validate("tolerance_pct", wrong, FIELDS["resistor"], [page], target)
    assert validate("tolerance_pct", wrong, FIELDS["resistor"], ["Part Numbering D=±0.5%"], mpn)


def test_mpn_code_numbered_columns():
    from bomshift.ingest.datasheet_codes import code_candidates
    page = ("Part Numbering System CL 10 A 106 M P 8 N N N C 1 2 3 4 5 6 7 8 9 10 11 "
            "1. SERIES CODE CL = Ceramic Capacitors 2. SIZE CODE 05 = 0402 "
            "3. DIELECTRIC CODE B = X7R 6. RATED VOLTAGE CODE O = 16V B = 50V "
            "4. CAPACITANCE CODE Capacitance expressed in . 2 significant digits plus number of zeros. "
            "5. TOLERANCE CODE K = 10%")
    result = dict(code_candidates("CL05B104KO5NNNC", "mlcc_cap", [page]))
    assert result["voltage_rating_v"]["quote"] == "O = 16V"
    assert result["dielectric"]["value"] == "X7R"
    assert "value_base" not in result  # Missing capacitance unit.


@pytest.mark.parametrize("label,row,quote,key,value,unit", [
    ("Part Numbering", "104 = 100nF", "100nF", "value_base", "1e-7", "F"),
    ("Part Numbering", "250 = 25V", "250 = 25V", "voltage_rating_v", "25", "V"),
    ("Tolerance Code", "D 0.5%", "D 0.5%", "tolerance_pct", "0.5", "%"),
    ("Dielectric Code", "B X7R", "B X7R", "dielectric", "X7R", ""),
    ("0402", "0402B104K500NT 100nF", "0402B104K500NT 100nF", "value_base", "1e-7", "F"),
    (None, "D ±0.5% F ±1%", "D ±0.5%", "tolerance_pct", "0.5", "%"),
    (None, "D ±0.5% F ±1%", "±0.5%", "tolerance_pct", "0.5", "%"),
    (None, "104 = 100nF", "100nF", "value_base", "1e-7", "F"),
])
def test_unmarked_codes_and_sibling_cannot_override_table(label, row, quote, key, value, unit):
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    entry = dict(field(value, unit, quote), header=label)
    page = label+" "+row if label else row
    assert validate(key, entry, FIELDS["mlcc_cap"], [page], "0402X102K500NT") == "AMBIGUOUS_QUOTE"


def ocr_page(monkeypatch, damaged, boxes):
    """Exercise rendering, OCR box alignment and page numbering without an OCR installation."""
    import sys
    from bomshift.ingest import datasheet_tables as tables

    pdfium = MagicMock()
    monkeypatch.setitem(sys.modules, "pypdfium2", pdfium)
    page = pdfium.PdfDocument.return_value.__getitem__.return_value
    page.get_width.return_value, page.get_height.return_value = 600, 840
    layer = page.get_textpage.return_value
    layer.search.return_value.get_next.return_value = (100, 5)
    layer.get_charbox.return_value = (200, 600, 210, 610)
    result = [([[x, y], [x+w, y], [x+w, y+10], [x, y+10]], text, confidence)
              for x, y, w, text, confidence in boxes]
    engine = MagicMock(return_value=(result, None))
    monkeypatch.setattr(tables, "_engine", lambda: engine)
    pages = tables.recover_tables(b"offline", ["intact", damaged])
    page.render.assert_called_once()
    bitmap = page.render.return_value
    engine.assert_called_once_with(bitmap.to_numpy.return_value, use_cls=False)
    bitmap.close.assert_called_once()
    assert pages[0] == "intact"
    return pages


def test_ocr_temperature_alignment(local, monkeypatch):
    boxes = [
        (20, 0, 50, "EIA Code", .99), (100, 0, 160, "Operation Temperature Range(℃)", .99),
        (30, 20, 25, "X5R", .99), (140, 20, 60, "-55~+85", .98),
        (30, 40, 25, "X7R", .99), (140, 41, 60, "-55~+125", .95),
        (300, 40, 70, "-33~+22", .99),  # Adjacent capacitance-change column.
        (30, 60, 25, "X6S", .99), (140, 60, 60, "-55~+105", .30),
    ]
    pages = ocr_page(monkeypatch, "Operation Temperature Range \x0355 \x04\x01\x02125", boxes)
    assert "X7R -55~+125" in pages[1] and "-33" not in pages[1] and "X6S" not in pages[1]
    pages[0] = MLCC_CODES
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: pages)
    draft = local[0]({}, cat="mlcc_cap", code="C990001001", extra=["--mpn", "0402B102K500NT"])
    for key, value in (("dielectric", "X7R"), ("temp_min_c", "-55"), ("temp_max_c", "125")):
        item = draft["fields"][key]
        assert (item["value"], item["page"], item["quote"]) == (value, 2, "X7R -55~+125")
        assert item["verified"] and item["evidence"] == "OCR_TABLE"
        assert item["header"] in pages[1]


@pytest.mark.parametrize("limits,ohms", [(("max.", "typ."), "2.50"), (("typ.", "max."), "3.10")])
def test_ocr_inductor_header(local, monkeypatch, limits, ohms):
    from bomshift.ingest.datasheet_extract import FIELDS, validate
    # Shorter table than the real PDF. A second mA column is the test current.
    boxes = [
        (120, 0, 60, "直流电阻", .99), (200, 0, 50, "额定电流", .99), (270, 0, 35, "型号", .99),
        (80, 10, 20, "电流", .99), (0, 20, 30, "(μH)", .99), (40, 20, 20, "容差", .99),
        (80, 20, 30, "(mA)", .99), (120, 20, 30, "(Ω)", .92), (160, 20, 30, "(Ω)", .92),
        (200, 20, 30, "(mA)", .99), (120, 32, 25, limits[0], .99), (160, 32, 25, limits[1], .99),
        (200, 32, 25, "max.", .99),
    ]
    row = "100 ±10%±20% 0.1 3.10 2.50 2 MLF2012C101 ɗ T000"
    pages = ocr_page(monkeypatch, "(μH) (MHz) (/g525) (mA)\n"+row, boxes)
    monkeypatch.setattr("bomshift.ingest.datasheet_extract.pdf_pages", lambda _: pages)
    mpn = "MLF2012C101KT000"
    draft = local[0]({}, cat="inductor", code="C990001001", extra=["--mpn", mpn])
    fields = draft["fields"]
    assert not fields["saturation_current_a"] and not draft["conflicts"]
    assert fields["dcr_ohm"]["value"] == ohms
    current = fields["current_rating_a"]
    assert current["value"] == "0.002" and current["quote"] == row and current["page"] == 2
    assert current["verified"] and current["evidence"] == "OCR_TABLE"
    assert current["header"] in pages[1]
    for change in ({"value": "0.0001"}, {"header": "伪造表头"}):
        assert validate("current_rating_a", current | change, FIELDS["inductor"], pages, mpn)
    for other in ("MLF2012C101KT001", "MLF2012C102KT000"):
        assert validate("current_rating_a", current, FIELDS["inductor"], pages, other)


def test_pdfium_unit_requires_same_row_and_magnitude():
    from bomshift.ingest.datasheet_tables import _repair_units
    layer = MagicMock()
    layer.search.return_value.get_next.return_value = (5, 14)
    layer.get_charbox.return_value = (30, 300, 34, 307)
    row = "32 CL05B104KO5NNN 100ʇ 16 10% 0.55"
    layer.get_text_bounded.return_value = "32\nCL05B104KO5NNN\n100㎋\n16\n10%\n0.55"
    assert _repair_units(row, layer) == row.replace("ʇ", "nF")
    layer.get_text_bounded.assert_called_once_with(bottom=300, top=307)
    for wrong in ("CL05B104KO5VPN 100㎋", "CL05B104KO5NNN 10㎋"):
        layer.get_text_bounded.return_value = wrong
        assert _repair_units(row, layer) == row
