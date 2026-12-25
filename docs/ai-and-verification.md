# 3. 3-Tier Summary Engine & Path Verification

> [← Workflow & Checks Deep Dive](workflow-and-checks.md) · Next: [Usage, Deployment & API →](usage-and-deployment.md)

After deterministic checks complete, `src/gitpulse/providers/summarizer.py` turns the sanitized diff and static analysis metrics into a structured release summary—without ever risking downtime or ungrounded file claims.

---

## 3-Tier Fallback Chain

![3-Tier Summary Engine](assets/fallback-tiers.svg)

```mermaid
flowchart LR
    A["Input:<br/>masked_diff + AST Stats"] --> B{"offline == True<br/>or no GEMINI_API_KEY?"}
    B -- No --> C["Tier 1: Gemini Flash REST API<br/>(gemini-2.5-flash)"]
    C -- Success --> V["Verify Cited Files<br/>(_verify_cited_paths)"]
    C -- Timeout / HTTP Error --> D["Tier 2: Local Ollama<br/>(127.0.0.1:11434 · llama3.2:3b)"]
    B -- Yes --> D
    D -- Success --> V
    D -- Unavailable / Error --> E["Tier 3: Deterministic Engine<br/>(git diff --stat + AST Functions)"]
    E --> F["Final Summary JSON<br/>(Never Crashes Offline)"]
    V --> F
```

| Tier | Provider Value | When It Runs | How It Works |
|---|---|---|---|
| **Tier 1** | `"gemini"` | `offline=False` and `GEMINI_API_KEY` is set | Calls Google Generative Language REST API (`responseMimeType: application/json`, `temperature: 0.2`, 15s timeout). Key is sent via `x-goog-api-key` header and never included in prompts or logs. |
| **Tier 2** | `"ollama"` | Tier 1 skipped/failed and local Ollama responds | Sends the same structured JSON prompt to `OLLAMA_URL` (auto-normalizing base URLs like `http://127.0.0.1:11434` to `/api/generate`, 12s timeout). |
| **Tier 3** | `"deterministic"` | Both Tier 1 and Tier 2 unavailable | Builds a concise <= 72-character subject from changed function names & files, plus a factual summary from `git diff --stat`, AST warnings, secrets count, and test status. |
| **Idle** | `"none"` | No changed files (`has_changes=False`) | Returns empty commit message and `"No pending changes in working tree."` without calling any external provider. |

---

## Strict Privacy & Prompt Boundaries

Before constructing any AI prompt inside `_build_prompt()`:
1. **Masked Diff Only:** It reads `checks_result["masked_diff"]` (capped at `12,000` characters)—**never** `snapshot["raw_diff"]`. All detected API keys, passwords, and PEM blocks have already been replaced with `[REDACTED_SECRET]`.
2. **Structured Metrics Included:** Passes branch name, real `changed_files` list, `changed_functions`, `AST warnings`, `secret findings count`, `test gate status`, and `diff_stat` so the model doesn't have to guess context.
3. **Resilient JSON Parsing (`_parse_summary_json`):** Automatically strips Markdown code fences (` ```json ... ``` `) and extracts valid JSON matching the exact schema:
   ```json
   {
     "commit_msg": "Add calculate_completion_rate function and tests",
     "daily_update": "Implemented completion percentage helper in app.py with unit test coverage.",
     "cited_files": ["app.py", "tests/test_app.py"],
     "risk_notes": []
   }
   ```

---

## Grounded Path Verification (`_verify_cited_paths`)

Even strong language models occasionally reference files that weren't actually modified (for example `utils/old_helper.py`).

After receiving Tier 1 or Tier 2 output, `_verify_cited_paths()` compares every entry in `cited_files` against the real `snapshot["changed_files"]` list:
- **Real paths:** Kept (deduplicated) in `cited_files`.
- **Unmatched / invented paths:** Moved out into `filtered_paths`, and an explicit audit note is added to `risk_notes`:
  > `Filtered unmatched file reference(s): nonexistent.py`

In GitHub Pull Request reports and the web console, this guarantees **Verified File References** always match actual modified files in the repository.

---

## Daily Achievement Digest & Commit Verification (`summarize_achievements`)

The same 3-tier fallback pipeline (`Gemini -> Ollama -> Deterministic`) powers `gitpulse digest` and `POST /api/digest`:

1. **Collected Inputs (`collect_daily_achievements`):** Combines recent `git log` commits (within `--since`), `DAILY_LOG.md` entries, and optional merged GitHub PR metadata.
2. **Generated Outputs:** Produces `daily_summary`, bulleted `highlights`, a 3–5 line `linkedin_post`, an `x_post` trimmed to `<= 280` characters (`_trim_x_post`), a concise `standup_note`, and `cited_commits`.
3. **Commit Grounding (`_verify_achievement_citations`):** Filters `cited_commits` strictly against the collected commit SHAs, moving any unmatched SHAs into `filtered_commits`.
4. **Human Gate:** Drafts require explicit human review before being saved to `ACHIEVEMENTS.md` locally or checked off in the automated GitHub Digest Issue.
