"""Classification of a single present, non-null value."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_FLOOR, Context, Decimal
from zoneinfo import ZoneInfo

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)
_NUMERIC = re.compile(r"-?\d+(\.\d+)?", re.ASCII)
_ISO_PREFIX = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
# fromisoformat also accepts stray characters, a sign or a digit as the date/time separator
# (so that "2024-01-01+01:00" reads as 01:00) and forms that vary between Python versions.
# Date-times must have this shape before they are parsed.
_ISO_DATETIME = re.compile(
    r"""
    \d{4}-\d{2}-\d{2}
    [^0-9+\-\x00]                                      # separator
    (?:[01]\d|2[0-3])
    (?: (?: :\d{2} (?: :\d{2} (?:[.,]\d+)? )? ) | (?: \d{2} (?: \d{2} (?:[.,]\d+)? )? ) )?
    (?: \ ? (?: Z | [+-]\d{2} (?: :?[0-5]\d (?: :?[0-5]\d (?:[.,]\d+)? )? )? ) )?
    """,
    re.ASCII | re.VERBOSE,
)
# (category, decimal exponent of one unit in seconds)
_UNITS = (("epoch_s", 0), ("epoch_ms", -3), ("epoch_us", -6))


def to_micros(value: datetime) -> int:
    """Microseconds since the Unix epoch of an aware datetime."""
    return (value - EPOCH) // _MICROSECOND


@dataclass(frozen=True)
class Outcome:
    category: str
    numeric_string: bool = False
    instant: int | None = None
    """UTC microseconds; only for unambiguous epoch and aware values."""
    dst: str | None = None


class Classifier:
    def __init__(self, min_date: datetime, max_date: datetime, zone: ZoneInfo | None) -> None:
        self._min = to_micros(min_date)
        self._max = to_micros(max_date)
        self._zone = zone
        # Range limits expressed in each unit; Decimal keeps comparisons exact.
        self._bounds = tuple(
            (
                category,
                exponent,
                Decimal(f"{self._min}E{-6 - exponent}"),
                Decimal(f"{self._max}E{-6 - exponent}"),
            )
            for category, exponent in _UNITS
        )

    def classify(self, value: object) -> Outcome:
        if isinstance(value, bool):
            return Outcome("invalid")
        if isinstance(value, int):
            return self._number(Decimal(value), numeric_string=False)
        if isinstance(value, float):
            if not math.isfinite(value):
                return Outcome("invalid")
            return self._number(Decimal(value), numeric_string=False)
        if isinstance(value, str):
            if _NUMERIC.fullmatch(value):
                return self._number(Decimal(value), numeric_string=True)
            if _ISO_PREFIX.match(value):
                return self._iso(value)
        return Outcome("invalid")

    def _number(self, value: Decimal, *, numeric_string: bool) -> Outcome:
        fits = [(c, e) for c, e, low, high in self._bounds if low <= value <= high]
        if not fits:
            return Outcome("out_of_range", numeric_string)
        if len(fits) > 1:
            return Outcome("epoch_ambiguous", numeric_string)
        category, exponent = fits[0]
        # Floor to whole microseconds. The value is in range, so 50 digits are plenty.
        context = Context(prec=50)
        step = Decimal(f"1E{-6 - exponent}")
        floored = value.quantize(step, rounding=ROUND_FLOOR, context=context)
        return Outcome(category, numeric_string, int(floored.scaleb(6 + exponent, context)))

    def _iso(self, value: str) -> Outcome:
        try:
            if _ISO_PREFIX.fullmatch(value):
                day = date.fromisoformat(value)
                parsed = datetime(day.year, day.month, day.day)
                category = "iso_date"
            elif _ISO_DATETIME.fullmatch(value):
                parsed = datetime.fromisoformat(value)
                category = "iso_naive" if parsed.utcoffset() is None else "iso_aware"
            else:
                return Outcome("invalid")
        except ValueError:
            return Outcome("invalid")
        aware = category == "iso_aware"
        instant = to_micros(parsed if aware else parsed.replace(tzinfo=UTC))
        if not self._min <= instant <= self._max:
            return Outcome("out_of_range")
        dst = self._dst(parsed) if category == "iso_naive" else None
        return Outcome(category, instant=instant if aware else None, dst=dst)

    def _dst(self, naive: datetime) -> str | None:
        if self._zone is None:
            return None
        early = naive.replace(tzinfo=self._zone, fold=0)
        late = naive.replace(tzinfo=self._zone, fold=1)
        try:
            round_trip = early.astimezone(UTC).astimezone(self._zone)
        except OverflowError:  # within one offset of year 1 or 9999
            return None
        if round_trip.replace(tzinfo=None) != naive:
            return "nonexistent"
        if early.utcoffset() != late.utcoffset():
            return "ambiguous"
        return None
