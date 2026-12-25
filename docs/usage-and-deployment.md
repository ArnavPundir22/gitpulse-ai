# 4. Usage, Deployment, CLI & HTTP API Guide

> [← AI Summary & Verification](ai-and-verification.md) · Next: [Tests & Verification Suite →](testing-and-verification.md)

GitPulse can be used in **three independent ways**: inside **GitHub Actions**, as an **automatic local `pre-commit` hook**, or via the **local web review console**.

---

## Mode 1: Automated GitHub Actions (Recommended for Teams)

### Option A — Directly in This Repository
[`.github/workflows/ci.yml`](../.github/workflows/ci.yml) triggers automatically on every `pull_request` and `push`:
- On **`push` to `main`**, `workflow_dispatch`, or daily `schedule`: Runs `./scripts/verify.sh` (all 38 tests) and `python3 -m gitpulse digest --repo . --post-issue --out ACHIEVEMENTS.md`—creating/updating today's **GitHub Issue** (`Daily Achievement Digest — YYYY-MM-DD`), writing the report to **Actions Job Summary**, and uploading `ACHIEVEMENTS.md` as an artifact.
- On **any `pull_request` or feature branch `push`**: Runs `./scripts/verify.sh` **and** `python3 -m gitpulse analyze --repo . --post-pr --report-out .gitpulse-report.json`:
  - Computes the diff against the target branch (`GITHUB_BASE_REF` / `pull_request.base.sha` / `before` SHA).
  - Writes a clean Markdown report to the GitHub Actions **Job Summary**.
  - On Pull Requests, creates or updates a single comment containing `<!-- gitpulse-report -->` (never creates duplicate spam comments across new commits).
  - Uploads `.gitpulse-report.json` (sanitized—no raw secrets) as a workflow artifact.
  - Exits with code `1` if `checks.blocked` is `True`, preventing accidental merges while preserving human control.

### Option B — Add GitPulse to ANY Other Repository
Drop `.github/workflows/gitpulse.yml` into any Python, JS/TS, C++, Go, Rust, or Java repository:

```yaml
name: GitPulse Automated PR Gate

on:
  pull_request:
    types: [opened, synchronize, reopened]

permissions:
  contents: read
  pull-requests: write

jobs:
  gitpulse:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout PR Code
        uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Run GitPulse Gate & Summary
        uses: ArnavPundir22/gitpulse-ai@main
        with:
          gemini_api_key: ${{ secrets.GEMINI_API_KEY }} # optional
          post_pr_comment: "true"
```

> **Setting the optional Gemini Secret:** On GitHub, go to **Repository Settings → Secrets and variables → Actions → New repository secret**, set Name = `GEMINI_API_KEY`, and paste your key. If omitted, GitPulse falls back seamlessly to deterministic diff-stat summaries.

---

## Mode 2: Automatic Local Git `pre-commit` Hook

Block secrets, syntax errors, and failing tests **before code ever becomes a Git commit** on your laptop:

```bash
# Install once inside any local Git repository
PYTHONPATH=src python3 -m gitpulse install-hook /path/to/your/repo

# Pass --force if replacing an existing non-GitPulse pre-commit hook
PYTHONPATH=src python3 -m gitpulse install-hook /path/to/your/repo --force
```

Once installed, running a normal `git commit -m "..."` inside that repository automatically invokes `gitpulse pre-commit`. If a secret leak, syntax error, or failing test is detected, the commit is aborted (`exit 1`) with clear error messages; nested-loop warnings print as non-blocking `[gitpulse WARN]` advisories.

---

## Mode 3: Local Web Review Console & Sandbox

<table>
  <tr>
    <th width="50%">Clean Pass State</th>
    <th width="50%">Blocked Secret State</th>
  </tr>
  <tr>
    <td><img src="assets/ui-clean-pass.png" alt="Clean Pass Web Console" width="100%" /></td>
    <td><img src="assets/ui-blocked-secret.png" alt="Blocked Secret Web Console" width="100%" /></td>
  </tr>
</table>

Use the monochrome web dashboard to inspect working-tree changes, edit AI-drafted commit messages, test `Offline Mode`, and record `DAILY_LOG.md` entries:

```bash
# 1. Optional: copy .env.example and add GEMINI_API_KEY
cp .env.example .env

# 2. Launch the web console (http://127.0.0.1:8765)
./run.sh
```

### Testing With the Built-In Sandbox
Generate an isolated sample Git repo (`.sandbox/`) with any of the 4 scenarios without touching real projects:

