# 1. System Architecture

> [Back to Docs Home](index.md) · Next: [Workflow & Checks Deep Dive →](workflow-and-checks.md)

GitPulse is structured as a modular, installable Python package (`src/gitpulse/`) built exclusively on the **Python 3.10+ standard library**. Every interface—**GitHub Actions**, **Git `pre-commit` hooks**, **CLI**, and the **Local Web Console**—calls the exact same core pipeline.

---

## High-Level Architecture

![GitPulse Package Architecture](assets/architecture-map.svg)

```mermaid
flowchart TB
    subgraph Entrypoints["Execution Modes (All Share One Core)"]
        A["GitHub Actions<br/>(.github/workflows/ci.yml &amp; action.yml)"]
        B["Local Git Hook<br/>(gitpulse pre-commit)"]
        C["Web Review Console<br/>(gitpulse serve -> index.html)"]
        D["CLI Tool<br/>(analyze &amp; digest)"]
    end

    subgraph Core["src/gitpulse/core/"]
        G["git_ops.py<br/>Repo validation, diffing,<br/>commit/push, DAILY_LOG.md"]
        K["checks.py<br/>Multi-lang syntax &amp; loops,<br/>secret masking, test gate"]
    end

    subgraph Providers["src/gitpulse/providers/"]
        S["summarizer.py<br/>Gemini Flash -> Ollama -> Deterministic<br/>+ Verified File References"]
    end

    subgraph Outputs["Automated Actions &amp; Human Gate"]
        O1["PR Comment / Job Summary / Artifact"]
        O2["Block Unsafe Commit / Merge (exit 1 / 409)"]
        O3["Approved Git Commit, Push &amp; DAILY_LOG.md"]
    end

    A --> G
    B --> G
    C --> G
    D --> G
    G --> K --> S
    S --> O1
    K --> O2
    C --> O3
```

---

## Why Zero External Runtime Dependencies?

GitPulse uses **only Python's standard library** (`ast`, `subprocess`, `http.server`, `urllib.request`, `json`, `math`, `re`, `tomllib`, `unittest`):

| Benefit | Why It Matters in Practice |
|---|---|
| **Instant CI Startup** | GitHub Actions runners do not waste time running `pip install` or compiling native C packages on every Pull Request. |
| **Zero Dependency Rot** | Works out of the box on Python `3.10` through `3.14+` across Linux, macOS, and Windows without version conflicts. |
| **Tiny Disk & RAM Footprint** | Runs comfortably on standard laptops without Docker, GPUs, or heavy databases. |
| **Strict Security Surface** | Zero third-party transitive packages means zero third-party supply-chain risk when scanning secrets. |

---

## Complete Repository Map

```text
gitpulse-ai/
├── .github/workflows/ci.yml            # Runs verification suite + automated PR/branch gate in CI
├── action.yml                          # Composite GitHub Action entrypoint for any external repo
├── configs/default.toml                # Declarative defaults (host, port, diff limit, thresholds, models)
├── docs/                               # Multi-page technical & user documentation
├── scripts/verify.sh                   # One-command syntax check + full test runner
├── pyproject.toml                      # PEP 621 package metadata & `gitpulse` console script
├── Makefile                            # Developer shortcuts (`make test`, `make verify`, `make serve`)
├── run.sh                              # Local web dashboard launcher
└── src/gitpulse/
    ├── __init__.py                     # Package version (`1.0.0`) & `.env` loader (`load_dotenv`)
    ├── __main__.py                     # Enables `python -m gitpulse`
    ├── cli.py                          # CLI router (`serve`, `analyze`, `digest`, `pre-commit`, `install-hook`, `sandbox`)
    ├── config.py                       # `Settings` dataclass & `load_settings()` TOML + env loader
    ├── core/
    │   ├── git_ops.py                  # Git safety checks, diffs, commit/push, `DAILY_LOG.md`, `ACHIEVEMENTS.md`
    │   └── checks.py                   # Static/AST checks, secret/entropy guard, test gate
    ├── providers/
    │   └── summarizer.py               # 3-tier commit & achievement summary engine + citation checks
    ├── automation/
    │   ├── runner.py                   # GitHub Actions PR report, daily Issue digest upsert, hook installer
    │   └── sandbox.py                  # Resettable `.sandbox/` fixture repository builder
    └── web/
        ├── server.py                   # `ThreadingHTTPServer` & REST API (`/api/scan`, `/api/approve`, `/api/digest`, `/api/digest/approve`)
        └── static/index.html           # Zero-dependency monochrome two-tab review & achievement console
```

---

## Module-by-Module Responsibilities

### 1. Configuration & Entrypoints (`__init__.py`, `config.py`, `cli.py`)
- **`load_dotenv()`**: Reads `.env` from the current working directory or project root without overwriting already-exported environment variables.
- **`load_settings()`**: Reads `configs/default.toml` (via stdlib `tomllib`), merges environment overrides (`GITPULSE_HOST`, `GITPULSE_PORT`, `GEMINI_MODEL`, `OLLAMA_URL`, `OLLAMA_MODEL`), and returns an immutable `Settings` object.
- **`cli.py`**: Unifies all 5 operational modes under one `gitpulse` command.

### 2. Core Git Engine (`core/git_ops.py`)
- **`validate_repo()`**: Rejects null bytes, missing folders, symlinks escaping the root, or non-Git directories; resolves the true Git top-level worktree (`git rev-parse --show-toplevel`).
- **`get_repo_snapshot()`**: Works in two modes:
  - **Working Tree Mode** (`base_ref=None`): Combines staged changes, unstaged edits, and untracked text previews (including unborn `HEAD` and detached `HEAD` states).
  - **Pull Request / Branch Diff Mode** (`base_ref="main"` / `"origin/main"` / commit SHA): Uses `git merge-base` (`base...HEAD`) and `git diff --name-status -z` to inspect only files changed in the PR or branch.
- **`commit_and_push()`**: Stages changes (`git add -A`), commits, and pushes cleanly—falling back to `dry_run` if no remote exists or `HEAD` is detached.
- **`append_daily_log()`**: Appends timestamped Markdown entries with branch, commit SHA, summary, cited files, and risk notes to `DAILY_LOG.md`.

### 3. Static, Security & Test Engine (`core/checks.py`)
- **`run_ast_checks()`**: Validates syntax, maps added lines to changed function names, and warns on nested loops (`depth >= 2`).
- **`scan_secrets_and_mask()`**: Runs regex rules + Shannon entropy scanning across diffs and changed file contents, masking all detected secrets into `masked_diff`.
- **`run_test_gate()`**: Detects and executes the repository's native test runner with timeout protection.
- **`run_all_checks()`**: Runs all three gates and computes `blocked` + `block_reasons`.

### 4. Summary & Automation Layers (`providers/summarizer.py`, `automation/runner.py`, `web/server.py`)
- **`summarize_changes()`**: Generates structured JSON (`commit_msg`, `daily_update`, `cited_files`, `risk_notes`) using only `masked_diff` and static stats, then strips any invalid `cited_files`.
- **`run_ci_analysis()`**: Orchestrates PR/branch diffs in CI, writes `$GITHUB_STEP_SUMMARY` and `.gitpulse-report.json`, and creates/updates a single PR comment (`<!-- gitpulse-report -->`).
- **`GitPulseHandler`**: Serves `index.html`, enforces server-side re-verification inside `POST /api/approve`, and exposes `POST /api/digest` and `POST /api/digest/approve` for achievement rollups and `ACHIEVEMENTS.md` persistence.
