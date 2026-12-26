# 5. Tests & Verification Suite

> [← Usage, Deployment & API](usage-and-deployment.md) · [Back to Docs Home](index.md)

GitPulse ships with **39 automated unit and integration tests** written with Python's standard `unittest` module—covering edge cases across Git internals, multi-language static analysis, secret masking, AI fallback chains, GitHub Actions automation, daily achievement digests, and live HTTP server enforcement.

---

## Running Verification Locally

```bash
# Run everything: Python syntax compile + Bash lint + all 39 tests (strict ResourceWarning check)
./scripts/verify.sh

# Or run targeted suites via Makefile
make lint              # py_compile + bash -n
make test-unit         # 33 unit tests (core, providers, automation)
make test-integration  # 6 live HTTP server integration tests
make test              # Full suite (39 tests)
```

> All tests run with `-W error::ResourceWarning` to guarantee zero unclosed sockets, file handles, or HTTP error streams.

---

## Complete Test Coverage Matrix (39 Tests)

![Automated Test Suite Coverage](assets/test-coverage.svg)

### 1. Core Git Operations — [`tests/unit/test_git_ops.py`](../tests/unit/test_git_ops.py) (`9` tests)
| Test Name | What Edge Case It Verifies |
|---|---|
| `test_clean_repo_and_rejected_commit` | Clean repo reports `has_changes=False`; empty commits are rejected with `GitOpsError`. |
| `test_invalid_nonexistent_and_non_git_dir` | Missing paths, `None`, and non-Git directories raise structured `GitOpsError`. |
| `test_path_traversal_and_null_byte_validation` | Blocks `../`, absolute paths, and null bytes (`\x00`), plus symlinks escaping the repository root. |
| `test_unborn_head_staged_and_untracked` | Works on brand-new Git repos with zero commits (`UNBORN (main)`), staged files, and untracked files. |
| `test_detached_head_allows_commit_skips_push_as_dry_run` | Commits cleanly on detached `HEAD` and safely treats `push=True` as `dry_run`. |
| `test_binary_files_tracked_and_untracked_skipped_by_text_diff` | Detects `\x00` bytes and binary patches, listing them in `binary_files` without polluting text diffs. |
| `test_large_diff_truncation_preserves_stats` | Truncates oversized diffs safely at `max_diff_bytes` without breaking UTF-8 or losing `diff_stat`. |
| `test_commit_dry_run_push_real_push_and_daily_log` | Verifies local commit, `dry_run` push, real push to a bare remote, and repeated `DAILY_LOG.md` appends. |
| `test_collect_daily_achievements_and_write_achievements_file` | Collects daily commits and `DAILY_LOG.md` entries and verifies idempotent same-day `ACHIEVEMENTS.md` updates. |

### 2. Static Checks, Secrets & Test Gate — [`tests/unit/test_checks.py`](../tests/unit/test_checks.py) (`14` tests)
| Test Name | What Edge Case It Verifies |
|---|---|
| `test_syntax_error_exact_lineno_blocks_commit` | Catches Python `SyntaxError` with exact file and line number (`4`) and marks `blocked=True`. |
| `test_changed_function_symbols_and_async_def` | Maps diff line numbers to edited `def` / `async def` names while ignoring untouched functions. |
| `test_nested_loop_warning_non_blocking` | Flags `O(n^2)` nested loops with function name & line number as non-blocking warnings. |
| `test_non_python_and_deleted_py_safely_skipped` | Safely skips deleted files, Markdown notes, and binaries without crashing. |
| `test_secret_patterns_and_entropy_redaction` | Catches Google, AWS, GitHub, `sk-`, assigned secrets, high-entropy strings (`>= 3.7`), and multi-line RSA PEM blocks, redacting every raw value. |
| `test_non_secret_git_hash_and_paths_no_false_positive` | Ensures SHA-1 hashes, UUIDs, file paths, `.tsx` components, and plain docs URLs pass with zero false positives. |
| `test_unquoted_yaml_secret_url_credentials_and_pgp_block_redacted` | Catches unquoted YAML tokens, `https://user:pass@host` URLs, and multi-line PGP blocks. |
| `test_deleted_secret_redacted_without_blocking_removal_commit` | Redacts deleted old secrets from `masked_diff` while allowing cleanup commits to succeed. |
| `test_secret_past_24kb_in_large_file_caught_by_run_all_checks` | Scans full changed file contents (`> 550 KB`) so secrets placed past the `24 KB` diff cap are still caught and redacted. |
| `test_test_gate_pass_fail_timeout_and_skip` | Verifies `SKIP` (no tests), `PASS`, `FAIL` blocking, timeout handling, and missing-binary handling. |
| `test_multilang_js_ts_cpp_and_json_checks` | Checks `.js`, `.ts`, `.cpp`, and `.json`: comment-aware `O(n^2)` warnings, function detection, missing-header tolerance in C++, and syntax error blocking. |
| `test_node_package_json_test_gate` | Auto-detects `package.json` (`node --test`), passing on valid assertions and blocking commits on failed assertions. |
| `test_high_entropy_secret_with_example_substring_not_bypassed` | Ensures high-entropy secrets containing words like `example_` still trigger blocking, while short/low-entropy placeholders remain allowed. |
| `test_jsx_slash_expressions_and_common_code_data_no_false_positive` | Ensures React JSX `{a}/{b}</td>` expressions, scoped npm names, Google Fonts URLs, CSV rows, and unquoted JS variables produce zero false positives. |

