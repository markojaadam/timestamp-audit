"""Dot-separated field paths with backslash escapes."""

from __future__ import annotations

_ESCAPABLE = frozenset(".[]\\")


def parse_path(path: str) -> tuple[str, ...]:
    """Split a field path into keys. Array segments (``[]``) are not supported."""
    segments: list[str] = []
    current: list[str] = []
    chars = iter(path)
    for char in chars:
        if char == "\\":
            escaped = next(chars, "")
            if escaped not in _ESCAPABLE:
                raise ValueError("field path has an invalid escape")
            current.append(escaped)
        elif char == ".":
            segments.append("".join(current))
            current = []
        elif char in "[]":
            raise ValueError("field paths must not contain unescaped '[' or ']'")
        else:
            current.append(char)
    segments.append("".join(current))
    if not all(segments):
        raise ValueError("field path has an empty segment")
    return tuple(segments)
