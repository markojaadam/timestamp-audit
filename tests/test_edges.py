import io
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from timestamp_audit import audit
from timestamp_audit._cli import main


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


def category(value: str) -> str:
    counts = audit([{"t": value}], ["t"]).fields["t"].counts
    return next(name for name, n in counts.items() if n)


@pytest.mark.parametrize(
    "value",
    [
        "2024-01-01+01:00",
        "2024-01-01-05:00",
        "2024-01-01010:00",
        "2024-01-01T10:00:00xZ",
        "2024-01-01T10:00:00.123456W+01:00",
        "2024-01-01T10:Z",
        "2024-01-01T10:00:00\x00",
        "2024-01-01T10:00:00Z\x00",
        "2024-01-01T24:00:00",
        "2024-01-01T10:00:00.Z",
        "2024-01-01T1010,5-0530",
        "2024-01-01T10:00:00+01:60",
    ],
)
def test_lenient_fromisoformat_input_is_invalid(value: str) -> None:
    assert category(value) == "invalid"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-01-01T10", "iso_naive"),
        ("2024-01-01_10:00", "iso_naive"),
        ("2024-01-01T101010,5", "iso_naive"),
        ("2024-01-01T10:00:00.123456789Z", "iso_aware"),
        ("2024-01-01 10:00:00 +0100", "iso_aware"),
        ("2024-01-01T10-05", "iso_aware"),
        ("2024-01-01T10:00:00+00:00:00.000001", "iso_aware"),
    ],
)
def test_valid_iso_shapes(value: str, expected: str) -> None:
    assert category(value) == expected


def cli(*args: str, **options: Any) -> "subprocess.CompletedProcess[bytes]":
    code = "import sys; from timestamp_audit._cli import main; sys.exit(main())"
    return subprocess.run([sys.executable, "-c", code, *args], timeout=60, **options)


@pytest.mark.parametrize("args", [("-", "--field", "t"), ("--help",)])
def test_cli_broken_pipe_exits_2_without_traceback(args: tuple[str, ...]) -> None:
    read, write = os.pipe()
    os.close(read)
    try:
        done = cli(*args, input=b'{"t": 1}\n', stdout=write, stderr=subprocess.PIPE)
    finally:
        os.close(write)
    assert done.returncode == 2
    assert b"Traceback" not in done.stderr
    assert b"Exception ignored" not in done.stderr


@pytest.mark.parametrize("stream", ["stdin", "stdout"])
def test_cli_closed_standard_stream_exits_2(
    stream: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data = tmp_path / "in.jsonl"
    data.write_bytes(b'{"t": 1}\n')
    monkeypatch.setattr(sys, stream, None)
    assert main(["-" if stream == "stdin" else str(data), "--field", "t"]) == 2


def test_cli_error_never_goes_to_stdout(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stderr", None)
    assert main(["/nonexistent/x", "--field", "t"]) == 2
    assert capsys.readouterr().out == ""


def test_cli_internal_error_exits_2(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("secret value")

    monkeypatch.setattr("timestamp_audit._cli.audit", broken)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    assert main(["-", "--field", "t"]) == 2
    assert "secret" not in capsys.readouterr().err


def test_cli_truncated_line_is_one_malformed_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = tmp_path / "in.jsonl"
    padded = b'{"t":1}'.ljust(1_000_000) + b"\r" * 5 + b'{"t":2}\n'
    data.write_bytes(padded)
    assert main([str(data), "--field", "t"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["records"], report["malformed_lines"]) == (0, 1)
