"""Column types that enforce correctness at the storage boundary.

Money: stored as integer paise, returned as Decimal with 2 places. Floats are rejected,
so no binary-float rounding can enter order values.
UTCDateTime: only timezone-aware datetimes are accepted; stored as naive UTC, returned aware.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime
from sqlalchemy.types import TypeDecorator

TWO_PLACES = Decimal("0.01")


def to_money(value: int | str | Decimal) -> Decimal:
    if isinstance(value, float):
        raise TypeError("Money must not be built from float; use int, str or Decimal")
    return Decimal(value).quantize(TWO_PLACES)


class Money(TypeDecorator):
    impl = BigInteger
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, float):
            raise TypeError("Money column refuses float values")
        paise = Decimal(value) * 100
        if paise != paise.to_integral_value():
            raise ValueError(f"Money value {value} has sub-paise precision")
        return int(paise)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return (Decimal(value) / 100).quantize(TWO_PLACES)


class UTCDateTime(TypeDecorator):
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("Naive datetimes are not allowed; pass a timezone-aware value")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
