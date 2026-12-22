# timestamp-audit

Diagnose mixed timestamp representations in structured records.

One field often carries ISO 8601 strings, epoch seconds and epoch milliseconds, with and without
time zones. `timestamp-audit` classifies every value of a field and reports what it finds. It does
not convert values, and it reports ambiguity instead of coercing it.

## Install

    pip install timestamp-audit

Python 3.11 or newer. On Windows, `tzdata` is installed as a dependency.

## Quickstart

```python
from timestamp_audit import audit

records = [
    {"event": {"at": 1700000000}},
    {"event": {"at": "1700000000000"}},
    {"event": {"at": "2025-10-26T02:30:00"}},
    {"event": {}},
]
report = audit(records, ["event.at"], timezone="Europe/Budapest")
field = report.fields["event.at"]

assert field.mixed
assert field.counts["epoch_s"] == 1
assert field.counts["epoch_ms"] == 1
assert field.counts["iso_naive"] == 1
assert field.counts["missing"] == 1
assert field.numeric_strings == 1
assert field.dst_ambiguous == 1
assert field.examples["epoch_ms"] == (1,)
```

`report.to_dict()` and `report.to_json()` give the same data in JSON form.

## Command line

    timestamp-audit FILE|- --field F [--field G] [--timezone Z]
                    [--min-date D] [--max-date D] [--fail-on-mixed]

Input is JSONL, one object per line; `-` reads standard input. The JSON report goes to standard
output. `--min-date` and `--max-date` need `Z` or an offset, for example `1970-01-01Z`.

| Exit code | Meaning |
|---|---|
| 0 | Report written |
| 1 | `--fail-on-mixed` was given and at least one field is mixed |
| 2 | Usage error, unreadable input, unwritable output (such as a closed pipe), record limit exceeded, or internal error |

Lines that are not UTF-8 JSON objects, and lines longer than 1,000,000 bytes, are counted in
`malformed_lines` and skipped. So are lines that Python's `json` module cannot load, such as\nextremely deep nesting or integers beyond the interpreter's digit limit (4300 by default). Blank lines are ignored. A leading byte order mark is removed.

## Library

```
audit(records, fields, *, min_date=1990-01-01Z, max_date=2100-01-01Z,
      timezone=None, max_examples=5, max_records=1_000_000) -> TimestampReport
```

`fields` are dot-separated object keys. Escape a literal `.`, `[`, `]` or `\` with `\`. Array
segments (`[]`) are rejected. A path that runs into a non-object counts as `missing`.
`min_date` and `max_date` must be timezone-aware; both limits are inclusive.

## Classification

Each record gets exactly one category per field.

| Category | Meaning |
|---|---|
| `missing` | Key absent |
| `null` | Value is `None` |
| `epoch_s`, `epoch_ms`, `epoch_us` | A number that is in range in exactly that unit |
| `epoch_ambiguous` | A number that is in range in more than one unit |
| `iso_aware` | ISO date-time with `Z` or an offset |
| `iso_naive` | ISO date-time without a zone |
| `iso_date` | `YYYY-MM-DD` |
| `out_of_range` | A number or ISO value outside the date range |
| `invalid` | Anything else, including booleans, NaN, infinity and unparsable strings |

* Numbers are `int`, `float`, or strings of ASCII digits with an optional `-` and decimal part.
  Such strings are also counted in `numeric_strings`, so `"20240101"` is a number, not a date.
* Strings that start with `YYYY-MM-DD` are parsed with the standard library `fromisoformat`
  methods. Naive and date-only values are compared with the range as if they were UTC.
* A date-time is `YYYY-MM-DD`, one separator character (not a digit, `+`, `-` or NUL), then
  `HH`, `HH:MM`, `HH:MM:SS` (or without colons), optional fraction on the seconds, and an optional
  `Z` or numeric offset, with at most one space before it. Hours are `00`-`23`. Anything else is
  `invalid`, so `2024-01-01+01:00` is not read as 01:00.
* A date range that includes 1970-01-01 makes many numbers ambiguous. With
  `min_date=1960-01-01Z`, `-100` fits all three units.

## Report fields

`TimestampReport`:

| Field | Meaning |
|---|---|
| `records` | Records audited |
| `malformed_lines` | Skipped input lines (command line only; 0 from `audit`) |
| `fields` | One `FieldReport` per requested path |

`FieldReport` (all values are counts, not ratios):

| Field | Meaning |
|---|---|
| `counts` | Records per category, zeros included; sums to `records` |
| `numeric_strings` | Records whose value is a numeric string, in any category |
| `dst_ambiguous` | `iso_naive` values that occur twice in `timezone` |
| `dst_nonexistent` | `iso_naive` values that are skipped in `timezone` |
| `mixed` | At least two of `epoch_s`, `epoch_ms`, `epoch_us`, `iso_aware`, `iso_naive`, `iso_date` occur |
| `earliest`, `latest` | UTC range of unambiguous epoch and aware values, else `null` |
| `examples` | Zero-based record indexes for `epoch_ambiguous`, `out_of_range`, `invalid`, and for every category when `mixed` |

Reports do not copy record values, but `earliest` and `latest` are the extreme instants found in\nthe data, normalized to UTC. Reports also contain the field paths you passed. On the command line,
record indexes count parsed records only, so they differ from line numbers after a blank or
malformed line.

## Limitations

* No conversion output.
* No guessed time zone. `timezone` is only used to check naive date-times for DST gaps and folds.
* No universal unit inference: units are decided only by the date range, and only seconds,
  milliseconds and microseconds are considered.
* No locale date formats.
* Parsing relies on `fromisoformat`, whose behavior can differ between Python versions.
* DST results depend on the installed time zone database.

## Alternatives

* pandas `to_datetime` and `dateutil` parse values into datetimes.
* `time-decode` and `epoch_analyzer` decode individual timestamp values.

`timestamp-audit` classifies a whole field across records.

## Complexity and limits

One pass over the input, O(records × fields) time. Memory grows with the number of fields and
`max_examples`, not with the number of records. More than `max_records` records raises
`LimitExceeded`; the command line uses the default of 1,000,000.