```bash
make sandbox SCENARIO=clean         # Valid Python change + passing tests
make sandbox SCENARIO=secret        # Hardcoded API key fixture
make sandbox SCENARIO=syntax        # Missing colon SyntaxError
make sandbox SCENARIO=failing_test  # Broken assertion causing test failure
```

Then enter `/path/to/gitpulse-ai/.sandbox` (or your repo path) in the Web Console and click **Scan Repository**.

### Approval Gate Actions
| Button | Backend Behavior |
|---|---|
| **Approve & Commit** | Re-runs `run_all_checks()` (returns `409` if blocked), runs `git add -A && git commit`, and appends to `DAILY_LOG.md`. |
| **Approve, Commit & Push** | Same as above, plus `git push -u <remote> <branch>` (or safe `dry_run` if no remote or detached `HEAD`). |
| **Save Log Only** | Writes an entry to `DAILY_LOG.md` without modifying Git history. |
| **Reject** | Leaves the working tree and `DAILY_LOG.md` completely untouched. |

### Tab 2: Daily Achievements & Social Drafts
Switch to **2. Daily Achievements & Social Drafts** inside the Web Console to aggregate recent commits (`24 hours ago`, `7 days ago`, or `all`) and `DAILY_LOG.md` entries into editable **LinkedIn**, **X / Twitter** (`<= 280` chars), and **Team Standup** drafts—then copy or click **Approve & Save `ACHIEVEMENTS.md`**.

---

## Complete CLI Reference

Install locally with `make install` (creates the `gitpulse` command) or invoke via `PYTHONPATH=src python3 -m gitpulse`:

```text
gitpulse serve [--host 127.0.0.1] [--port 8765] [--repo /path/to/repo]
gitpulse analyze [--repo .] [--base main] [--offline] [--post-pr] [--report-out FILE]
gitpulse digest [--repo .] [--since "24 hours ago"] [--limit 25] [--offline] [--post-issue] [--out ACHIEVEMENTS.md]
gitpulse pre-commit [--repo .]
gitpulse install-hook [REPO] [--force]
gitpulse sandbox [--scenario clean|secret|syntax|failing_test] [--dir .sandbox]
```

---

## HTTP JSON API Reference

| Method & Path | Purpose | Request Body / Response |
|---|---|---|
| `GET /` | Serves the single-page UI | `200 text/html` |
| `GET /api/health` | Health & default repo info | `{"status": "ok", "service": "gitpulse", "version": "1.0.0", "default_repo": "..."}` |
| `POST /api/scan` | Scans repo + checks + summary | Body: `{"repo_path"?: str, "offline"?: bool}` → `200` JSON (`snapshot`, `checks`, `summary`) with masked diff |
| `POST /api/approve` | Enforces gate & executes action | Body: `{"repo_path"?: str, "action": "commit"\|"commit_push"\|"log_only"\|"reject", "commit_msg"?: str, "daily_update"?: str, "cited_files"?: list, "risk_notes"?: list}` → `200` or `409 checks_blocked` |
| `POST /api/digest` | Collects daily commits & logs | Body: `{"repo_path"?: str, "since"?: str, "offline"?: bool}` → `200` JSON (`achievements`, `digest`, `markdown`) |
| `POST /api/digest/approve` | Saves or rejects social drafts | Body: `{"repo_path"?: str, "action": "save"\|"reject", "daily_summary"?: str, "linkedin_post"?: str, "x_post"?: str, "standup_note"?: str}` → `200` (`ACHIEVEMENTS.md`) |

---

## Configuration Reference (`configs/default.toml` & `.env`)

Environment variables override values from [`configs/default.toml`](../configs/default.toml):

| Variable / Key | Default | Description |
|---|---|---|
| `GEMINI_API_KEY` | *(empty)* | Optional Google Gemini API key (read from env / `.env` only). |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model ID for Tier 1 summaries. |
| `OLLAMA_URL` | `http://127.0.0.1:11434/api/generate` | Local Ollama endpoint for Tier 2 fallback. |
| `OLLAMA_MODEL` | `llama3.2:3b` | Ollama model name. |
| `GITPULSE_HOST` / `GITPULSE_PORT` | `127.0.0.1` / `8765` | Local HTTP bind address and port. |
| `GITPULSE_REPO` | Current working directory | Default repository path prefilled in the Web UI. |
| `GITPULSE_CONFIG` | `configs/default.toml` | Custom TOML configuration file path. |
| `max_diff_bytes` | `24000` | Maximum UTF-8 bytes of unified diff retained in snapshots. |
| `secret_entropy_threshold` / `secret_min_len` | `3.7` / `20` | Shannon entropy threshold (bits/char) and minimum token length. |
| `test_timeout_sec` | `30` | Maximum execution time allowed for repository test suites. |
