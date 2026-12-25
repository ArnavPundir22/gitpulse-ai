"""Local HTTP server for the GitPulse review dashboard and JSON API."""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from gitpulse import __version__, load_dotenv
from gitpulse.automation.runner import format_digest_markdown
from gitpulse.config import load_settings
from gitpulse.core.checks import run_all_checks
from gitpulse.core.git_ops import (
    GitOpsError,
    append_daily_log,
    collect_daily_achievements,
    commit_and_push,
    get_repo_snapshot,
    validate_repo,
    write_achievements_file,
)
from gitpulse.providers.summarizer import summarize_achievements, summarize_changes

_INDEX_PATH = Path(__file__).with_name("static") / "index.html"
_MAX_BODY_BYTES = 1_048_576


def _json_response(
    handler: BaseHTTPRequestHandler, status: int, payload: dict
) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict:
    raw_len = handler.headers.get("Content-Length", "0").strip()
    try:
        length = int(raw_len)
    except ValueError as exc:
        raise ValueError("Invalid Content-Length header.") from exc
    if length < 0 or length > _MAX_BODY_BYTES:
        raise ValueError("Request body size out of bounds.")
    if length == 0:
        return {}
    raw = handler.rfile.read(length)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid JSON request body.") from exc
    if not isinstance(parsed, dict):
        raise ValueError("JSON body must be an object.")
    return parsed


class _GitPulseServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        default_repo: Path,
    ) -> None:
        self.default_repo = Path(default_repo).resolve()
        super().__init__(server_address, RequestHandlerClass)


