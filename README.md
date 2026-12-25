<div align="center">

<img src="docs/assets/hero-banner.svg" alt="GitPulse Banner" width="100%" />

# GitPulse

**Automated Pull Request Gate, Pre-Commit Security Scanner & Release Summarizer**

[![CI](https://github.com/ArnavPundir22/gitpulse-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/ArnavPundir22/gitpulse-ai/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-000000?style=flat-square&logo=python&logoColor=white)
![Zero Dependencies](https://img.shields.io/badge/Runtime_Deps-Zero_(Stdlib)-18181b?style=flat-square)
![Tests](https://img.shields.io/badge/Tests-37_Passing-111111?style=flat-square)
![License: MIT](https://img.shields.io/badge/License-MIT-3f3f46?style=flat-square)

*Catch leaked API keys, syntax errors, slow nested loops, and failing tests automatically—before code is ever committed or merged.*

[**Quick Start**](#-quick-start-pick-your-mode) · [**How It Works**](#-how-it-works) · [**Interactive Examples**](#-interactive-previews--reference) · [**Full Documentation**](docs/index.md)

</div>

---

## Why GitPulse?

Most commit helpers either trust AI prompts blindly or let credentials and broken tests slip into Git history. GitPulse runs **deterministic verification first**, **summarization second**, and keeps **human approval in control**.

| Without GitPulse | With GitPulse |
|---|---|
| Leaked `sk-`, `AKIA`, `ghp_`, or `.env` keys get pushed to GitHub | **Regex + Shannon Entropy (`>= 3.7` bits/char)** blocks commits & masks keys (`[REDACTED_SECRET]`) before any API call |
| Broken syntax or failing tests waste CI/reviewer time | **Multi-language syntax + test gate** stops unsafe commits and PR merges with exact file & line numbers |
| Whole repositories dumped into LLM prompts | Only sanitized `masked_diff` + AST stats leave the host, and **invalid file citations are filtered out** |
| Needs heavy Docker containers or third-party pip trees | **100% Python 3.10+ standard library**—zero external runtime dependencies, works in CI and offline locally |

---

## How It Works

![GitPulse 5-Stage Pipeline](docs/assets/pipeline-diagram.svg)

```mermaid
flowchart LR
    A["Git Event<br/>PR / Hook / Web UI"] --> B["1. Git Snapshot<br/>base...HEAD or working tree"]
    B --> C["2. Static &amp; Loop Check<br/>AST · Brace Parser · Compilers"]
    C --> D["3. Secret Guard<br/>Regex · Entropy · Redaction"]
    D --> E["4. Test Gate<br/>pytest · unittest · npm · cargo · go"]
    E --> F["5. 3-Tier Summary<br/>Gemini -> Ollama -> Deterministic"]
    F --> G{"Safe to Proceed?"}
    G -- Blocked --> H["Block Commit / PR Merge<br/>+ Post Redacted Findings"]
    G -- Passed --> I["Human Approval<br/>Merge PR / Commit &amp; DAILY_LOG.md"]
```

---

## Quick Start (Pick Your Mode)

### 1. Use in Any GitHub Repository (Automated CI)
Add `.github/workflows/gitpulse.yml` to any repo—runs automatically on every Pull Request, posts/updates a single review comment, and blocks unsafe merges:

```yaml
name: GitPulse Gate
on: [pull_request]

permissions:
  contents: read
  pull-requests: write
  issues: write

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: ArnavPundir22/gitpulse-ai@main
        with:
          gemini_api_key: ${{ secrets.GEMINI_API_KEY }} # optional; falls back cleanly if omitted
```

In this repository, `.github/workflows/ci.yml` also runs a **Daily Achievement & Social Digest** on `main` pushes, manual `workflow_dispatch`, and daily `schedule`—posting/updating a structured **GitHub Issue** (`Daily Achievement Digest — YYYY-MM-DD`), rendering the report in **Actions Job Summary**, and uploading `ACHIEVEMENTS.md` as an artifact.

### 2. Automatic Local `pre-commit` Hook (Before You Commit)
```bash
git clone https://github.com/ArnavPundir22/gitpulse-ai.git && cd gitpulse-ai
PYTHONPATH=src python3 -m gitpulse install-hook /path/to/your/repo
```

### 3. Local Web Review Console (With Offline Support)
```bash
cp .env.example .env   # optional: add GEMINI_API_KEY
./run.sh               # opens http://127.0.0.1:8765
```

---

## Interactive Previews & Reference

### Local Web Review Console — Live Captures

<table>
  <tr>
    <th width="50%">Clean Feature — Ready to Commit (<code>PASS</code>)</th>
    <th width="50%">Secret Leak — Blocked &amp; Redacted (<code>COMMIT BLOCKED</code>)</th>
  </tr>
  <tr>
    <td><img src="docs/assets/ui-clean-pass.png" alt="GitPulse Web Console Clean Pass" width="100%" /></td>
    <td><img src="docs/assets/ui-blocked-secret.png" alt="GitPulse Web Console Blocked Secret" width="100%" /></td>
  </tr>
</table>

<details>
<summary><strong>Preview: What GitPulse Posts on a Pull Request (BLOCKED vs PASS)</strong></summary>

When a PR contains a leaked key, syntax mistake, or nested loop, GitPulse masks the secret locally and posts an actionable summary (updating the same comment when you push fixes):

```markdown
## GitPulse Check Report — BLOCKED

- Branch / Target: feat/checkout (vs main)
- Changed Files: 1 | Summary Provider: gemini
- Static & Syntax Check: PASS (1 code/config file(s), 1 nested-loop warning(s))
- Secret & Entropy Gate: BLOCKED (2 finding(s))
- Test Gate (unittest): PASS

### Blocking Findings
- Secret leak detected (2 finding(s) in orders.py).

### Release & Change Summary
- Suggested Subject: Add duplicate order check in orders.py
- Summary: Added duplicate order filtering in orders.py with nested loop comparison.

### Complexity Warnings
- orders.py:6 — Nested loop (depth 2, potential O(n^2)) in find_pairs at orders.py:6

### Redacted Secret Findings
- orders.py:2 — sk_api_key (sk-****)

Verified File References: orders.py
```

Once the secret is removed and tests pass, pushing a fix automatically flips the same PR comment to **PASS** for human merge.

</details>

<details>
<summary><strong>Supported Languages, Compilers &amp; Test Suites</strong></summary>

| Ecosystem | Static & Syntax Inspection | Test Runner Auto-Detection |
|---|---|---|
| **Python** (`.py`) | Built-in `ast.parse` DFS (exact `SyntaxError` line #, function symbols, `O(n^d)` loops) | `.venv/bin/pytest`, `pytest`, `unittest` |
| **JavaScript / TypeScript** (`.js`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.jsx`) | Comment/regex-aware brace & loop analyzer + `node --check` (when Node is installed) | `npm test --silent` (via `package.json`) |
| **C / C++** (`.c`, `.cc`, `.cpp`, `.cxx`, `.h`, `.hpp`) | Comment/string-aware brace & loop analyzer + `g++`/`gcc -fsyntax-only` | — |
| **Go / Rust / Java** (`.go`, `.rs`, `.java`) | Comment/string-aware brace & loop analyzer + `gofmt -e` for `.go` | `go test ./...` / `cargo test --quiet` |
| **JSON** (`.json`) | Built-in `json.loads` line/column validation | — |

</details>

<details>
<summary><strong>CLI Commands &amp; Sandbox Practice Scenarios</strong></summary>

Install the `gitpulse` command (`make install`) or run with `PYTHONPATH=src python3 -m gitpulse`:

```bash
# Analyze a branch/PR diff and print or post Markdown report
python3 -m gitpulse analyze --repo . --base main [--post-pr] [--offline] [--report-out .gitpulse-report.json]

# Generate daily achievement digest & social media drafts (Issue + ACHIEVEMENTS.md)
python3 -m gitpulse digest --repo . --since "24 hours ago" [--post-issue] [--offline] [--out ACHIEVEMENTS.md]

# Install or run automatic pre-commit checks
python3 -m gitpulse install-hook /path/to/repo [--force]
python3 -m gitpulse pre-commit --repo /path/to/repo

# Create a safe local sandbox repo for testing scenarios
make sandbox SCENARIO=clean         # valid feature + passing tests
make sandbox SCENARIO=secret        # credential leak fixture
make sandbox SCENARIO=syntax        # Python SyntaxError fixture
make sandbox SCENARIO=failing_test  # broken unit test fixture

# Launch local review dashboard (http://127.0.0.1:8765)
./run.sh
```

</details>

<details>
<summary><strong>Local HTTP JSON API Endpoints</strong></summary>

| Method & Route | Description |
|---|---|
| `GET /` | Serves the zero-dependency monochrome review console (`index.html`). |
| `GET /api/health` | Returns service status, version (`1.0.0`), and default repository path. |
| `POST /api/scan` | Accepts `{"repo_path"?: str, "offline"?: bool}`. Returns snapshot (with `masked_diff`), check results, and summary. |
| `POST /api/approve` | Accepts `{"repo_path"?: str, "action": "commit"\|"commit_push"\|"log_only"\|"reject", "commit_msg"?: str, "daily_update"?: str}`. Re-runs safety checks server-side (returning `409` if blocked) before committing, pushing, or updating `DAILY_LOG.md`. |
| `POST /api/digest` | Accepts `{"repo_path"?: str, "since"?: str, "offline"?: bool}`. Collects recent Git commits and `DAILY_LOG.md` entries and drafts LinkedIn, X, and standup summaries. |
| `POST /api/digest/approve` | Accepts `{"repo_path"?: str, "action": "save"\|"reject", "daily_summary"?: str, "linkedin_post"?: str, "x_post"?: str, "standup_note"?: str}`. Writes approved drafts to `ACHIEVEMENTS.md`. |

</details>

<details>
<summary><strong>Configuration &amp; Verification Commands</strong></summary>

- Declarative defaults live in [`configs/default.toml`](configs/default.toml) and can be overridden via `.env` or environment variables (`GEMINI_API_KEY`, `GEMINI_MODEL`, `OLLAMA_URL`, `OLLAMA_MODEL`, `GITPULSE_HOST`, `GITPULSE_PORT`).
- Run the full verification suite (`py_compile`, `bash -n`, and all **37 unit & integration tests** under `-W error::ResourceWarning`):

```bash
./scripts/verify.sh
```

</details>

---

## Documentation Navigator

Explore the complete multi-page documentation inside [`docs/`](docs/index.md):

| Page | Covers |
|---|---|
| **[Docs Home](docs/index.md)** | 30-second overview, navigation, and plain-English glossary |
| **[1. System Architecture](docs/architecture.md)** | Component diagram, package layout, and zero-dependency design |
| **[2. Workflow & Deterministic Checks](docs/workflow-and-checks.md)** | Git diffing, Python AST DFS, brace tokenizer, Shannon entropy math, and test gates |
| **[3. AI Summary & Verification](docs/ai-and-verification.md)** | Gemini → Ollama → Deterministic fallback, masked prompts, and citation validation |
| **[4. Usage, Deployment & API](docs/usage-and-deployment.md)** | GitHub Actions setup, `pre-commit` hooks, Web Console, CLI, and REST API |
| **[5. Tests & Verification Suite](docs/testing-and-verification.md)** | Detailed breakdown of all 37 unit and integration tests across 5 suites |

---

<div align="center">

Built with Python standard library · [Architecture](ARCHITECTURE.md) · [Security Policy](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [MIT License](LICENSE)

</div>
