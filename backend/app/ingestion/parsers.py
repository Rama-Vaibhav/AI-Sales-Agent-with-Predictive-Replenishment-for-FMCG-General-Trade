"""Strict value parsers. Each raises ValueError with a human-readable reason on bad input."""
from __future__ import annotations

import re
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PACK = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ml|l|ltr|litre|litres|liter|liters|g|gm|gms|kg)\s*$", re.I)
_WINDOW = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")

_UOM = {
    "ml": ("ml", Decimal(1), "ml"),
    "l": ("litre", Decimal(1000), "ml"),
    "ltr": ("litre", Decimal(1000), "ml"),
    "litre": ("litre", Decimal(1000), "ml"),
    "litres": ("litre", Decimal(1000), "ml"),
    "liter": ("litre", Decimal(1000), "ml"),
    "liters": ("litre", Decimal(1000), "ml"),
    "g": ("g", Decimal(1), "g"),
    "gm": ("g", Decimal(1), "g"),
    "gms": ("g", Decimal(1), "g"),
    "kg": ("kg", Decimal(1000), "g"),
}


def parse_text(value: object) -> str:
    if value is None:
        raise ValueError("value is missing")
    text = str(value).strip()
    if not text:
        raise ValueError("value is blank")
    return text


def parse_int(value: object, *, minimum: int | None = None) -> int:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("value is missing")
    if isinstance(value, bool):
        raise ValueError(f"expected an integer, got boolean {value}")
    if isinstance(value, int):
        result = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"expected a whole number, got {value}")
        result = int(value)
    else:
        text = str(value).strip().replace(",", "")
        if not re.fullmatch(r"[+-]?\d+", text):
            raise ValueError(f"expected an integer, got '{value}'")
        result = int(text)
    if minimum is not None and result < minimum:
        raise ValueError(f"must be >= {minimum}, got {result}")
    return result


def parse_money(value: object) -> Decimal:
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("value is missing")
    try:
        amount = Decimal(str(value).strip().replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError(f"expected an amount, got '{value}'") from exc
    if amount < 0:
        raise ValueError(f"amount must not be negative, got {amount}")
    if amount != amount.quantize(Decimal("0.01")):
        raise ValueError(f"amount has more than 2 decimal places: {amount}")
    return amount.quantize(Decimal("0.01"))


def parse_iso_date(value: object) -> tuple[date, bool]:
    """Returns (date, was_text). Accepts real Excel dates or strict ISO text only."""
    if value is None:
        raise ValueError("date is missing")
    if isinstance(value, datetime):
        return value.date(), False
    if isinstance(value, date):
        return value, False
    text = str(value).strip()
    if not _ISO_DATE.fullmatch(text):
        raise ValueError(f"expected ISO date YYYY-MM-DD, got '{value}'")
    try:
        return date.fromisoformat(text), True
    except ValueError as exc:
        raise ValueError(f"invalid calendar date '{value}'") from exc


def parse_yes_no(value: object) -> bool:
    text = parse_text(value).lower()
    if text in {"yes", "y", "true"}:
        return True
    if text in {"no", "n", "false"}:
        return False
    raise ValueError(f"expected Yes/No, got '{value}'")


def parse_window(value: object) -> tuple[time, time]:
    text = parse_text(value)
    m = _WINDOW.fullmatch(text)
    if not m:
        raise ValueError(f"expected HH:MM-HH:MM, got '{value}'")
    h1, m1, h2, m2 = (int(g) for g in m.groups())
    try:
        start, end = time(h1, m1), time(h2, m2)
    except ValueError as exc:
        raise ValueError(f"invalid time in window '{value}'") from exc
    if end <= start:
        raise ValueError(f"window end must be after start: '{value}'")
    return start, end


def parse_brand_list(value: object) -> list[str]:
    text = parse_text(value)
    seen: list[str] = []
    for part in text.split(","):
        brand = part.strip()
        if brand and brand.lower() not in {b.lower() for b in seen}:
            seen.append(brand)
    if not seen:
        raise ValueError("no brands listed")
    return seen


def parse_pack_size(value: object) -> dict:
    """'500 ml' -> qty_text '500', uom 'ml', base_qty 500, base_uom 'ml'.
    '1 litre' -> base 1000 ml. Only the stated unit is converted; no pack/case logic."""
    text = parse_text(value)
    m = _PACK.fullmatch(text)
    if not m:
        raise ValueError(f"unrecognised pack size '{value}'")
    qty_text, unit = m.group(1), m.group(2).lower()
    uom, factor, base_uom = _UOM[unit]
    base = Decimal(qty_text) * factor
    if base != base.to_integral_value():
        raise ValueError(f"pack size '{value}' does not convert to whole {base_uom}")
    return {"qty_text": qty_text, "uom": uom, "base_qty": int(base), "base_uom": base_uom}
