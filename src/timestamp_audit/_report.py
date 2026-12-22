"""Result objects."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FieldReport:
    """Findings for one field path."""

    counts: dict[str, int]
    numeric_strings: int
    dst_ambiguous: int
    dst_nonexistent: int
    mixed: bool
    earliest: str | None
    latest: str | None
    examples: dict[str, tuple[int, ...]]


@dataclass(frozen=True)
class TimestampReport:
    """Result of :func:`timestamp_audit.audit`."""

    records: int
    malformed_lines: int
    fields: dict[str, FieldReport]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-compatible copy of the report."""
        return {
            "schema_version": 1,
            "tool": "timestamp-audit",
            "records": self.records,
            "malformed_lines": self.malformed_lines,
            "fields": {
                name: {
                    "counts": dict(field.counts),
                    "numeric_strings": field.numeric_strings,
                    "dst_ambiguous": field.dst_ambiguous,
                    "dst_nonexistent": field.dst_nonexistent,
                    "mixed": field.mixed,
                    "earliest": field.earliest,
                    "latest": field.latest,
                    "examples": {k: list(v) for k, v in field.examples.items()},
                }
                for name, field in self.fields.items()
            },
        }

    def to_json(self) -> str:
        """Serialize the report deterministically."""
        return json.dumps(
            self.to_dict(), sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False
        )
