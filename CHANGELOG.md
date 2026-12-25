# Changelog

## [1.0.0] - 2026-12-25
### Added
- Enterprise `src/gitpulse/` package structure (`core`, `providers`, `automation`, `web`, `config`, `cli`) with `pyproject.toml` and `configs/default.toml`.
- Multi-language static syntax, function symbol extraction, and nested-loop warnings (`Python`, `JavaScript`, `TypeScript`, `C/C++`, `Go`, `Rust`, `Java`, `JSON`).
- Multi-ecosystem test gate (`pytest`, `unittest`, `npm test`, `cargo test`, `go test`).
- Regex and Shannon entropy credential scanner with PEM-block redaction and `masked_diff` sanitization.
- Automated GitHub Actions workflow (`.github/workflows/ci.yml`), composite `action.yml`, idempotent PR comment upsert, `$GITHUB_STEP_SUMMARY`, and local `pre-commit` hook installer.
- Local `ThreadingHTTPServer` review console and JSON API with pre-commit safety re-verification.
