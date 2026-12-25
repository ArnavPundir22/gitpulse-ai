"""Git repository inspection, safe diffing, commit/push, and DAILY_LOG.md writer."""

from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


class GitOpsError(Exception):
    """Structured error raised for invalid repositories or git command failures."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _run_git(
    repo_path: Path, args: list[str], timeout: int = 30
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        errors="replace",
        env=env,
        timeout=timeout,
    )


def _validate_rel_path(rel_path: str) -> str:
    """Reject traversal, absolute paths, or null bytes in repo-relative paths."""
    if not rel_path or "\x00" in rel_path:
        raise GitOpsError("invalid_path", f"Unsafe or empty path: {rel_path!r}")
    norm = rel_path.replace("\\", "/")
    if norm.startswith("/") or PurePosixPath(norm).is_absolute():
        raise GitOpsError("invalid_path", f"Absolute path not allowed: {rel_path!r}")
    parts = PurePosixPath(norm).parts
    if ".." in parts:
        raise GitOpsError("invalid_path", f"Path traversal not allowed: {rel_path!r}")
    return str(PurePosixPath(norm))


def validate_repo(repo_path: str | Path) -> Path:
    """Canonicalize and verify repo_path is inside a valid git work tree."""
    if repo_path is None:
        raise GitOpsError("invalid_repo", "Repository path is required.")
    raw = str(repo_path).strip()
    if not raw or "\x00" in raw:
        raise GitOpsError("invalid_repo", "Repository path is empty or invalid.")

    candidate = Path(raw).expanduser()
    if not candidate.exists() or not candidate.is_dir():
        raise GitOpsError("invalid_repo", f"Directory does not exist: {raw}")

    resolved = candidate.resolve()
    inside = _run_git(resolved, ["rev-parse", "--is-inside-work-tree"])
    if inside.returncode != 0 or inside.stdout.strip().lower() != "true":
        raise GitOpsError("not_a_git_repo", f"Not inside a git work tree: {resolved}")

    toplevel = _run_git(resolved, ["rev-parse", "--show-toplevel"])
    if toplevel.returncode != 0 or not toplevel.stdout.strip():
        raise GitOpsError("not_a_git_repo", f"Unable to resolve git root: {resolved}")
    return Path(toplevel.stdout.strip()).resolve()


def _parse_porcelain_z(
    raw_z: str,
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Parse `git status --porcelain=v1 -z -uall` output safely."""
    changed: list[str] = []
    deleted: list[str] = []
    untracked: list[str] = []
    status_lines: list[str] = []
    seen_changed: set[str] = set()

    tokens = raw_z.split("\x00")
    i = 0
    while i < len(tokens):
        entry = tokens[i]
        i += 1
        if not entry or len(entry) < 4:
            continue
        xy = entry[:2]
        path_str = _validate_rel_path(entry[3:])
        if xy[0] in ("R", "C") and i < len(tokens):
            orig = tokens[i]
            i += 1
            status_lines.append(f"{xy} {orig} -> {path_str}")
        else:
            status_lines.append(f"{xy} {path_str}")

        if path_str not in seen_changed:
            seen_changed.add(path_str)
            changed.append(path_str)

        if xy == "??":
            untracked.append(path_str)
        elif xy[1] == "D" or (xy[0] == "D" and xy[1] == " "):
            deleted.append(path_str)

    return changed, deleted, untracked, status_lines


_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_DIFF_HDR_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$")


def _parse_unified_diff(
    diff_text: str,
) -> tuple[list[str], list[str], dict[str, list[int]]]:
    """Filter binary sections and extract 1-based added line numbers per file."""
    if not diff_text:
        return [], [], {}

    sections = re.split(r"(?=^diff --git )", diff_text, flags=re.MULTILINE)
    text_sections: list[str] = []
    binary_files: list[str] = []
    added_lines: dict[str, list[int]] = {}

    for sec in sections:
        if not sec.strip():
            continue
        lines = sec.splitlines()
        cur_file: str | None = None
        m_hdr = _DIFF_HDR_RE.match(lines[0])
        if m_hdr:
            cur_file = _validate_rel_path(m_hdr.group(2))

        for ln in lines[1:6]:
            if ln.startswith("+++ b/"):
                cur_file = _validate_rel_path(ln[6:])
                break

        is_binary = any(
            ln == "GIT binary patch"
            or (ln.startswith("Binary files ") and ln.endswith(" differ"))
            for ln in lines
        )
        if is_binary:
            if cur_file and cur_file not in binary_files:
                binary_files.append(cur_file)
            text_sections.append(f"[binary file omitted: {cur_file or 'unknown'}]\n")
            continue

        text_sections.append(sec if sec.endswith("\n") else sec + "\n")
        if cur_file is None:
            continue

        new_line_no = 0
        in_hunk = False
        file_added = added_lines.setdefault(cur_file, [])
        for ln in lines:
            m_hunk = _HUNK_RE.match(ln)
            if m_hunk:
                new_line_no = int(m_hunk.group(1))
                in_hunk = True
                continue
            if not in_hunk:
                continue
            if ln.startswith("+") and not ln.startswith("+++ "):
                file_added.append(new_line_no)
                new_line_no += 1
            elif ln.startswith(" "):
                new_line_no += 1

    return text_sections, binary_files, added_lines


