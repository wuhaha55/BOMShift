"""LED 封装写法归一化：只接受 LED 前缀加既有规格尺寸。"""

import pytest

from bomshift.ingest.csv_parser import parse_csv
from bomshift.normalize.units import UnitParseError, normalize_footprint


@pytest.mark.parametrize("raw", ["LED0603", "LED-0603", "LED_0603", "LED 0603",
                                 "led0603", "Led-0603", " led_0603 "])
def test_led_0603_aliases(raw):
    assert normalize_footprint(raw) == "0603"
    assert normalize_footprint("0603") == "0603"


@pytest.mark.parametrize("raw", ["LEDXYZ", "LED", "LED-", "LED06O3", "LED0000",
                                 "LED0603/0805", "LED0603_1608METRIC"])
def test_invalid_led_footprints_still_g22(raw):
    with pytest.raises(UnitParseError, match="G22"):
        normalize_footprint(raw, line=7)


def test_led_row_parse_csv_has_no_g22(tmp_path):
    path = tmp_path / "bom.csv"
    path.write_text(
        "Designator,Value,Footprint,DNP,LCSC Part #\n"
        "D1,Red LED,LED0603,0,C123456\n",
        encoding="utf-8-sig",
    )
    result = parse_csv(path)
    assert not result.issues
    assert [(p.designator, p.source_footprint) for p in result.parts] == [("D1", "0603")]
