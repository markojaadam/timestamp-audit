"""Command line interface: JSONL in, JSON report out."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterator, Sequence
from contextlib import contextmanager, suppress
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
            # A full read without a newline is only the start of a longer line.
            truncated = len(line) == limit and not line.endswith(b"\n")
            if first:
                line = line.removeprefix(b"\xef\xbb\xbf")
                first = False
            content = line.rstrip(b"\r\n")
            if truncated or len(content) > MAX_LINE_BYTES:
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
        if sys.stdin is None:
            raise OSError("standard input is closed")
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


def _discard(stream: IO[str] | None) -> None:
    """Point a broken stream at devnull so that the flush at exit cannot fail again."""
    if stream is None:
        return
    with suppress(OSError, ValueError):
        devnull = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull, stream.fileno())
        finally:
            os.close(devnull)


def _fail(message: str) -> int:
    if sys.stderr is not None:  # print(file=None) would write to standard output
        try:
            print(f"timestamp-audit: error: {message}", file=sys.stderr, flush=True)
        except OSError:
            _discard(sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line interface and return its exit code."""
    try:
        return _run(argv)
    except Exception as error:  # an internal error must not look like a finding (exit 1)
        return _fail(f"internal error ({type(error).__name__})")


def _run(argv: Sequence[str] | None) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:  # --help or a usage error
        try:
            if sys.stdout is not None:
                sys.stdout.flush()
        except OSError:
            _discard(sys.stdout)
            raise SystemExit(2) from stop
        raise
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
        return _fail("cannot read input")
    except ValueError as error:  # includes LimitExceeded
        return _fail(str(error))
    report = replace(report, malformed_lines=reader.malformed)
    if sys.stdout is None:
        return _fail("cannot write output")
    try:
        sys.stdout.flush()
        sys.stdout.buffer.write(f"{report.to_json()}\n".encode())
        sys.stdout.buffer.flush()
    except OSError:
        _discard(sys.stdout)
        return _fail("cannot write output")
    return int(args.fail_on_mixed and any(f.mixed for f in report.fields.values()))