class GitPulseHandler(BaseHTTPRequestHandler):
    """HTTP request handler for the GitPulse web UI and REST API."""

    server: _GitPulseServer

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        if os.environ.get("GITPULSE_QUIET") == "1":
            return
        super().log_message(format, *args)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/":
            if not _INDEX_PATH.is_file():
                _json_response(
                    self, 500, {"error": "missing_ui", "message": "Static UI asset missing."}
                )
                return
            html = _INDEX_PATH.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html)
            return

        if path == "/api/health":
            _json_response(
                self,
                200,
                {
                    "status": "ok",
                    "service": "gitpulse",
                    "version": __version__,
                    "default_repo": str(self.server.default_repo),
                },
            )
            return

        if path in ("/api/scan", "/api/approve", "/api/digest", "/api/digest/approve"):
            _json_response(
                self, 405, {"error": "method_not_allowed", "message": "Use POST."}
            )
            return

        _json_response(self, 404, {"error": "not_found", "message": "Route not found."})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path not in ("/api/scan", "/api/approve", "/api/digest", "/api/digest/approve"):
            if path in ("/", "/api/health"):
                _json_response(
                    self, 405, {"error": "method_not_allowed", "message": "Use GET."}
                )
                return
            _json_response(
                self, 404, {"error": "not_found", "message": "Route not found."}
            )
            return

        try:
            data = _read_json_body(self)
        except ValueError as exc:
            _json_response(self, 400, {"error": "bad_request", "message": str(exc)})
            return

        try:
            if path == "/api/scan":
                self._handle_scan(data)
            elif path == "/api/approve":
                self._handle_approve(data)
            elif path == "/api/digest":
                self._handle_digest(data)
            elif path == "/api/digest/approve":
                self._handle_digest_approve(data)
        except GitOpsError as exc:
            _json_response(self, 400, {"error": exc.code, "message": exc.message})
        except Exception as exc:  # pragma: no cover
            _json_response(
                self, 500, {"error": "internal_error", "message": str(exc)}
            )

    def _resolve_repo_input(self, data: dict) -> Path:
        raw_repo = data.get("repo_path")
        repo_input = (
            str(raw_repo).strip()
            if raw_repo is not None and str(raw_repo).strip()
            else str(self.server.default_repo)
        )
        return validate_repo(repo_input)

    def _handle_scan(self, data: dict) -> None:
        settings = load_settings()
        offline = bool(data.get("offline", False))
        root = self._resolve_repo_input(data)
        snapshot = get_repo_snapshot(root, max_diff_bytes=settings.max_diff_bytes)
        checks = run_all_checks(
            root, snapshot=snapshot, test_timeout_sec=settings.test_timeout_sec
        )
        summary = summarize_changes(snapshot, checks, offline=offline)

        safe_snapshot = dict(snapshot)
        safe_snapshot["raw_diff"] = checks["masked_diff"]

        _json_response(
            self,
            200,
            {
                "repo_path": str(root),
                "snapshot": safe_snapshot,
                "checks": checks,
                "summary": summary,
            },
        )

    def _handle_approve(self, data: dict) -> None:
        action = str(data.get("action") or "").strip()
        if action not in ("commit", "commit_push", "log_only", "reject"):
            _json_response(
                self,
                400,
                {
                    "error": "invalid_action",
                    "message": "action must be one of: commit, commit_push, log_only, reject.",
                },
            )
            return

        root = self._resolve_repo_input(data)

        if action == "reject":
            _json_response(
                self,
                200,
                {
                    "action": "reject",
                    "status": "rejected",
                    "committed": False,
                    "pushed": False,
                    "log_written": False,
                    "message": "Changes rejected; working tree left untouched.",
                },
            )
            return

        snapshot = get_repo_snapshot(root)
        raw_cited = data.get("cited_files")
        cited_files = (
            [str(x) for x in raw_cited]
            if isinstance(raw_cited, list)
            else list(snapshot["changed_files"])
        )
        raw_risks = data.get("risk_notes")
        risk_notes = [str(x) for x in raw_risks] if isinstance(raw_risks, list) else []

        if action == "log_only":
            daily_update = str(data.get("daily_update") or "").strip()
            if not daily_update:
                daily_update = (
                    f"Snapshot on {snapshot['branch']} with "
                    f"{len(snapshot['changed_files'])} changed file(s)."
                )
            log_path = append_daily_log(
                root,
                {
                    "branch": snapshot["branch"],
                    "commit_sha": "working-tree",
                    "daily_update": daily_update,
                    "cited_files": cited_files,
                    "risk_notes": risk_notes,
                },
            )
            _json_response(
                self,
                200,
                {
                    "action": "log_only",
                    "status": "logged",
                    "committed": False,
                    "pushed": False,
                    "log_written": True,
                    "log_path": log_path,
                    "message": "Saved daily log entry without committing.",
                },
            )
            return

        if not snapshot["has_changes"]:
            _json_response(
                self,
                400,
                {
                    "error": "clean_working_tree",
                    "message": "Working tree has no changes to commit.",
                },
            )
            return

        commit_msg = str(data.get("commit_msg") or "").strip()
        if not commit_msg:
            _json_response(
                self,
                400,
                {
                    "error": "empty_commit_message",
                    "message": "Commit message cannot be empty.",
                },
            )
            return

        checks = run_all_checks(root, snapshot=snapshot)
        if checks["blocked"]:
            _json_response(
                self,
                409,
                {
                    "error": "checks_blocked",
                    "message": "Commit blocked by security/quality gate.",
                    "block_reasons": checks["block_reasons"],
                    "checks": checks,
                },
            )
            return

        commit_res = commit_and_push(
            root, commit_msg, push=(action == "commit_push")
        )
        daily_update = str(data.get("daily_update") or "").strip() or commit_msg
        log_path = append_daily_log(
            root,
            {
                "branch": commit_res["branch"],
                "commit_sha": commit_res["commit_sha"],
                "daily_update": daily_update,
                "cited_files": cited_files,
                "risk_notes": risk_notes,
            },
        )

        _json_response(
            self,
            200,
            {
                "action": action,
                "status": "committed",
                **commit_res,
                "log_written": True,
                "log_path": log_path,
                "checks": checks,
            },
        )

    def _handle_digest(self, data: dict) -> None:
        offline = bool(data.get("offline", False))
        since = str(data.get("since") or "24 hours ago").strip() or "24 hours ago"
        root = self._resolve_repo_input(data)
        achievements = collect_daily_achievements(root, since=since)
        digest = summarize_achievements(achievements, offline=offline)
        markdown = format_digest_markdown(
            {"repo_path": str(root), "achievements": achievements, "digest": digest}
        )
        _json_response(
            self,
            200,
            {
                "repo_path": str(root),
                "achievements": achievements,
                "digest": digest,
                "markdown": markdown,
            },
        )

    def _handle_digest_approve(self, data: dict) -> None:
        action = str(data.get("action") or "").strip()
        if action not in ("save", "reject"):
            _json_response(
                self,
                400,
                {
                    "error": "invalid_action",
                    "message": "action must be one of: save, reject.",
                },
            )
            return

        root = self._resolve_repo_input(data)
        if action == "reject":
            _json_response(
                self,
                200,
                {
                    "action": "reject",
                    "status": "rejected",
                    "saved": False,
                    "message": "Achievement digest discarded; ACHIEVEMENTS.md left untouched.",
                },
            )
            return

        daily_summary = str(data.get("daily_summary") or "").strip()
        linkedin_post = str(data.get("linkedin_post") or "").strip()
        x_post = str(data.get("x_post") or "").strip()
        standup_note = str(data.get("standup_note") or "").strip()
        if not (daily_summary or linkedin_post or x_post or standup_note):
            _json_response(
                self,
                400,
                {
                    "error": "empty_digest",
                    "message": "Digest summary or social draft cannot be empty.",
                },
            )
            return

        raw_highlights = data.get("highlights")
        highlights = (
            [str(x).strip() for x in raw_highlights if str(x).strip()]
            if isinstance(raw_highlights, list)
            else []
        )
        day = str(data.get("date") or "").strip() or None
        lines = [f"## Approved Daily Achievement Digest — {day or 'Latest'}", ""]
        if daily_summary:
            lines.extend(["### Daily Progress Summary", "", daily_summary, ""])
        if highlights:
            lines.append("### Key Achievements")
            lines.extend(f"- {item}" for item in highlights)
            lines.append("")
        if linkedin_post:
            lines.extend(["### Approved LinkedIn Draft", "```text", linkedin_post, "```", ""])
        if x_post:
            lines.extend(["### Approved X / Twitter Draft", "```text", x_post, "```", ""])
        if standup_note:
            lines.extend(["### Approved Standup Note", "```text", standup_note, "```", ""])

        out_path = write_achievements_file(root, "\n".join(lines), date_label=day)
        _json_response(
            self,
            200,
            {
                "action": "save",
                "status": "saved",
                "saved": True,
                "achievements_path": out_path,
                "message": f"Saved approved daily achievements to {out_path}.",
            },
        )


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    default_repo: Path | None = None,
) -> ThreadingHTTPServer:
    """Create and configure a ThreadingHTTPServer for GitPulse."""
    resolved_default = Path(default_repo or Path.cwd()).resolve()
    return _GitPulseServer((host, port), GitPulseHandler, default_repo=resolved_default)


def serve(
    host: str | None = None,
    port: int | None = None,
    default_repo: Path | None = None,
) -> int:
    load_dotenv()
    settings = load_settings()
    bind_host = host or settings.host
    bind_port = port if port is not None else settings.port
    target_repo = default_repo or Path(os.environ.get("GITPULSE_REPO") or Path.cwd())
    server = create_server(host=bind_host, port=bind_port, default_repo=target_repo)
    print(f"GitPulse listening on http://{bind_host}:{bind_port} (default_repo={server.default_repo})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down GitPulse.")
    finally:
        server.server_close()
    return 0
