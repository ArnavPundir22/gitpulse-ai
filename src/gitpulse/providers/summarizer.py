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


def _parse_json_object(raw_text: str) -> dict | None:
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
        if isinstance(obj, dict):
            return obj
    return None


def _parse_summary_json(raw_text: str) -> dict | None:
    obj = _parse_json_object(raw_text)
    if obj and "commit_msg" in obj and "daily_update" in obj:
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


def _post_json(
    url: str, payload: dict, headers: dict[str, str], timeout: int
) -> dict | None:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        return body if isinstance(body, dict) else None
    except urllib.error.HTTPError as err:
        err.close()
        return None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


def _call_gemini(
    prompt: str, api_key: str, model: str, parser=_parse_summary_json
) -> dict | None:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = _post_json(
        url,
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "temperature": 0.2,
            },
        },
        headers={"x-goog-api-key": api_key},
        timeout=15,
    )
    if not body:
        return None
    try:
        text = body["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError):
        return None
    return parser(str(text))


def _call_ollama(
    prompt: str, ollama_url: str, model: str, parser=_parse_summary_json
) -> dict | None:
    body = _post_json(
        ollama_url,
        {"model": model, "prompt": prompt, "format": "json", "stream": False},
        headers={},
        timeout=12,
    )
    if not body:
        return None
    return parser(str(body.get("response") or ""))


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


def _trim_x_post(text: str, limit: int = 280) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 3].rsplit(" ", 1)[0] + "..."


def _build_achievement_prompt(achievements: dict) -> str:
    commits = achievements.get("commits", [])[:20]
    logs = achievements.get("daily_log_entries", [])[:10]
    prs = achievements.get("github_prs", [])[:10]
    commit_lines = [
        f"- {c['sha']}: {c['subject']} ({', '.join(c.get('files', [])[:4]) or 'no files'})"
        for c in commits
    ]
    log_lines = [f"- {e.get('heading', '')}: {e.get('summary', '')}" for e in logs]
    pr_lines = [f"- #{p.get('number')}: {p.get('title')} ({p.get('state')})" for p in prs]

    return (
        "You are an engineering productivity assistant writing a grounded daily achievement summary and social media drafts.\n"
        "Respond ONLY with valid JSON matching this exact schema:\n"
        '{"daily_summary": string, "highlights": string[], "linkedin_post": string, '
        '"x_post": string, "standup_note": string, "cited_commits": string[]}\n'
        "Rules:\n"
        "- daily_summary: 2-3 factual sentences grounded ONLY in the commits, logs, and PRs below.\n"
        "- highlights: 2-5 concise achievement bullets.\n"
        "- linkedin_post: clear 3-5 line developer progress update suitable for LinkedIn (human-ready, no exaggeration).\n"
        "- x_post: concise update strictly <= 260 characters.\n"
        "- standup_note: brief 'Done / Impact / Next' standup update.\n"
        "- cited_commits: ONLY commit short SHAs from Recent Commits below.\n\n"
        f"Date: {achievements.get('date', '')} | Branch: {achievements.get('branch', '')} | Window: {achievements.get('since', '')}\n"
        f"Touched Files: {json.dumps(achievements.get('touched_files', [])[:25])}\n"
        "Recent Commits:\n" + ("\n".join(commit_lines) if commit_lines else "- None") + "\n\n"
        "DAILY_LOG.md Entries:\n" + ("\n".join(log_lines) if log_lines else "- None") + "\n\n"
        "Recent GitHub PRs:\n" + ("\n".join(pr_lines) if pr_lines else "- None") + "\n"
    )


def _parse_achievement_json(raw_text: str) -> dict | None:
    obj = _parse_json_object(raw_text)
    if not obj:
        return None
    summary = str(obj.get("daily_summary") or "").strip()
    linkedin = str(obj.get("linkedin_post") or "").strip()
    x_post = str(obj.get("x_post") or "").strip()
    if not summary or not (linkedin or x_post):
        return None
    highlights = obj.get("highlights")
    cited = obj.get("cited_commits")
    return {
        "daily_summary": summary,
        "highlights": [str(x).strip() for x in highlights if str(x).strip()]
        if isinstance(highlights, list)
        else [],
        "linkedin_post": linkedin,
        "x_post": _trim_x_post(x_post or summary),
        "standup_note": str(obj.get("standup_note") or summary).strip(),
        "cited_commits": [str(x).strip() for x in cited if str(x).strip()]
        if isinstance(cited, list)
        else [],
    }


