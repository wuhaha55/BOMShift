from decimal import Decimal

import pytest

from bomshift.ingest.csv_parser import parse_csv
from bomshift.schemas import Verdict


@pytest.fixture
def read(tmp_path):
    def run(text, encoding="utf-8-sig"):
        path = tmp_path / "bom.csv"
        path.write_text(text, encoding=encoding)
        return parse_csv(path, encoding=encoding)
    return run


@pytest.mark.parametrize("encoding", ["utf-8-sig", "gb18030"])
def test_chinese_grouped_and_dnp(read, encoding):
    result = read('位号,元件值,封装,立创编号,不贴装,数量\n'
                  '"R1,R2",10K ±1%,R0402,c12345,否,2\n'
                  'C3,104 25V X7R,0603,C4567,是,1\n', encoding)
    assert not result.issues
    a, b, c = result.parts
    assert (a.designator, b.designator, c.designator) == ("R1", "R2", "C3")
    assert a.quantity == b.quantity == 1 and a.source_line == b.source_line == 2
    assert a.source_lcsc == "C12345" and a.source_footprint == "0402"
    assert c.parsed_specs.value_base == Decimal("1e-7")
    assert not a.dnp and c.dnp


def test_tc08_no_first_wins_and_precise_physical_lines(read):
    result = read('Designator,Value,Populate,Note\nR5,10k,1,"a\nb"\n'
                  'r5,4.7K,yes,c\nR6,1R,0,d\n')
    assert [p.designator for p in result.parts] == ["R6"]
    assert result.parts[0].dnp and result.parts[0].source_line == 5
    assert [i.source_line for i in result.issues] == [2, 4]
    assert all(i.insufficient_gates == ("G22",) and "[2, 4]" in i.reasons[0] for i in result.issues)


@pytest.mark.parametrize(("csv", "gate"), [
    ("Designator,Comment,DNP\nC1,10M,no", "G22"),
    ("Designator,Comment,DNP\nR1,0R/NC,no", "G22"),
    ("Designator,Comment,DNP\nR1,TBD,no", "G22"),
    ("Designator,Comment,DNP,Populate\nR1,10R,yes,yes", "G22"),
    ("Designator,Value,DNP\nR1,1K,maybe", "G22"),
    ("Designator,Comment,Value,DNP\nR1,10R,1K,1", "G22"),
    ("Designator,Value,DNP,Qty\nR1,1K,0,0", "G22"),
    ('Designator,Value,DNP,Qty\n"R1,R2",1K,0,3', "G22"),
    ("Designator,Value,DNP,LCSC Part #\nR1,1K,0,1234", "G22"),
    ("Designator,Value,DNP\nR1,1K,1,extra", "G22"),
    ('Designator,Value,DNP\nR1,1K,1\nR2,"1R,0', "G22"),
    ("Designator,Value\nR1,10R", "G21"),
    ("Designator,Value,DNP\nR1,,0", "G21"),
    ("Value,Qty\n10R,1", "G21"),
    ("Designator,Value,DNP\n", "G21"),
])
def test_bad_rows_never_enter_plan(read, csv, gate):
    result = read(csv)
    assert not result.parts and result.issues
    assert all(i.insufficient_gates == (gate,) and i.source_line
               and i.verdict == Verdict.INSUFFICIENT_EVIDENCE for i in result.issues)


def test_variant_scoped_duplicate_check_and_populate(read):
    result = read("Designator,Value,Populate,Quantity,Variant_ID\n"
                  "L1,22uH,yes,3,A\nL1,22uH,no,1,B\n")
    assert not result.issues
    a, b = result.parts
    assert a.variant_id == "A" and a.quantity == 3 and not a.dnp
    assert b.variant_id == "B" and b.quantity == 1 and b.dnp
