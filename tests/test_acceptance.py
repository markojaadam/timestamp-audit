import io
import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from timestamp_audit import LimitExceeded, TimestampReport, audit
from timestamp_audit._cli import main


def only(value: object, **options: Any) -> str:
    counts = audit([{"t": value}], ["t"], **options).fields["t"].counts
    assert sum(counts.values()) == 1
    return next(category for category, n in counts.items() if n)


def test_ac01_example_classifications() -> None:
    assert only(1700000000) == "epoch_s"
    assert only(1700000000000) == "epoch_ms"
    assert only(1700000000000000) == "epoch_us"
    assert only(-100) == "out_of_range"
    assert only(1000000000, min_date=datetime(1970, 1, 1, tzinfo=UTC)) == "epoch_ambiguous"


def test_ac02_mixed_and_uniform() -> None:
    records = [{"t": 1700000000}, {"t": "2024-01-01T00:00:00Z"}, {"t": 1700000001}, {}]
    mixed = audit(records, ["t"]).fields["t"]
    assert mixed.mixed
    assert mixed.counts["epoch_s"] == 2
    assert mixed.counts["iso_aware"] == 1
    assert mixed.counts["missing"] == 1
    assert mixed.examples == {"epoch_s": (0, 2), "iso_aware": (1,), "missing": (3,)}
    assert mixed.earliest == "2023-11-14T22:13:20+00:00"
    assert mixed.latest == "2024-01-01T00:00:00+00:00"
    uniform = audit([{"t": 1700000000}, {"t": None}, {"t": "x"}], ["t"]).fields["t"]
    assert not uniform.mixed
    assert uniform.examples == {"invalid": (2,)}


def test_ac03_missing_null_bool_garbage_nan_nested() -> None:
    assert only(None) == "null"
    for value in (True, False, "yesterday", "", math.nan, math.inf, -math.inf, [1], {}, b"1"):
        assert only(value) == "invalid"
    records = [{"a": {"b": 1700000000}}, {"a": {}}, {"a": None}, {"a": "b"}, {"a": {"b": None}}]
    counts = audit(records, ["a.b"]).fields["a.b"].counts
    assert (counts["epoch_s"], counts["missing"], counts["null"]) == (1, 3, 1)


def test_ac04_budapest_dst() -> None:
    records = [
        {"t": "2025-10-26T02:30:00"},
        {"t": "2025-03-30T02:30:00"},
        {"t": "2025-06-01T12:00:00"},
        {"t": "2025-10-26T02:30:00+02:00"},
    ]
    field = audit(records, ["t"], timezone="Europe/Budapest").fields["t"]
    assert (field.dst_ambiguous, field.dst_nonexistent) == (1, 1)
    assert field.counts["iso_naive"] == 3
    without = audit(records, ["t"]).fields["t"]
    assert (without.dst_ambiguous, without.dst_nonexistent) == (0, 0)


def test_ac05_negative_epoch_with_early_min_date() -> None:
    low = datetime(1960, 1, 1, tzinfo=UTC)
    # In range, but seconds, milliseconds and microseconds all fit.
    assert only(-100, min_date=low) == "epoch_ambiguous"
    # Only the microsecond reading is in range.
    field = audit([{"t": -200_000_000_000_000}], ["t"], min_date=low).fields["t"]
    assert field.counts["epoch_us"] == 1
    assert field.earliest == "1963-08-31T04:26:40+00:00"


def test_ac06_iso_forms_and_compact_date() -> None:
    assert only("2024-01-01T10:00:00Z") == "iso_aware"
    assert only("2024-01-01T10:00:00+05:30") == "iso_aware"
    assert only("2024-01-01 10:00:00") == "iso_naive"
    assert only("2024-01-01") == "iso_date"
    field = audit([{"t": "20240101"}], ["t"]).fields["t"]
    assert field.counts["out_of_range"] == 1
    assert field.numeric_strings == 1
    for bad in ("2024-13-01", "2024-01-01T99:00", "2024-01-01\n", "1700000000\n", " 1700000000"):
        assert only(bad) == "invalid"
    assert only("1989-12-31") == "out_of_range"