def _verify_achievement_citations(parsed: dict, commits: list[dict]) -> dict:
    valid_shas = {c["sha"] for c in commits if c.get("sha")}
    kept: list[str] = []
    filtered: list[str] = []
    seen: set[str] = set()
    for sha in parsed.get("cited_commits", []):
        if sha in seen:
            continue
        seen.add(sha)
        if sha in valid_shas:
            kept.append(sha)
        else:
            filtered.append(sha)
    out = dict(parsed)
    out["cited_commits"] = kept
    out["filtered_commits"] = filtered
    return out


def _deterministic_achievement_summary(achievements: dict) -> dict:
    commits = list(achievements.get("commits", []))
    logs = list(achievements.get("daily_log_entries", []))
    prs = list(achievements.get("github_prs", []))
    files = list(achievements.get("touched_files", []))
    branch = achievements.get("branch", "main")
    day = achievements.get("date", "")

    highlights: list[str] = []
    for c in commits[:4]:
        highlights.append(f"`{c['sha']}` — {c['subject']}")
    for pr in prs[:2]:
        highlights.append(f"PR #{pr['number']} ({pr.get('state', 'merged')}) — {pr['title']}")
    if not highlights:
        for entry in logs[:3]:
            if entry.get("summary"):
                highlights.append(entry["summary"])

    parts: list[str] = []
    if commits:
        parts.append(
            f"Completed {len(commits)} commit(s) on `{branch}` touching {len(files)} file(s)"
            + (f" ({', '.join(files[:4])})." if files else ".")
        )
    if logs:
        parts.append(f"Recorded {len(logs)} engineering log update(s) in DAILY_LOG.md.")
    if prs:
        parts.append(f"Included {len(prs)} recent GitHub pull request update(s).")
    daily_summary = " ".join(parts).strip() or "Collected daily repository activity."

    top_subjects = [c["subject"] for c in commits[:3]] or [
        e.get("summary", "") for e in logs[:2] if e.get("summary")
    ]
    bullet_block = "\n".join(f"- {item}" for item in top_subjects[:4]) or f"- {daily_summary}"
    linkedin_post = (
        f"Engineering progress update ({day}):\n\n"
        f"{bullet_block}\n\n"
        f"Verified checks across {len(files) or len(logs)} updated area(s) on branch `{branch}`."
    )

    x_seed = top_subjects[0] if top_subjects else daily_summary
    x_post = _trim_x_post(
        f"Shipped {len(commits)} update(s) on {branch}: {x_seed}"
        if commits
        else f"Daily engineering update ({day}): {x_seed}"
    )

    standup_note = (
        f"Done: {'; '.join(top_subjects[:3]) or daily_summary}. "
        f"Scope: {len(files)} file(s) on {branch}."
    )

    return {
        "daily_summary": daily_summary,
        "highlights": highlights,
        "linkedin_post": linkedin_post,
        "x_post": x_post,
        "standup_note": standup_note,
        "cited_commits": [c["sha"] for c in commits[:6]],
        "filtered_commits": [],
        "provider": "deterministic",
    }


def summarize_achievements(
    achievements: dict,
    offline: bool = False,
    gemini_api_key: str | None = None,
    ollama_url: str | None = None,
) -> dict:
    """Summarize daily commits, logs, and PRs into a progress digest and social drafts."""
    load_dotenv()
    settings = load_settings()

    commits = list(achievements.get("commits", []))
    logs = list(achievements.get("daily_log_entries", []))
    prs = list(achievements.get("github_prs", []))
    if not (commits or logs or prs):
        return {
            "daily_summary": "No commits, DAILY_LOG.md entries, or pull requests found in the selected window.",
            "highlights": [],
            "linkedin_post": "",
            "x_post": "",
            "standup_note": "",
            "cited_commits": [],
            "filtered_commits": [],
            "provider": "none",
        }

    prompt = _build_achievement_prompt(achievements)
    key = (
        gemini_api_key
        if gemini_api_key is not None
        else os.environ.get("GEMINI_API_KEY", "").strip()
    )
    if not offline and key:
        parsed = _call_gemini(
            prompt, key, model=settings.gemini_model, parser=_parse_achievement_json
        )
        if parsed:
            verified = _verify_achievement_citations(parsed, commits)
            verified["provider"] = "gemini"
            return verified

    resolved_ollama = _normalize_ollama_url(ollama_url or settings.ollama_url)
    parsed = _call_ollama(
        prompt, resolved_ollama, model=settings.ollama_model, parser=_parse_achievement_json
    )
    if parsed:
        verified = _verify_achievement_citations(parsed, commits)
        verified["provider"] = "ollama"
        return verified

    return _deterministic_achievement_summary(achievements)
