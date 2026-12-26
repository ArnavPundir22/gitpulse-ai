![GitPulse Banner](assets/hero-banner.svg)

# GitPulse Documentation

Welcome to the **GitPulse** documentation hub. Everything here is written in clear, plain English—whether you are using GitPulse on your own repository for the first time, setting it up in GitHub Actions, or studying the code under the hood.

---

## What Is GitPulse? (In 30 Seconds)

![GitPulse 5-Stage Pipeline](assets/pipeline-diagram.svg)

When developers push code or open Pull Requests on GitHub, three mistakes happen all the time:
1. Someone accidentally commits an API key, password, or private key.
2. Broken syntax, slow nested loops (`O(n^2)`), or failing unit tests slip into a Pull Request.
3. Teams skip writing clear commit messages and daily progress logs.

**GitPulse** automates all three checks before code is merged—**without** relying on blind AI guesswork:

1. **Think First (Deterministic Checks):** Inspects the Git diff, validates code structure and syntax across multiple languages, catches and masks secrets locally, and runs the repository's test suite.
2. **Summarize & Track Achievements Second (3-Tier Summary Engine):** Uses sanitized diffs and static metrics to generate a concise commit subject, summary, risk notes, plus aggregated daily achievement & social media drafts via **Gemini Flash**, falling back automatically to **local Ollama** or **deterministic diff rules** when offline.
3. **Human Always Decides:** Blocks unsafe commits or merges (`exit 1` / HTTP `409`), posts daily digests to GitHub Issues/Actions Summary, and never commits, pushes, or saves `DAILY_LOG.md` / `ACHIEVEMENTS.md` without human approval.

---

## Documentation Pages

| Guide | What You Will Learn | Best For |
|---|---|---|
| **[1. System Architecture](architecture.md)** | Directory layout, module map, data flow, and why GitPulse uses zero third-party runtime packages. | Developers & reviewers exploring the codebase |
| **[2. Workflow & Checks Deep Dive](workflow-and-checks.md)** | How Git diffing, Python AST, multi-language brace checks, Shannon entropy math, and the test runner work step by step. | Anyone wanting to understand the algorithms |
| **[3. AI Summary & Verification](ai-and-verification.md)** | How the 3-tier fallback (`Gemini -> Ollama -> Deterministic`), prompt masking, and file-reference validation work. | Engineers tuning prompts & offline behavior |
| **[4. Usage, Deployment & API](usage-and-deployment.md)** | How to drop GitPulse into any GitHub repo, install automatic local `pre-commit` hooks, run the Web Console, and call HTTP endpoints. | Users deploying GitPulse in real projects |
| **[5. Tests & Verification Suite](testing-and-verification.md)** | Complete walkthrough of all 39 unit and integration tests, sandbox fixtures, and CI checks. | Contributors & QA verification |
| **[Quick Operations Sheet](operations.md)** | Compact environment variable and CLI command cheat sheet. | Fast day-to-day lookup |

---

## Quick Glossary (Plain English)

| Term | Simple Meaning |
|---|---|
| **AST (Abstract Syntax Tree)** | A tree representation of source code that understands functions, loops, and syntax—ignoring comments and whitespace. |
| **Shannon Entropy** | A math formula measuring how random a string looks (`bits/character`). Real API keys look random (`>= 3.7`); normal variable names do not. |
| **`masked_diff`** | A copy of `git diff` where all detected secrets are replaced with `[REDACTED_SECRET]` before leaving the machine. |
| **Dry-Run Push** | When committing to a local repo with no Git remote (or a detached `HEAD`), GitPulse saves the commit locally and reports `dry_run` instead of crashing. |
| **Defense-in-Depth** | Re-running every safety check inside `POST /api/approve` on the server so even a direct API call cannot commit blocked code. |
