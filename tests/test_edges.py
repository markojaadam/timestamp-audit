from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from timestamp_audit import audit


@pytest.mark.parametrize(
    ("options", "error"),
    [
        ({"fields": []}, ValueError),
        ({"fields": "t"}, TypeError),
        ({"fields": [1]}, TypeError),
        ({"fields": ["\udcff"]}, ValueError),
        ({"fields": [""]}, ValueError),
        ({"fields": ["a..b"]}, ValueError),
        ({"fields": ["a[]"]}, ValueError),
        ({"fields": ["a\\x"]}, ValueError),
        ({"fields": ["a\\"]}, ValueError),
        ({"min_date": datetime(2000, 1, 1)}, ValueError),
        ({"max_date": "2000-01-01"}, TypeError),
        ({"min_date": datetime(2101, 1, 1, tzinfo=UTC)}, ValueError),
        ({"min_date": datetime.min.replace(tzinfo=timezone(timedelta(hours=1)))}, ValueError),
        ({"timezone": "Nowhere/City"}, ValueError),
        ({"timezone": "Europe"}, ValueError),
        ({"timezone": "../etc"}, ValueError),
        ({"timezone": ""}, ValueError),
        ({"timezone": 1}, TypeError),
        ({"max_examples": -1}, ValueError),
        ({"max_records": True}, TypeError),
    ],
)
def test_invalid_arguments_fail_before_reading(
    options: dict[str, Any], error: type[Exception]
) -> None:
    def records() -> Iterator[dict[str, Any]]:
        raise AssertionError("consumed")
        yield {}

    arguments: dict[str, Any] = {"fields": ["t"], **options}
    with pytest.raises(error):
        audit(records(), **arguments)


def test_non_mapping_record() -> None:
    with pytest.raises(TypeError):
        audit([[1]], ["t"])  # type: ignore[list-item]


def test_iterable_errors_propagate() -> None:
    def records() -> Iterator[dict[str, Any]]:
        yield {}
        raise RuntimeError("source failed")

    with pytest.raises(RuntimeError):
        audit(records(), ["t"])


def test_escaped_and_duplicate_fields() -> None:
    record = {"a.b[0]\\": 1700000000}
    path = "a\\.b\\[0\\]\\\\"
    report = audit([record], [path, path])
    assert report.fields[path].counts["epoch_s"] == 1


def test_numeric_boundaries_are_exact() -> None:
    low = datetime(1990, 1, 1, tzinfo=UTC)
    seconds = int(low.timestamp())
    values: list[Any] = [seconds, str(seconds), f"{seconds - 1}.{'9' * 40}", 10**5000, "9" * 5000]
    field = audit([{"t": v} for v in values], ["t"]).fields["t"]
    assert field.counts["epoch_s"] == 2
    assert field.counts["out_of_range"] == 3
    assert field.numeric_strings == 3
    assert field.earliest == "1990-01-01T00:00:00+00:00"


def test_fractions_and_decimal_type() -> None:
    field = audit([{"t": 1700000000.5}, {"t": "1700000000123.4567"}], ["t"]).fields["t"]
    assert field.earliest == "2023-11-14T22:13:20.123456+00:00"
    assert field.latest == "2023-11-14T22:13:20.500000+00:00"
    assert audit([{"t": Decimal(1700000000)}], ["t"]).fields["t"].counts["invalid"] == 1


def test_extreme_years() -> None:
    options: dict[str, Any] = {
        "min_date": datetime(1, 1, 1, tzinfo=UTC),
        "max_date": datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC),
        "timezone": "Europe/Budapest",
    }
    values = ["0001-01-01T00:00:00", "0001-01-01T00:00:00+01:00", "9999-12-31T23:00:00-05:00"]
    field = audit([{"t": v} for v in values], ["t"], **options).fields["t"]
    assert field.counts["iso_naive"] == 1
    assert field.counts["out_of_range"] == 2
