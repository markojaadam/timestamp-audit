# Changelog

This project follows [Semantic Versioning](https://semver.org). Before 1.0, minor releases may break the API.

## 0.1.3 - 2026-12-24

- Package metadata: added links to the repository, issues and changelog. No code changes.

## 0.1.2 - 2026-12-24

- README: fixed two line breaks that showed up as literal text.

## 0.1.1 - 2026-12-22

- Fixed: malformed date-times accepted by `fromisoformat` are now `invalid`. Examples:
  `2024-01-01+01:00` (was `iso_naive` 01:00), `2024-01-01T10:00:00xZ` (was `iso_aware`),
  a trailing NUL, and `24:00` or an empty fraction, which depended on the Python version.
- Fixed: a closed pipe, full disk or closed standard stream now exits 2 with a short message,
  not 1 or 120 with a traceback. Internal errors exit 2.
- Fixed: a very long line with repeated carriage returns could be read as two records.
- README: `earliest` and `latest` are derived from record values.

## 0.1.0 - 2026-12-22

- Initial release: `audit()`, `TimestampReport`, `FieldReport`, `LimitExceeded` and the
  `timestamp-audit` command for JSONL input.
