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
