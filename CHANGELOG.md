# Changelog

## [1.0.0] - 2026-12-25
### Added
- Enterprise `src/gitpulse/` package structure (`core`, `providers`, `automation`, `web`, `config`, `cli`) with `pyproject.toml` and `configs/default.toml`.
- Multi-language static syntax, function symbol extraction, and nested-loop warnings (`Python`, `JavaScript`, `TypeScript`, `C/C++`, `Go`, `Rust`, `Java`, `JSON`).
- Multi-ecosystem test gate (`pytest`, `unittest`, `npm test`, `cargo test`, `go test`).
- Regex and Shannon entropy credential scanner with PEM-block redaction, `masked_diff` sanitization, and high-entropy secret enforcement on placeholder-named keys.
- Automated GitHub Actions workflow (`.github/workflows/ci.yml`), composite `action.yml`, idempotent PR comment upsert, `$GITHUB_STEP_SUMMARY`, and local `pre-commit` hook installer.
- Daily Achievement Tracker & Social Draft workflow (`digest` CLI, `/api/digest` & `/api/digest/approve`, `ACHIEVEMENTS.md` upsert, and automated daily GitHub Issue digest publisher).
- Local `ThreadingHTTPServer` two-tab review and daily achievement console with server-side pre-commit safety re-verification.
