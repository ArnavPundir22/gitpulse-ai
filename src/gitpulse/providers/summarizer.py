"""Commit and release-note summarizer with multi-provider fallback and path validation."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from gitpulse import load_dotenv
from gitpulse.config import load_settings

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def _build_prompt(snapshot: dict, checks_result: dict) -> str:
    ast_info = checks_result.get("ast", {})
    secrets_info = checks_result.get("secrets", {})
    tests_info = checks_result.get("tests", {})

    changed_files = snapshot.get("changed_files", [])
    changed_funcs = ast_info.get("changed_functions", [])
    warnings = [w.get("message", "") for w in ast_info.get("warnings", [])]
    masked_diff = (checks_result.get("masked_diff") or "")[:12000]

    return (
        "You are a concise release engineering assistant.\n"
        "Respond ONLY with valid JSON matching this exact schema:\n"
        '{"commit_msg": string, "daily_update": string, "cited_files": string[], "risk_notes": string[]}\n'
        "Rules:\n"
        "- commit_msg: imperative subject <= 72 chars.\n"
        "- daily_update: 1-2 factual sentences summarizing the code change.\n"
        "- cited_files: ONLY file paths from Changed Files below.\n"
        "- risk_notes: concise strings for syntax errors, secrets, test failures, or nested-loop warnings.\n\n"
        f"Branch: {snapshot.get('branch', '')}\n"
        f"Changed Files: {json.dumps(changed_files)}\n"
        f"Changed Functions: {json.dumps(changed_funcs)}\n"
        f"Static Warnings: {json.dumps(warnings)}\n"
        f"Secret Findings Count: {len(secrets_info.get('findings', []))}\n"
        f"Test Gate: {tests_info.get('status', 'SKIP')}\n"
        f"Diff Stat:\n{snapshot.get('diff_stat', '')}\n\n"
        f"Masked Diff:\n{masked_diff}\n"
    )


def _parse_summary_json(raw_text: str) -> dict | None:
    text = (raw_text or "").strip()
    if not text:
        return None
    cleaned = _FENCE_RE.sub("", text).strip()
    candidates = [cleaned]
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        candidates.append(cleaned[start : end + 1])

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "commit_msg" in obj and "daily_update" in obj:
            cited = obj.get("cited_files")
            risks = obj.get("risk_notes")
            return {
                "commit_msg": str(obj.get("commit_msg") or "").strip(),
                "daily_update": str(obj.get("daily_update") or "").strip(),
                "cited_files": [str(x) for x in cited] if isinstance(cited, list) else [],
                "risk_notes": [str(x) for x in risks] if isinstance(risks, list) else [],
            }
    return None


def _verify_cited_paths(parsed: dict, real_changed_files: list[str]) -> dict:
    real_set = set(real_changed_files)
    kept: list[str] = []
    filtered: list[str] = []
    seen: set[str] = set()

    for f in parsed.get("cited_files", []):
        if f in seen:
            continue
        seen.add(f)
        if f in real_set:
            kept.append(f)
        else:
            filtered.append(f)

    risk_notes = list(parsed.get("risk_notes", []))
    if filtered:
        risk_notes.append(
            f"Filtered unmatched file reference(s): {', '.join(filtered)}"
        )

    return {
        "commit_msg": parsed["commit_msg"],
        "daily_update": parsed["daily_update"],
        "cited_files": kept,
        "risk_notes": risk_notes,
        "filtered_paths": filtered,
    }


def _call_gemini(prompt: str, api_key: str, model: str) -> dict | None:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
            },
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        return _parse_summary_json(text)
    except urllib.error.HTTPError as err:
        err.close()
        return None
    except (
        urllib.error.URLError,
        TimeoutError,
        ValueError,
        KeyError,
        IndexError,
        OSError,
    ):
        return None


def _call_ollama(prompt: str, ollama_url: str, model: str) -> dict | None:
    payload = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "format": "json",
            "stream": False,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        ollama_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        return _parse_summary_json(str(body.get("response") or ""))
    except urllib.error.HTTPError as err:
        err.close()
        return None
    except (
        urllib.error.URLError,
        TimeoutError,
        ValueError,
        OSError,
    ):
        return None


def _deterministic_summary(snapshot: dict, checks_result: dict) -> dict:
    changed_files = list(snapshot.get("changed_files", []))
    ast_info = checks_result.get("ast", {})
    secrets_info = checks_result.get("secrets", {})
    tests_info = checks_result.get("tests", {})

    changed_funcs = ast_info.get("changed_functions", [])
    func_names = [f.split(":")[-1] for f in changed_funcs]

    if func_names:
        subject = f"Update {', '.join(func_names[:2])} in {', '.join(changed_files[:2])}"
    elif len(changed_files) == 1:
        subject = f"Update {changed_files[0]}"
    else:
        tail = f" (+{len(changed_files) - 2} more)" if len(changed_files) > 2 else ""
        subject = f"Update {', '.join(changed_files[:2])}{tail}"
    if len(subject) > 72:
        commit_msg = subject[:69].rsplit(" ", 1)[0] + "..."
    else:
        commit_msg = subject

    stat_line = " ".join((snapshot.get("diff_stat") or "").splitlines())
    func_part = (
        f" Touched functions: {', '.join(changed_funcs[:5])}."
        if changed_funcs
        else ""
    )
    stat_part = f" Diff stat: {stat_line}." if stat_line else ""
    daily_update = (
        f"Modified {len(changed_files)} file(s) on {snapshot.get('branch', 'HEAD')} "
        f"({', '.join(changed_files[:4])}).{func_part}{stat_part}"
    ).strip()

    risk_notes: list[str] = []
    for err in ast_info.get("syntax_errors", []):
        risk_notes.append(
            f"SyntaxError in {err['file']}:{err['lineno']}: {err['msg']}"
        )
    for finding in secrets_info.get("findings", []):
        risk_notes.append(
            f"Potential secret ({finding['rule']}) in {finding['file']}:{finding.get('line') or '?'}"
        )
    for warn in ast_info.get("warnings", []):
        risk_notes.append(warn.get("message", "Static analysis warning"))
    if tests_info.get("status") == "FAIL":
        risk_notes.append(f"Test gate failed ({tests_info.get('runner')}).")
    elif tests_info.get("status") == "SKIP":
        risk_notes.append("Test gate skipped (no test suite or runner found).")
    if snapshot.get("diff_truncated"):
        risk_notes.append("Diff output was truncated due to max_diff_bytes limit.")

    return {
        "commit_msg": commit_msg,
        "daily_update": daily_update,
        "cited_files": changed_files,
        "risk_notes": risk_notes,
        "provider": "deterministic",
        "filtered_paths": [],
    }


def _normalize_ollama_url(raw_url: str) -> str:
    url = raw_url.strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme and parsed.netloc and parsed.path in ("", "/"):
        return urllib.parse.urlunparse(parsed._replace(path="/api/generate"))
    return url


def summarize_changes(
    snapshot: dict,
    checks_result: dict,
    offline: bool = False,
    gemini_api_key: str | None = None,
    ollama_url: str | None = None,
) -> dict:
    """Summarize masked diff and static stats via Gemini, local Ollama, or deterministic rules."""
    load_dotenv()
    settings = load_settings()

    if not snapshot.get("has_changes"):
        return {
            "commit_msg": "",
            "daily_update": "No pending changes in working tree.",
            "cited_files": [],
            "risk_notes": [],
            "provider": "none",
            "filtered_paths": [],
        }

    changed_files = list(snapshot.get("changed_files", []))
    prompt = _build_prompt(snapshot, checks_result)

    key = (
        gemini_api_key
        if gemini_api_key is not None
        else os.environ.get("GEMINI_API_KEY", "").strip()
    )
    if not offline and key:
        parsed = _call_gemini(prompt, key, model=settings.gemini_model)
        if parsed and parsed["commit_msg"] and parsed["daily_update"]:
            checked = _verify_cited_paths(parsed, changed_files)
            checked["provider"] = "gemini"
            return checked

    resolved_ollama = _normalize_ollama_url(ollama_url or settings.ollama_url)
    parsed = _call_ollama(prompt, resolved_ollama, model=settings.ollama_model)
    if parsed and parsed["commit_msg"] and parsed["daily_update"]:
        checked = _verify_cited_paths(parsed, changed_files)
        checked["provider"] = "ollama"
        return checked

    return _deterministic_summary(snapshot, checks_result)