def _build_untracked_preview(
    root: Path, rel_path: str
) -> tuple[str, bool, list[int]]:
    """Synthesize unified-diff preview for an untracked file or mark binary."""
    fp = (root / rel_path).resolve()
    try:
        fp.relative_to(root)
    except ValueError as exc:
        raise GitOpsError("invalid_path", f"Path escapes repo: {rel_path}") from exc

    if not fp.is_file():
        return "", False, []

    raw_bytes = fp.read_bytes()
    if b"\x00" in raw_bytes[:8192]:
        return f"[binary untracked file omitted: {rel_path}]\n", True, []

    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if not lines:
        hdr = (
            f"diff --git a/{rel_path} b/{rel_path}\n"
            f"new file mode 100644\n--- /dev/null\n+++ b/{rel_path}\n"
        )
        return hdr, False, []

    body = "\n".join(f"+{ln}" for ln in lines)
    section = (
        f"diff --git a/{rel_path} b/{rel_path}\n"
        f"new file mode 100644\n"
        f"--- /dev/null\n"
        f"+++ b/{rel_path}\n"
        f"@@ -0,0 +1,{len(lines)} @@\n"
        f"{body}\n"
    )
    return section, False, list(range(1, len(lines) + 1))


def _truncate_utf8(text: str, max_bytes: int) -> tuple[str, bool]:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text, False
    notice = (
        f"\n\n... [DIFF TRUNCATED: exceeded max_diff_bytes={max_bytes}; "
        f"total_bytes={len(encoded)}] ...\n"
    )
    budget = max(0, max_bytes - len(notice.encode("utf-8")))
    sliced = encoded[:budget].decode("utf-8", errors="ignore")
    return sliced + notice, True


def _parse_name_status_z(raw_z: str) -> tuple[list[str], list[str], list[str]]:
    """Parse `git diff --name-status -z` output into changed, deleted, and status lines."""
    changed: list[str] = []
    deleted: list[str] = []
    status_lines: list[str] = []
    seen: set[str] = set()

    tokens = raw_z.split("\x00")
    i = 0
    while i < len(tokens):
        code = tokens[i]
        i += 1
        if not code:
            continue
        kind = code[0]
        if kind in ("R", "C") and i + 1 < len(tokens):
            old_p = _validate_rel_path(tokens[i])
            new_p = _validate_rel_path(tokens[i + 1])
            i += 2
            path_str = new_p
            status_lines.append(f"{code} {old_p} -> {new_p}")
        elif i < len(tokens):
            path_str = _validate_rel_path(tokens[i])
            i += 1
            status_lines.append(f"{code} {path_str}")
        else:
            break

        if path_str not in seen:
            seen.add(path_str)
            changed.append(path_str)
        if kind == "D":
            deleted.append(path_str)

    return changed, deleted, status_lines


def _resolve_diff_range(root: Path, base_ref: str) -> str:
    """Resolve base_ref (e.g. origin/main or SHA) to a valid git diff range against HEAD."""
    cand = base_ref.strip()
    if not cand or "\x00" in cand:
        raise GitOpsError("invalid_base_ref", "Base ref cannot be empty.")

    candidates = [cand]
    if cand.startswith("origin/"):
        candidates.append(cand[len("origin/"):])

    resolved = None
    for ref in candidates:
        res = _run_git(root, ["rev-parse", "--verify", ref])
        if res.returncode == 0:
            resolved = ref
            break
    if not resolved:
        raise GitOpsError("invalid_base_ref", f"Base ref not found: {base_ref}")

    mb = _run_git(root, ["merge-base", resolved, "HEAD"])
    return f"{resolved}...HEAD" if mb.returncode == 0 else f"{resolved}..HEAD"


