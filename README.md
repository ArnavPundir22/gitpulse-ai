# GitPulse

Automated pre-commit quality gate, multi-language static/secret analyzer, and Pull Request summary tool. Runs automatically on **GitHub Actions**, via local **Git `pre-commit` hooks**, or through a **local web review console** using Python 3.10+ standard library with zero mandatory runtime dependencies.

## Features

- **Automated GitHub Actions Gate**: Triggers on every `pull_request` or branch `push`, posts or updates a single Markdown review comment (`<!-- gitpulse-report -->`), writes `$GITHUB_STEP_SUMMARY`, exports `.gitpulse-report.json`, and fails the check when secrets, syntax errors, or test failures are found.
- **Native Git `pre-commit` Hook**: Automatically checks staged/working changes before `git commit` completes.
- **Multi-Language Static Checks**: Syntax validation, changed function detection, and nested-loop complexity warnings (`O(n^d)`) across Python, JavaScript/TypeScript, C/C++, Go, Rust, Java, and JSON.
- **Credential & Entropy Scanner**: Detects API keys, URL credentials, `.env` secrets, PEM private key blocks, and high-entropy tokens (`>= 3.7` bits/char), redacting them locally (`[REDACTED_SECRET]`) prior to any external API request.
- **Multi-Ecosystem Test Gate**: Auto-detects and runs `pytest`, `unittest`, `npm test`, `cargo test`, and `go test`.
- **Resilient Summary Providers**: Uses Gemini Flash REST API when `GEMINI_API_KEY` is configured, with automatic fallback to local Ollama or deterministic `git diff --stat` summaries, and filters out invalid file citations.

## Repository Structure

```text
├── .github/workflows/ci.yml   # Automated CI and PR review workflow
├── action.yml                 # Composite GitHub Action for external repositories
├── configs/default.toml       # Default runtime thresholds and provider settings
├── docs/operations.md         # Setup and deployment guide
├── scripts/verify.sh          # Full syntax and test verification script
├── src/gitpulse/              # Installable Python package (core, providers, automation, web)
├── tests/                     # Unit and integration test suites
├── Makefile                   # Common dev, test, lint, and serve targets
└── run.sh                     # Local dashboard launcher
```

## Quick Start

### 1. Run Verification Suite
```bash
./scripts/verify.sh
```

### 2. Automatic GitHub Actions (Zero Local Server)
Add `GEMINI_API_KEY` (optional) under **Settings → Secrets and variables → Actions** in your GitHub repository. Every Pull Request and branch push automatically triggers [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

To reuse GitPulse in any external repository:
```yaml
- uses: ArnavPundir22/gitpulse-ai@main
  with:
    gemini_api_key: ${{ secrets.GEMINI_API_KEY }}
```

### 3. Automatic Local Pre-Commit Hook
```bash
PYTHONPATH=src python3 -m gitpulse install-hook /path/to/your/repo
```

### 4. Local Review Console (Optional)
```bash
cp .env.example .env   # optional: add GEMINI_API_KEY
./run.sh               # opens server on http://127.0.0.1:8765
```

See [docs/operations.md](docs/operations.md) for detailed configuration and troubleshooting.