def test_ac07_cli_exit_codes_malformed_and_stdin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    data = tmp_path / "in.jsonl"
    lines = [
        b'\xef\xbb\xbf{"t": 1700000000, "u": 1}',
        b"not json",
        b"[1]",
        b"\xff\xfe",
        b"",
        b'{"t": "' + b"x" * 1_000_001 + b'"}',
        b"[" * 100_000,
        b'{"t": "2024-01-01"}',
    ]
    data.write_bytes(b"\n".join(lines) + b"\n")
    assert main([str(data), "--field", "t", "--field", "u"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["records"], report["malformed_lines"]) == (2, 5)
    assert report["fields"]["t"]["mixed"] is True
    assert report["fields"]["u"]["counts"]["missing"] == 1
    assert main([str(data), "--field", "t", "--fail-on-mixed"]) == 1
    assert main([str(data), "--field", "u", "--fail-on-mixed"]) == 0
    capsys.readouterr()

    stdin = io.TextIOWrapper(io.BytesIO(b'{"t": -100}\n'))
    monkeypatch.setattr(sys, "stdin", stdin)
    args = ["-", "--field", "t", "--min-date", "1960-01-01Z", "--max-date"]
    assert main([*args, "2000-01-01T00:00:00+01:00", "--timezone", "Europe/Budapest"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["fields"]["t"]["counts"]["epoch_ambiguous"] == 1

    for bad in (
        [str(tmp_path / "absent"), "--field", "t"],
        [str(tmp_path), "--field", "t"],
        [str(data), "--field", "t[]"],
        [str(data), "--field", "t", "--timezone", "Nowhere/City"],
    ):
        assert main(bad) == 2
        assert capsys.readouterr().out == ""
    for usage in (
        [str(data)],
        [str(data), "--field", "t", "--min-date", "2000-01-01"],
        [str(data), "--field", "t", "--max-date", "soon"],
    ):
        with pytest.raises(SystemExit) as caught:
            main(usage)
        assert caught.value.code == 2


def test_ac07_cli_line_length_boundary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def line(size: int) -> bytes:
        return b'{"t":"' + b"x" * (size - 8) + b'"}'

    data = tmp_path / "in.jsonl"
    data.write_bytes(line(1_000_000) + b"\r\n" + line(1_000_001) + b"\n" + line(3_000_000))
    assert main([str(data), "--field", "t"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["records"], report["malformed_lines"]) == (1, 2)


def test_ac08_empty_input() -> None:
    report = audit([], ["t"])
    field = report.fields["t"]
    assert report.records == 0
    assert set(field.counts.values()) == {0}
    assert not field.mixed
    assert field.earliest is None and field.latest is None
    assert field.examples == {}


def test_ac08_limits() -> None:
    assert audit([{}] * 2, ["t"], max_records=2).records == 2
    with pytest.raises(LimitExceeded):
        audit([{}] * 3, ["t"], max_records=2)
    assert audit([{"t": "?"}] * 9, ["t"]).fields["t"].examples["invalid"] == (0, 1, 2, 3, 4)
    assert audit([{"t": "?"}], ["t"], max_examples=0).fields["t"].examples == {}


def test_ac08_determinism_and_single_pass() -> None:
    records = [{"t": 1700000000, "u": "2024-01-01"}, {"t": "no-such-secret"}]

    def run() -> TimestampReport:
        return audit(iter(records), ["u", "t"])

    assert run().to_json() == run().to_json()
    data = run().to_dict()
    assert list(data)[:2] == ["schema_version", "tool"]
    assert "no-such-secret" not in run().to_json()
    assert records == [{"t": 1700000000, "u": "2024-01-01"}, {"t": "no-such-secret"}]


def test_readme_quickstart() -> None:
    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    code = readme.split("```python\n", 1)[1].split("```", 1)[0]
    exec(compile(code, "README.md", "exec"), {})