def get_repo_snapshot(
    repo_path: str | Path, max_diff_bytes: int = 24000, base_ref: str | None = None
) -> dict:
    """Inspect repo state, status, branch/HEAD, diff (working tree or base_ref..HEAD), and untracked previews."""
    root = validate_repo(repo_path)

    head_res = _run_git(root, ["rev-parse", "--verify", "HEAD"])
    unborn_head = head_res.returncode != 0

    sym_res = _run_git(root, ["symbolic-ref", "-q", "--short", "HEAD"])
    if sym_res.returncode == 0 and sym_res.stdout.strip():
        detached_head = False
        sym_branch = sym_res.stdout.strip()
        branch = f"UNBORN ({sym_branch})" if unborn_head else sym_branch
    else:
        detached_head = True
        if unborn_head:
            branch = "UNBORN (detached)"
        else:
            sha_res = _run_git(root, ["rev-parse", "--short", "HEAD"])
            branch = f"HEAD ({sha_res.stdout.strip() or 'unknown'})"

    remote_res = _run_git(root, ["remote"])
    has_remote = bool(remote_res.stdout.strip())

    if base_ref is not None and base_ref.strip():
        if unborn_head:
            raise GitOpsError("unborn_head", "Cannot diff base_ref against unborn HEAD.")
        diff_range = _resolve_diff_range(root, base_ref)
        ns_res = _run_git(root, ["diff", "--name-status", "-z", diff_range])
        if ns_res.returncode != 0:
            raise GitOpsError(
                "git_diff_failed",
                ns_res.stderr.strip() or "git diff --name-status failed",
            )
        changed_files, deleted_files, status_porcelain = _parse_name_status_z(ns_res.stdout)
        untracked_files: list[str] = []
        diff_res = _run_git(root, ["diff", "--no-color", "--unified=3", diff_range])
        stat_res = _run_git(root, ["diff", "--stat", diff_range])
    else:
        status_res = _run_git(root, ["status", "--porcelain=v1", "-z", "-uall"])
        if status_res.returncode != 0:
            raise GitOpsError(
                "git_status_failed",
                status_res.stderr.strip() or "git status failed",
            )
        changed_files, deleted_files, untracked_files, status_porcelain = _parse_porcelain_z(
            status_res.stdout
        )

        if unborn_head:
            diff_res = _run_git(root, ["diff", "--cached", "--no-color", "--unified=3"])
            stat_res = _run_git(root, ["diff", "--cached", "--stat"])
        else:
            diff_res = _run_git(root, ["diff", "HEAD", "--no-color", "--unified=3"])
            stat_res = _run_git(root, ["diff", "--stat", "HEAD"])

    sections, binary_files, added_lines = _parse_unified_diff(diff_res.stdout)

    for rel in untracked_files:
        sec, is_bin, added = _build_untracked_preview(root, rel)
        if is_bin and rel not in binary_files:
            binary_files.append(rel)
        if sec:
            sections.append(sec)
        if added:
            added_lines[rel] = added

    stat_parts = [stat_res.stdout.strip()] if stat_res.stdout.strip() else []
    if untracked_files:
        stat_parts.append(
            "Untracked files: " + ", ".join(untracked_files)
        )
    diff_stat = "\n".join(stat_parts)

    raw_diff, diff_truncated = _truncate_utf8("".join(sections), max_diff_bytes)

    return {
        "repo_path": str(root),
        "branch": branch,
        "base_ref": base_ref.strip() if base_ref and base_ref.strip() else None,
        "unborn_head": unborn_head,
        "detached_head": detached_head,
        "has_remote": has_remote,
        "has_changes": bool(changed_files),
        "changed_files": changed_files,
        "deleted_files": deleted_files,
        "binary_files": binary_files,
        "untracked_files": untracked_files,
        "added_lines_by_file": added_lines,
        "raw_diff": raw_diff,
        "diff_truncated": diff_truncated,
        "diff_stat": diff_stat,
        "status_porcelain": status_porcelain,
    }


