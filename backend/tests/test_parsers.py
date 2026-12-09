from datetime import date, time
from decimal import Decimal

import pytest

from app.ingestion import parsers as P


@pytest.mark.parametrize("text,base,uom", [
    ("500 ml", 500, "ml"), ("1 litre", 1000, "ml"), ("5 litre", 5000, "ml"), ("200ml", 200, "ml"),
    ("500 g", 500, "g"), ("1 kg", 1000, "g"), ("40 g", 40, "g"), ("1.5 L", 1500, "ml"),
])
def test_pack_size_parses_to_base_units(text, base, uom):
    out = P.parse_pack_size(text)
    assert out["base_qty"] == base and out["base_uom"] == uom


@pytest.mark.parametrize("bad", ["one litre", "5 boxes", "", None, "500"])
def test_pack_size_rejects_unknown_units(bad):
    with pytest.raises(ValueError):
        P.parse_pack_size(bad)


def test_window_parsing():
    assert P.parse_window("15:00-17:00") == (time(15), time(17))
    for bad in ["17:00-15:00", "5pm-7pm", "25:00-26:00"]:
        with pytest.raises(ValueError):
            P.parse_window(bad)


def test_iso_date_strict():
    assert P.parse_iso_date("2026-11-13") == (date(2026, 11, 13), True)
    for bad in ["13/11/2026", "2026-13-01", "Nov 13"]:
        with pytest.raises(ValueError):
            P.parse_iso_date(bad)


def test_int_and_money():
    assert P.parse_int("1,000") == 1000 and P.parse_int(7.0) == 7
    with pytest.raises(ValueError):
        P.parse_int(7.5)
    with pytest.raises(ValueError):
        P.parse_int(-1, minimum=0)
    assert P.parse_money(176) == Decimal("176.00")
    with pytest.raises(ValueError):
        P.parse_money("12.345")


def test_yes_no_never_guesses_consent():
    assert P.parse_yes_no("Yes") is True and P.parse_yes_no("no") is False
    with pytest.raises(ValueError):
        P.parse_yes_no("Maybe")


def test_brand_list_dedupes_and_keeps_order():
    assert P.parse_brand_list("Set Wet, Nihar, set wet , Saffola") == ["Set Wet", "Nihar", "Saffola"]
