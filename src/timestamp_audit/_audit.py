"""Single-pass audit over records."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ._classify import EPOCH, Classifier, Outcome
from ._paths import parse_path
from ._report import FieldReport, TimestampReport

CATEGORIES = (
    "missing",
    "null",
    "epoch_s",
    "epoch_ms",
    "epoch_us",
    "epoch_ambiguous",
    "iso_aware",
    "iso_naive",
    "iso_date",
    "out_of_range",
    "invalid",
)
_REPRESENTATIONS = ("epoch_s", "epoch_ms", "epoch_us", "iso_aware", "iso_naive", "iso_date")
_ALWAYS_EXEMPLIFIED = ("epoch_ambiguous", "out_of_range", "invalid")
_DEFAULT_MIN = datetime(1990, 1, 1, tzinfo=UTC)
_DEFAULT_MAX = datetime(2100, 1, 1, tzinfo=UTC)


class LimitExceeded(ValueError):
    """A documented hard limit was exceeded."""


class _Accumulator:
    def __init__(self, keys: tuple[str, ...], max_examples: int) -> None:
        self.keys = keys
        self.max_examples = max_examples
        self.counts = dict.fromkeys(CATEGORIES, 0)
        self.examples: dict[str, list[int]] = {category: [] for category in CATEGORIES}
        self.numeric_strings = 0
        self.dst_ambiguous = 0
        self.dst_nonexistent = 0
        self.earliest: int | None = None
        self.latest: int | None = None

    def add(self, index: int, outcome: Outcome) -> None:
        self.counts[outcome.category] += 1
        if len(self.examples[outcome.category]) < self.max_examples:
            self.examples[outcome.category].append(index)
        self.numeric_strings += outcome.numeric_string
        self.dst_ambiguous += outcome.dst == "ambiguous"
        self.dst_nonexistent += outcome.dst == "nonexistent"
        instant = outcome.instant
        if instant is not None:
            if self.earliest is None or instant < self.earliest:
                self.earliest = instant
            if self.latest is None or instant > self.latest:
                self.latest = instant

    def report(self) -> FieldReport:
        mixed = sum(self.counts[c] > 0 for c in _REPRESENTATIONS) >= 2
        wanted = CATEGORIES if mixed else _ALWAYS_EXEMPLIFIED
        return FieldReport(
            counts=dict(self.counts),
            numeric_strings=self.numeric_strings,
            dst_ambiguous=self.dst_ambiguous,
            dst_nonexistent=self.dst_nonexistent,
            mixed=mixed,
            earliest=_format(self.earliest),
            latest=_format(self.latest),
            examples={c: tuple(self.examples[c]) for c in wanted if self.examples[c]},
        )


def _format(micros: int | None) -> str | None:
    return None if micros is None else (EPOCH + timedelta(microseconds=micros)).isoformat()


def _lookup(record: Mapping[str, Any], keys: tuple[str, ...]) -> tuple[bool, object]:
    value: object = record
    for key in keys:
        if not isinstance(value, Mapping) or key not in value:
            return False, None
        value = value[key]
    return True, value


def _check_count(name: str, value: int) -> None:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an int")
    if value < 0:
        raise ValueError(f"{name} must not be negative")


def _check_bound(name: str, value: datetime) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{name} must be a datetime")
    if value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    try:
        value.astimezone(UTC)
    except OverflowError:
        raise ValueError(f"{name} is not representable in UTC") from None


def _load_zone(name: str | None) -> ZoneInfo | None:
    if name is None:
        return None
    if not isinstance(name, str):
        raise TypeError("timezone must be a str or None")
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        raise ValueError("unknown IANA time zone name") from None


def audit(
    records: Iterable[Mapping[str, Any]],
    fields: Sequence[str],
    *,
    min_date: datetime = _DEFAULT_MIN,
    max_date: datetime = _DEFAULT_MAX,
    timezone: str | None = None,
    max_examples: int = 5,
    max_records: int = 1_000_000,
) -> TimestampReport:
    """Classify the timestamp representation of each field in every record.

    Raises ``ValueError``/``TypeError`` for invalid arguments or a non-mapping
    record, and ``LimitExceeded`` when there are more than ``max_records`` records.
    """
    if isinstance(fields, str):
        raise TypeError("fields must be a sequence of field paths, not a str")
    names = tuple(fields)
    if not names:
        raise ValueError("at least one field is required")
    paths: dict[str, tuple[str, ...]] = {}
    for name in names:
        if not isinstance(name, str):
            raise TypeError("field paths must be str")
        try:
            name.encode()
        except UnicodeEncodeError:
            raise ValueError("field path is not valid Unicode") from None
        paths[name] = parse_path(name)
    _check_bound("min_date", min_date)
    _check_bound("max_date", max_date)
    if min_date > max_date:
        raise ValueError("min_date must not be after max_date")
    _check_count("max_examples", max_examples)
    _check_count("max_records", max_records)
    classifier = Classifier(min_date, max_date, _load_zone(timezone))

    accumulators = {name: _Accumulator(keys, max_examples) for name, keys in paths.items()}
    count = 0
    for record in records:
        if count >= max_records:
            raise LimitExceeded(f"more than max_records={max_records} records")
        if not isinstance(record, Mapping):
            raise TypeError("every record must be a mapping")
        for accumulator in accumulators.values():
            present, value = _lookup(record, accumulator.keys)
            if not present:
                outcome = Outcome("missing")
            elif value is None:
                outcome = Outcome("null")
            else:
                outcome = classifier.classify(value)
            accumulator.add(count, outcome)
        count += 1
    return TimestampReport(
        records=count,
        malformed_lines=0,
        fields={name: acc.report() for name, acc in accumulators.items()},
    )