### 3. 3-Tier Summarizer & Path Validation — [`tests/unit/test_summarizer.py`](../tests/unit/test_summarizer.py) (`6` tests)
| Test Name | What Edge Case It Verifies |
|---|---|
| `test_dotenv_loading_and_no_key_leak` | Loads `GEMINI_API_KEY` from `.env` and verifies the key never appears in HTTP body, response JSON, stdout, or stderr. |
| `test_prompt_receives_masked_diff_and_static_stats` | Verifies prompts contain `[REDACTED_SECRET]`, AST functions, and `Diff Stat:`—never the raw secret. |
| `test_fallback_chain_and_path_verification` | Exercises Gemini -> Ollama -> deterministic cascade and verifies unmatched file paths are stripped into `filtered_paths`. |
| `test_ollama_url_without_path_normalizes_to_api_generate` | Normalizes base Ollama URLs (`http://127.0.0.1:port`) to `/api/generate`. |
| `test_no_changes_returns_none_provider` | Clean working trees return `provider="none"` cleanly. |
| `test_summarize_achievements_fallback_and_citation_filter` | Verifies achievement digest fallback chain, `<= 280` character `x_post` trimming, and invalid commit SHA filtering. |

### 4. CI Automation & Git Hooks — [`tests/unit/test_runner.py`](../tests/unit/test_runner.py) (`4` tests)
| Test Name | What Edge Case It Verifies |
|---|---|
| `test_base_ref_snapshot_and_pr_comment_upsert` | Verifies `base_ref` PR diffs, `$GITHUB_STEP_SUMMARY`, JSON report artifact, initial `POST` PR comment, and idempotent `PATCH` comment update on re-runs (plus isolated `GITHUB_*` env cleanup). |
| `test_ci_blocks_secret_in_pr_and_masks_report` | Verifies leaked secrets on a PR branch return exit code `1`, `BLOCKED` Markdown, and zero raw secrets in artifacts. |
| `test_install_hook_and_automatic_pre_commit_enforcement` | Installs `.git/hooks/pre-commit`, verifies `git commit` blocks staged secrets automatically, and allows clean commits through. |
| `test_daily_digest_runner_and_github_issue_upsert` | Exercises `run_daily_digest` + CLI `digest`: creates/updates one GitHub Issue via marker (ignoring PR items), writes `$GITHUB_STEP_SUMMARY`, and outputs `ACHIEVEMENTS.md`. |

### 5. Live HTTP Server Integration — [`tests/integration/test_server.py`](../tests/integration/test_server.py) (`6` tests)
| Test Name | What Edge Case It Verifies |
|---|---|
| `test_get_index_and_health` | Verifies `GET /` serves the UI and `GET /api/health` returns server status and version. |
| `test_scan_invalid_repo_and_secret_redaction` | Verifies invalid repo `400` errors and guarantees raw secrets never leak into `/api/scan` HTTP responses. |
| `test_approve_defense_in_depth_blocks_all_gates` | Verifies `POST /api/approve` re-runs checks and returns `409 checks_blocked` across `secret`, `syntax`, and `failing_test` scenarios without altering Git history. |
| `test_approve_reject_log_only_commit_and_commit_push` | Tests all 4 approval actions (`reject`, `log_only`, `commit`, `commit_push` dry-run) end-to-end against a real Git repo. |
| `test_sandbox_scenarios_scan_correctly` | Scans all 4 sandbox scenarios (`clean`, `secret`, `syntax`, `failing_test`) over HTTP. |
| `test_digest_api_and_human_approval` | Exercises `POST /api/digest` and `POST /api/digest/approve` (`reject` leaves repo clean; `save` writes approved drafts to `ACHIEVEMENTS.md`). |