def commit_and_push(
    repo_path: str | Path, commit_msg: str, push: bool = False
) -> dict:
    """Stage all changes, commit, and optionally push (safe dry-run if no remote/detached)."""
    root = validate_repo(repo_path)
    msg = (commit_msg or "").strip()
    if not msg:
        raise GitOpsError("empty_commit_message", "Commit message cannot be empty.")

    status_res = _run_git(root, ["status", "--porcelain=v1", "-z", "-uall"])
    if not status_res.stdout.strip("\x00"):
        raise GitOpsError("clean_working_tree", "Working tree has no changes to commit.")

    add_res = _run_git(root, ["add", "-A"])
    if add_res.returncode != 0:
        raise GitOpsError(
            "git_add_failed", add_res.stderr.strip() or "git add -A failed."
        )

    commit_res = _run_git(root, ["commit", "-m", msg])
    if commit_res.returncode != 0:
        raise GitOpsError(
            "git_commit_failed",
            commit_res.stderr.strip() or commit_res.stdout.strip() or "git commit failed.",
        )

    sha = _run_git(root, ["rev-parse", "--short", "HEAD"]).stdout.strip()
    sym = _run_git(root, ["symbolic-ref", "-q", "--short", "HEAD"])
    detached = sym.returncode != 0 or not sym.stdout.strip()
    branch = f"HEAD ({sha})" if detached else sym.stdout.strip()

    if not push:
        return {
            "committed": True,
            "commit_sha": sha,
            "branch": branch,
            "pushed": False,
            "push_status": "skipped",
            "push_message": "Push not requested.",
        }

    remotes = [r.strip() for r in _run_git(root, ["remote"]).stdout.splitlines() if r.strip()]
    if not remotes:
        return {
            "committed": True,
            "commit_sha": sha,
            "branch": branch,
            "pushed": False,
            "push_status": "dry_run",
            "push_message": "No git remote configured; commit kept locally (dry-run).",
        }
    if detached:
        return {
            "committed": True,
            "commit_sha": sha,
            "branch": branch,
            "pushed": False,
            "push_status": "dry_run",
            "push_message": "Detached HEAD; skipped push (dry-run).",
        }

    remote = "origin" if "origin" in remotes else remotes[0]
    push_res = _run_git(root, ["push", "-u", remote, branch], timeout=60)
    if push_res.returncode == 0:
        return {
            "committed": True,
            "commit_sha": sha,
            "branch": branch,
            "pushed": True,
            "push_status": "pushed",
            "push_message": f"Pushed {branch} to {remote}.",
        }

    err = push_res.stderr.strip() or push_res.stdout.strip() or "git push failed."
    return {
        "committed": True,
        "commit_sha": sha,
        "branch": branch,
        "pushed": False,
        "push_status": "error",
        "push_message": err,
    }


def append_daily_log(repo_path: str | Path, entry: dict) -> str:
    """Append a timestamped Markdown entry to DAILY_LOG.md in the repository root."""
    root = validate_repo(repo_path)
    log_path = root / "DAILY_LOG.md"

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    branch = str(entry.get("branch") or "unknown")
    commit_sha = str(entry.get("commit_sha") or "uncommitted")
    daily_update = str(entry.get("daily_update") or "").strip() or "No summary provided."
    cited_files = entry.get("cited_files") or []
    risk_notes = entry.get("risk_notes") or []

    lines = [
        f"## {timestamp} — `{branch}` (`{commit_sha}`)",
        "",
        daily_update,
        "",
        "**Cited Files:** "
        + (", ".join(f"`{f}`" for f in cited_files) if cited_files else "None"),
    ]
    if risk_notes:
        lines.append("")
        lines.append("**Risk Notes:**")
        for note in risk_notes:
            lines.append(f"- {note}")
    lines.extend(["", "---", ""])

    if not log_path.exists():
        log_path.write_text("# Daily Engineering Log\n\n" + "\n".join(lines), encoding="utf-8")
    else:
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines))

    return str(log_path)


