"""Command line interface: JSONL in, JSON report out."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from typing import IO, Any

from ._audit import audit

MAX_LINE_BYTES = 1_000_000
_DATE_WITH_ZONE = re.compile(r"(\d{4}-\d{2}-\d{2})(Z|[+-]\d{2}:\d{2})", re.ASCII)


class _Reader:
    """Yield JSON objects from a binary stream, counting lines that are not one."""

    def __init__(self, stream: IO[bytes]) -> None:
        self._stream = stream
        self.malformed = 0

    def __iter__(self) -> Iterator[dict[str, Any]]:
        first = True
        # Room for the line, "\r\n" and a byte order mark.
        limit = MAX_LINE_BYTES + 5
        while line := self._stream.readline(limit):
            if first:
                line = line.removeprefix(b"\xef\xbb\xbf")
                first = False
            content = line.rstrip(b"\r\n")
            if len(content) > MAX_LINE_BYTES:
                while line and not line.endswith(b"\n"):
                    line = self._stream.readline(limit)
                self.malformed += 1
                continue
            if not content.strip():
                continue
            try:
                record = json.loads(content.decode("utf-8"))
            except (ValueError, RecursionError):
                self.malformed += 1
                continue
            if isinstance(record, dict):
                yield record
            else:
                self.malformed += 1


@contextmanager
def _open(name: str) -> Iterator[IO[bytes]]:
    if name == "-":
        yield sys.stdin.buffer
    else:
        with open(name, "rb") as stream:
            yield stream


def _date(text: str) -> datetime:
    match = _DATE_WITH_ZONE.fullmatch(text)
    if match:
        text = f"{match[1]}T00:00:00{match[2]}"
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not an ISO 8601 date-time") from None
    if value.utcoffset() is None:
        raise argparse.ArgumentTypeError("must include 'Z' or a UTC offset")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="timestamp-audit",
        description="Diagnose mixed timestamp representations in JSONL records.",
    )
    parser.add_argument("file", metavar="FILE", help="JSONL file, or - for stdin")
    parser.add_argument("--field", action="append", required=True, help="field path; repeatable")
    parser.add_argument("--timezone", help="IANA zone used to check naive date-times for DST")
    parser.add_argument("--min-date", type=_date, help="default 1990-01-01Z")
    parser.add_argument("--max-date", type=_date, help="default 2100-01-01Z")
    parser.add_argument("--fail-on-mixed", action="store_true", help="exit 1 if a field is mixed")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return its exit code."""
    parser = _parser()
    args = parser.parse_args(argv)
    bounds: dict[str, Any] = {
        name: value
        for name, value in (("min_date", args.min_date), ("max_date", args.max_date))
        if value is not None
    }
    try:
        with _open(args.file) as stream:
            reader = _Reader(stream)
            report = audit(reader, args.field, timezone=args.timezone, **bounds)
    except OSError:
        print("timestamp-audit: error: cannot read input", file=sys.stderr)
        return 2
    except ValueError as error:  # includes LimitExceeded
        print(f"timestamp-audit: error: {error}", file=sys.stderr)
        return 2
    report = replace(report, malformed_lines=reader.malformed)
    sys.stdout.flush()
    sys.stdout.buffer.write(f"{report.to_json()}\n".encode())
    sys.stdout.buffer.flush()
    return int(args.fail_on_mixed and any(f.mixed for f in report.fields.values()))
