# 2. End-to-End Workflow & Deterministic Checks

> [← System Architecture](architecture.md) · Next: [AI Summary & Verification →](ai-and-verification.md)

Every GitPulse run follows a strict **5-stage pipeline**. Deterministic rules always execute **before** any AI call, ensuring secrets never leave the machine and structural checks never depend on LLM behavior.

---

## The 5-Stage Pipeline

![GitPulse 5-Stage Pipeline](assets/pipeline-diagram.svg)

```text
[Stage 1: Git Snapshot] ──▶ [Stage 2: Static & Syntax] ──▶ [Stage 3: Secret Masking] ──▶ [Stage 4: Test Gate] ──▶ [Stage 5: Summary + Gate]
```

### Stage 1: Safe Git Snapshot (`git_ops.py`)
1. **Path & Repository Safety:** `validate_repo()` checks that the target path exists, contains no null bytes, and sits inside a valid Git work tree. Every relative path inside diffs passes `_validate_rel_path()` to reject `..` traversal or absolute paths.
2. **Binary Filtering:** Binary tracked diffs (`GIT binary patch` / `Binary files ... differ`) and untracked files containing `\x00` in the first 8,192 bytes are automatically omitted from text analysis and listed under `binary_files`.
3. **1-Based Line Tracking:** `_parse_unified_diff()` and `_build_untracked_preview()` record exact added line numbers per file (`added_lines_by_file`) so static analysis can identify *which* functions were modified.
4. **UTF-8 Safe Truncation:** Combined diff text is capped at `max_diff_bytes` (default `24,000` bytes) without splitting multi-byte UTF-8 characters. Even if a diff is truncated, `run_all_checks()` still scans full changed files (up to 5 MB each) on disk so secrets pasted late in large files cannot hide past the 24 KB diff cap.

---

### Stage 2: Multi-Language Static & Complexity Checks (`run_ast_checks`)

GitPulse checks code structure **without running untrusted code**:

| File Extensions | How Syntax Is Checked | How Functions & Nested Loops Are Checked |
|---|---|---|
| **Python (`.py`)** | `ast.parse()` catches exact `SyntaxError` file, line, column, and message. | `_AstInspector` performs a Depth-First Search (DFS) tracking `scope_stack` (`ClassDef`, `FunctionDef`, `AsyncFunctionDef`) and `loop_depth` (`For`, `AsyncFor`, `While`). |
| **JSON (`.json`)** | `json.loads()` catches malformed JSON with exact line and column numbers. | Syntax validation only (no functions/loops). |
| **JS / TS (`.js`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.jsx`)** | Runs `node --check` (for `.js/.mjs/.cjs` when Node is installed) **plus** `_inspect_brace_code()` delimiter balance (`()`, `[]`, `{}`, unclosed `/* ... */`). | `_tokenize_brace_source()` strips `//`, `/* ... */`, strings, template literals, and JS regexes, then tracks brace scopes and nested `for`/`while`/`do` loops. |
| **C / C++ (`.c`, `.cc`, `.cpp`, `.cxx`, `.h`, `.hpp`)** | Runs `g++`/`gcc -fsyntax-only` (when installed; missing external third-party headers are gracefully tolerated) **plus** brace/comment balance. | Extracts modified function names and warns on nested loops (`depth >= 2`). |
| **Go / Rust / Java (`.go`, `.rs`, `.java`)** | Runs `gofmt -e` for `.go` (when installed) **plus** comment/string/char-aware brace balance check. | Extracts changed functions and warns on nested loops (`depth >= 2`). |
| **Docs / Assets (`.md`, `.txt`, binaries, deleted files)** | Safely skipped (never cause false failures). | Recorded in `skipped_files`. |

#### Nested-Loop Complexity Warnings (Non-Blocking)
When a loop sits inside another loop (`loop_depth >= 2`) inside the same function, GitPulse emits a warning such as:
> `Nested loop (depth 2, potential O(n^2)) in pair_sum at matrix.py:4`

Because comments (`# ...`, `// ...`, `/* ... */`) and string literals are ignored by both `ast.parse` and `_tokenize_brace_source`, commented-out loops never trigger false warnings. Nested-loop warnings surface in PR reports and risk notes without hard-blocking valid algorithms.

---

### Stage 3: Secret Detection & Local Redaction (`scan_secrets_and_mask`)

![Secret & Shannon Entropy Shield](assets/secret-shield.svg)

GitPulse runs a **4-layer local credential scanner** across both diff hunks and changed file contents:

1. **Known Key Prefixes (`_NAMED_SECRET_PATTERNS`):**
   - Google API keys (`AIza...`)
   - AWS Access Keys (`AKIA...` / `ASIA...`)
   - GitHub tokens (`ghp_...`, `gho_...`, `ghu_...`, `ghs_...`, `ghr_...`, `github_pat_...`)
   - OpenAI / Stripe style `sk-` keys (`sk-live-...`, `sk-proj-...`, `sk-test-...`)
   - Slack tokens (`xoxb-...`, `xoxp-...`, etc.)
   - Multi-line & single-line PEM / PGP private key blocks (`-----BEGIN ... PRIVATE KEY-----`)
2. **Embedded URL Credentials (`_URL_CREDENTIALS_RE`):**
   - Catches passwords inside URLs like `https://user:SecretPass@db.internal/app`.
3. **Key-Value Credential Assignments:**
   - Catches quoted and unquoted assignments matching secret-like names (`api_key`, `secret`, `token`, `password`, `passwd`, `private_key`, `signing_key`) across Python, YAML, JSON, and `.env` syntax—while intelligently ignoring Python/TypeScript type hints (`secret_threshold: float = 3.7`) and method calls (`tokens = raw_z.split(...)`).
4. **Shannon Entropy Scanner (`shannon_entropy`):**
   - Formula: $$H(X) = -\sum p(x) \log_2 p(x)$$
   - Measures randomness on quoted values and `ENV_VAR=...` strings of length `>= 20` characters.
   - If entropy `>= 3.7` bits/character, it flags `high_entropy_string` / `high_entropy_env_value`.
   - **Smart False-Positive Filters:** Automatically ignores short/low-entropy placeholders (`dummy-key`, `your_api_key_here`, `<your_key>`, `os.getenv(...)`, `[REDACTED_SECRET]`) while still catching `>= 20`-character high-entropy (`>= 3.7` bits/char) strings that contain words like `example_` or `dummy`. Also excludes SHA1/SHA256 hex hashes, UUIDs, file paths (`/var/log/...`), code filenames (`sdk.hpp`), `snake_case`/`kebab-case` identifiers, HTTP header names (`X-GitHub-Api-Version`), MIME types (`application/vnd.github+json`), `--pretty=` Git format strings, f-string templates (`{var}`), regex patterns, and plain URLs without embedded passwords.

#### How Redaction Protects You
- Every detected token is stored in `findings` **only as a masked preview** (for example `sk-****`).
- `_redact_diff()` strips full PEM private key blocks and replaces every detected secret in `raw_diff` with `[REDACTED_SECRET]` inside `masked_diff`.
- **Deleted Secrets Don't Block Cleanup:** If a developer is *removing* an old secret (`- API_KEY = "sk-live-..."` replaced with `os.getenv("API_KEY")`), GitPulse redacts the removed secret from `masked_diff` so it isn't sent to AI, while allowing the cleanup commit to pass!

---

### Stage 4: Multi-Ecosystem Test Gate (`run_test_gate`)

`_detect_test_command()` selects the repository's native test suite automatically without running unsafe global shims:

1. **Python Suites** (when `tests/test*.py` or `test_*.py` exist):
   - Uses `<repo>/.venv/bin/pytest -q` if present, else `sys.executable -m pytest -q` if `pytest` is installed, else `sys.executable -m unittest discover -v`.
2. **Node.js Suites** (when `package.json` defines a non-empty `scripts.test` and either `node_modules/` exists or the script uses `node --test` / `node `):
   - Runs `npm test --silent`.
3. **Rust Suites** (when `Cargo.toml` exists and `cargo` is installed):
   - Runs `cargo test --quiet`.
4. **Go Suites** (when `go.mod` or `*_test.go` exists and `go` is installed):
   - Runs `go test ./...`.
5. **No Suite Found:** Returns `SKIP` (`passed: True`) so docs-only repositories aren't blocked.

All test runs enforce `test_timeout_sec` (default `30s`). Non-zero exit codes or timeouts mark `tests.status = "FAIL"` and **block** commits/merges.

---

### Stage 5: Gate Aggregation (`run_all_checks`)
A run is marked `blocked = True` if **any** of these three conditions occur:
- At least 1 syntax error (`ast.passed == False`)
- At least 1 added secret finding (`secrets.passed == False`)
- Test suite failed or timed out (`tests.passed == False`)