def get_recent_commits(
    repo_path: str | Path, since: str = "24 hours ago", limit: int = 25
) -> list[dict]:
    """Return recent commits with touched files within the requested time window."""
    root = validate_repo(repo_path)
    if _run_git(root, ["rev-parse", "--verify", "HEAD"]).returncode != 0:
        return []

    bounded_limit = max(1, min(int(limit), 100))
    args = [
        "log",
        f"-n{bounded_limit}",
        "--date=iso-strict",
        "--name-only",
        "--pretty=format:__GITPULSE_COMMIT__%x1f%h%x1f%an%x1f%ad%x1f%s",
    ]
    clean_since = (since or "").strip()
    if clean_since and clean_since.lower() != "all":
        args.append(f"--since={clean_since}")

    res = _run_git(root, args)
    if res.returncode != 0:
        raise GitOpsError(
            "git_log_failed", res.stderr.strip() or "git log failed."
        )

    commits: list[dict] = []
    current: dict | None = None
    seen_files: set[str] = set()

    for line in res.stdout.splitlines():
        if line.startswith("__GITPULSE_COMMIT__\x1f"):
            parts = line.split("\x1f", 4)
            if len(parts) == 5:
                current = {
                    "sha": parts[1],
                    "author": parts[2],
                    "date": parts[3],
                    "subject": parts[4],
                    "files": [],
                }
                seen_files = set()
                commits.append(current)
            continue

        file_path = line.strip()
        if current is not None and file_path and file_path not in seen_files:
            seen_files.add(file_path)
            current["files"].append(file_path)

    return commits


def _read_daily_log_entries(log_path: Path, limit: int = 15) -> list[dict]:
    """Parse newest entries from DAILY_LOG.md without loading unbounded history."""
    if not log_path.is_file():
        return []

    raw = log_path.read_text(encoding="utf-8", errors="replace")
    if raw.startswith("# Daily Engineering Log"):
        _, _, raw = raw.partition("\n\n")

    entries: list[dict] = []
    for block in raw.split("\n---"):
        lines = [ln.strip() for ln in block.strip().splitlines() if ln.strip()]
        if not lines:
            continue
        heading = lines[0][3:].strip() if lines[0].startswith("## ") else lines[0]
        body_lines = [
            ln
            for ln in lines[1:]
            if not ln.startswith("**Cited Files:**") and not ln.startswith("**Risk Notes:**")
        ]
        summary = " ".join(body_lines).strip()
        if heading or summary:
            entries.append({"heading": heading, "summary": summary})

    return list(reversed(entries[-max(1, limit) :]))


def collect_daily_achievements(
    repo_path: str | Path, since: str = "24 hours ago", limit: int = 25
) -> dict:
    """Collect recent commits and DAILY_LOG.md entries for daily achievement digests."""
    root = validate_repo(repo_path)

    sym_res = _run_git(root, ["symbolic-ref", "-q", "--short", "HEAD"])
    if sym_res.returncode == 0 and sym_res.stdout.strip():
        branch = sym_res.stdout.strip()
    else:
        sha_res = _run_git(root, ["rev-parse", "--short", "HEAD"])
        branch = f"HEAD ({sha_res.stdout.strip()})" if sha_res.returncode == 0 else "HEAD"

    commits = get_recent_commits(root, since=since, limit=limit)
    log_entries = _read_daily_log_entries(root / "DAILY_LOG.md", limit=15)

    touched_files: list[str] = []
    seen_files: set[str] = set()
    for commit in commits:
        for fp in commit.get("files", []):
            if fp not in seen_files:
                seen_files.add(fp)
                touched_files.append(fp)

    return {
        "repo_path": str(root),
        "branch": branch,
        "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "since": since,
        "commits": commits,
        "daily_log_entries": log_entries,
        "github_prs": [],
        "touched_files": touched_files,
        "has_activity": bool(commits or log_entries),
    }


def write_achievements_file(
    repo_path: str | Path, markdown_section: str, date_label: str | None = None
) -> str:
    """Create or idempotently update today's section in ACHIEVEMENTS.md."""
    root = validate_repo(repo_path)
    out_path = root / "ACHIEVEMENTS.md"
    day = (date_label or datetime.now(timezone.utc).strftime("%Y-%m-%d")).strip()
    start_tag = f"<!-- gitpulse-achievements:{day} -->"
    end_tag = f"<!-- /gitpulse-achievements:{day} -->"
    section = markdown_section.strip()
    block = f"{start_tag}\n{section}\n{end_tag}"

    if not out_path.exists():
        out_path.write_text(f"# Daily Achievements\n\n{block}\n", encoding="utf-8")
        return str(out_path)

    existing = out_path.read_text(encoding="utf-8", errors="replace")
    pattern = re.compile(
        re.escape(start_tag) + r".*?" + re.escape(end_tag), re.DOTALL
    )
    if pattern.search(existing):
        updated = pattern.sub(lambda _m: block, existing, count=1)
        out_path.write_text(updated, encoding="utf-8")
        return str(out_path)

    sep = "\n---\n\n" if existing.strip() else ""
    out_path.write_text(existing.rstrip() + sep + block + "\n", encoding="utf-8")
    return str(out_path)
