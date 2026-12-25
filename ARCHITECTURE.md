# Architecture

## Overview
GitPulse is a zero-dependency Python 3.10+ pre-commit quality gate, Pull Request analyzer, and release-note generator. It runs natively inside GitHub Actions, Git `pre-commit` hooks, or a local HTTP console.

## Package Layout

```text
src/gitpulse/
├── __init__.py          # Package version and .env loader
├── __main__.py          # `python -m gitpulse` entrypoint
├── cli.py               # Unified CLI (`serve`, `analyze`, `install-hook`, `pre-commit`, `sandbox`)
├── config.py            # Declarative TOML (`configs/default.toml`) + env settings
├── core/
│   ├── git_ops.py       # Repo validation, working-tree/PR diffing, commit/push, DAILY_LOG.md
│   └── checks.py        # Multi-language syntax/loop checks, secret scanner, test runner gate
├── providers/
│   └── summarizer.py    # Gemini -> Ollama -> deterministic summary + file reference validator
├── automation/
│   ├── runner.py        # GitHub Actions PR gate, idempotent PR comment upsert, hook installer
│   └── sandbox.py       # Sample repository fixture builder
└── web/
    ├── server.py        # ThreadingHTTPServer and JSON API
    └── static/
        └── index.html   # Local review dashboard
```

## Processing Pipeline
1. **Git Inspection (`core/git_ops.py`)**: Canonicalizes repository paths, skips binary files, handles unborn or detached `HEAD`, and extracts either working-tree diffs or `base_ref...HEAD` Pull Request diffs bounded by `max_diff_bytes`.
2. **Static, Secret & Test Gate (`core/checks.py`)**:
   - **Static Check**: Parses `.py` with `ast.parse`, `.json` with `json.loads`, and C-style languages (`.js/.ts/.jsx/.tsx/.c/.cpp/.go/.rs/.java`) via comment/string-safe brace/loop analysis and host compilers (`node --check`, `g++`/`gcc -fsyntax-only`, `gofmt -e`) when installed.
   - **Secret Guard**: Scans diff hunks and changed file contents using regex rules and Shannon entropy (`>= 3.7` bits/char), producing `masked_diff` with `[REDACTED_SECRET]` markers before external network calls.
   - **Test Gate**: Resolves and runs repository test suites (`pytest`, `unittest`, `npm test`, `cargo test`, `go test`) with strict timeout bounds.
3. **Summary & Citation Validation (`providers/summarizer.py`)**: Generates a structured commit subject, daily log summary, and risk notes from `masked_diff` and static metrics via Gemini REST API, falling back cleanly to local Ollama or deterministic diff-stat summaries, and strips any `cited_files` absent from the actual Git diff.
4. **Execution Modes (`automation/runner.py`, `web/server.py`)**: Posts/updates Pull Request comments via GitHub REST API, blocks unsafe merges/commits on non-zero exit codes, or serves an explicit human approval console locally.
