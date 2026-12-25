"""Unit tests for gitpulse.providers.summarizer."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from gitpulse import load_dotenv  # noqa: E402
from gitpulse.core.checks import scan_secrets_and_mask  # noqa: E402
from gitpulse.providers.summarizer import (  # noqa: E402
    summarize_achievements,
    summarize_changes,
)


class _MockHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _MockHTTPResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _start_local_ollama(handler_state: dict) -> tuple[ThreadingHTTPServer, str]:
    class OllamaHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8")
            handler_state.setdefault("paths", []).append(self.path)
            handler_state["requests"].append(json.loads(raw))
            status = handler_state.get("status", 200)
            body = json.dumps(handler_state.get("response", {})).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), OllamaHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/api/generate"


def _sample_snapshot_and_checks(with_secret: bool = False) -> tuple[dict, dict, str]:
    raw_secret = "sk-live-" + "ExampleSecretPrompt998877"
    diff_line = f'+API_KEY = "{raw_secret}"' if with_secret else "+return sum(x)"
    raw_diff = (
        "diff --git a/app.py b/app.py\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,2 +1,3 @@\n"
        " def calc(x):\n"
        f"{diff_line}\n"
    )
    secrets_res = scan_secrets_and_mask(raw_diff)
    snapshot = {
        "branch": "main",
        "has_changes": True,
        "changed_files": ["app.py"],
        "diff_stat": " app.py | 1 +\n 1 file changed, 1 insertion(+)",
        "diff_truncated": False,
        "raw_diff": raw_diff,
    }
    checks_result = {
        "blocked": not secrets_res["passed"],
        "ast": {
            "passed": True,
            "syntax_errors": [],
            "warnings": [],
            "changed_functions": ["app.py:calc"],
        },
        "secrets": secrets_res,
        "tests": {"status": "PASS", "passed": True, "runner": "unittest"},
        "masked_diff": secrets_res["masked_diff"],
    }
    return snapshot, checks_result, raw_secret


class TestSummarizer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_dotenv_loading_and_no_key_leak(self) -> None:
        env_file = self.tmp_dir / ".env"
        secret_api_key = "AIza" + "FakeGeminiKeyForDotenvTest123456"
        env_file.write_text(
            f'# comment line\n\nexport GEMINI_API_KEY="{secret_api_key}"\n',
            encoding="utf-8",
        )
        old_val = os.environ.pop("GEMINI_API_KEY", None)
        try:
            load_dotenv(env_file)
            self.assertEqual(os.environ.get("GEMINI_API_KEY"), secret_api_key)

            snapshot, checks_result, _ = _sample_snapshot_and_checks(with_secret=False)
            captured: dict = {}

            def fake_urlopen(req, timeout=15):
                captured["url"] = req.full_url
                captured["body"] = req.data.decode("utf-8")
                return _MockHTTPResponse(
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "text": json.dumps(
                                                {
                                                    "commit_msg": "Update calc in app.py",
                                                    "daily_update": "Updated calc helper.",
                                                    "cited_files": ["app.py"],
                                                    "risk_notes": [],
                                                }
                                            )
                                        }
                                    ]
                                }
                            }
                        ]
                    }
                )

            stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
            with (
                patch("urllib.request.urlopen", side_effect=fake_urlopen),
                patch("sys.stdout", stdout_buf),
                patch("sys.stderr", stderr_buf),
            ):
                res = summarize_changes(snapshot, checks_result)

            self.assertEqual(res["provider"], "gemini")
            self.assertNotIn(secret_api_key, captured["body"])
            self.assertNotIn(secret_api_key, json.dumps(res))
            self.assertNotIn(secret_api_key, stdout_buf.getvalue())
            self.assertNotIn(secret_api_key, stderr_buf.getvalue())
        finally:
            if old_val is None:
                os.environ.pop("GEMINI_API_KEY", None)
            else:
                os.environ["GEMINI_API_KEY"] = old_val

    def test_prompt_receives_masked_diff_and_static_stats(self) -> None:
        snapshot, checks_result, raw_secret = _sample_snapshot_and_checks(with_secret=True)
        ollama_state = {
            "requests": [],
            "response": {
                "response": json.dumps(
                    {
                        "commit_msg": "Fix masked secret handling",
                        "daily_update": "Scanned app.py.",
                        "cited_files": ["app.py"],
                        "risk_notes": ["Secret found"],
                    }
                )
            },
        }
        srv, ollama_url = _start_local_ollama(ollama_state)
        try:
            res = summarize_changes(
                snapshot,
                checks_result,
                offline=True,
                gemini_api_key="AIza" + "FakeKeyUnusedOffline",
                ollama_url=ollama_url,
            )
        finally:
            srv.shutdown()
            srv.server_close()

        self.assertEqual(res["provider"], "ollama")
        self.assertEqual(len(ollama_state["requests"]), 1)
        prompt = ollama_state["requests"][0]["prompt"]
        self.assertIn("[REDACTED_SECRET]", prompt)
        self.assertIn("app.py:calc", prompt)
        self.assertIn("Diff Stat:", prompt)
        self.assertNotIn(raw_secret, prompt)

    def test_fallback_chain_and_path_verification(self) -> None:
        snapshot, checks_result, _ = _sample_snapshot_and_checks(with_secret=False)

        fenced = (
            "```json\n"
            + json.dumps(
                {
                    "commit_msg": "Update calc logic",
                    "daily_update": "Refactored calc in app.py.",
                    "cited_files": ["app.py", "unknown.py", "missing/fake.py", "app.py"],
                    "risk_notes": [],
                }
            )
            + "\n```"
        )

        def gemini_ok(_req, timeout=15):
            return _MockHTTPResponse(
                {"candidates": [{"content": {"parts": [{"text": fenced}]}}]}
            )

        with patch("urllib.request.urlopen", side_effect=gemini_ok):
            t1 = summarize_changes(
                snapshot,
                checks_result,
                offline=False,
                gemini_api_key="dummy-key",
            )
        self.assertEqual(t1["provider"], "gemini")
        self.assertEqual(t1["cited_files"], ["app.py"])
        self.assertEqual(t1["filtered_paths"], ["unknown.py", "missing/fake.py"])
        self.assertTrue(any("Filtered unmatched" in n for n in t1["risk_notes"]))

        ollama_state = {
            "requests": [],
            "response": {
                "response": json.dumps(
                    {
                        "commit_msg": "Update calc via Ollama",
                        "daily_update": "Updated calc function.",
                        "cited_files": ["app.py", "invented.py"],
                        "risk_notes": [],
                    }
                )
            },
        }
        srv, ollama_url = _start_local_ollama(ollama_state)
        try:
            real_urlopen = __import__("urllib.request", fromlist=["urlopen"]).urlopen

            def gemini_fail_then_local(req, timeout=15):
                if "googleapis.com" in req.full_url:
                    raise urllib.error.URLError("network error")
                return real_urlopen(req, timeout=timeout)

            with patch("urllib.request.urlopen", side_effect=gemini_fail_then_local):
                t2 = summarize_changes(
                    snapshot,
                    checks_result,
                    offline=False,
                    gemini_api_key="dummy-key",
                    ollama_url=ollama_url,
                )
            self.assertEqual(t2["provider"], "ollama")
            self.assertEqual(t2["cited_files"], ["app.py"])
            self.assertEqual(t2["filtered_paths"], ["invented.py"])
        finally:
            srv.shutdown()
            srv.server_close()

        dead_ollama_url = f"http://127.0.0.1:{srv.server_address[1]}/api/generate"
        t3 = summarize_changes(
            snapshot,
            checks_result,
            offline=True,
            gemini_api_key="dummy-key",
            ollama_url=dead_ollama_url,
        )
        self.assertEqual(t3["provider"], "deterministic")
        self.assertLessEqual(len(t3["commit_msg"]), 72)
        self.assertIn("app.py", t3["cited_files"])
        self.assertIn("Diff stat:", t3["daily_update"])

    def test_ollama_url_without_path_normalizes_to_api_generate(self) -> None:
        snapshot, checks_result, _ = _sample_snapshot_and_checks(with_secret=False)
        ollama_state = {
            "requests": [],
            "paths": [],
            "response": {
                "response": json.dumps(
                    {
                        "commit_msg": "Update calc helper",
                        "daily_update": "Refactored calc in app.py.",
                        "cited_files": ["app.py"],
                        "risk_notes": [],
                    }
                )
            },
        }
        srv, full_url = _start_local_ollama(ollama_state)
        bare_url = full_url.removesuffix("/api/generate")
        old_ollama = os.environ.get("OLLAMA_URL")
        os.environ["OLLAMA_URL"] = bare_url
        try:
            res = summarize_changes(
                snapshot,
                checks_result,
                offline=True,
                gemini_api_key="",
            )
        finally:
            if old_ollama is None:
                os.environ.pop("OLLAMA_URL", None)
            else:
                os.environ["OLLAMA_URL"] = old_ollama
            srv.shutdown()
            srv.server_close()

        self.assertEqual(res["provider"], "ollama")
        self.assertEqual(ollama_state["paths"], ["/api/generate"])
        self.assertEqual(len(ollama_state["requests"]), 1)
        self.assertEqual(res["cited_files"], ["app.py"])

    def test_no_changes_returns_none_provider(self) -> None:
        res = summarize_changes(
            {"has_changes": False, "changed_files": []},
            {"ast": {}, "secrets": {}, "tests": {}},
        )
        self.assertEqual(res["provider"], "none")
        self.assertEqual(res["commit_msg"], "")

    def test_summarize_achievements_fallback_and_citation_filter(self) -> None:
        empty = summarize_achievements(
            {"commits": [], "daily_log_entries": [], "github_prs": []},
            offline=True,
        )
        self.assertEqual(empty["provider"], "none")

        achievements = {
            "branch": "main",
            "date": "2026-12-25",
            "since": "24 hours ago",
            "commits": [
                {"sha": "a1b2c3d", "subject": "feat: add digest collector", "files": ["git_ops.py"]},
            ],
            "daily_log_entries": [
                {"heading": "2026-12-25 — main", "summary": "Wired achievement summary."}
            ],
            "github_prs": [],
            "touched_files": ["git_ops.py"],
            "has_activity": True,
        }

        ollama_state = {
            "requests": [],
            "response": {
                "response": json.dumps(
                    {
                        "daily_summary": "Shipped achievement collector and summary pipeline.",
                        "highlights": ["Added daily digest support"],
                        "linkedin_post": "Built daily engineering digest support today.",
                        "x_post": "Word " * 70,
                        "standup_note": "Done: daily digest.",
                        "cited_commits": ["a1b2c3d", "deadbeef"],
                    }
                )
            },
        }
        srv, ollama_url = _start_local_ollama(ollama_state)
        try:
            res_ollama = summarize_achievements(
                achievements,
                offline=True,
                gemini_api_key="",
                ollama_url=ollama_url,
            )
        finally:
            srv.shutdown()
            srv.server_close()

        self.assertEqual(res_ollama["provider"], "ollama")
        self.assertEqual(res_ollama["cited_commits"], ["a1b2c3d"])
        self.assertEqual(res_ollama["filtered_commits"], ["deadbeef"])
        self.assertLessEqual(len(res_ollama["x_post"]), 280)

        dead_url = f"http://127.0.0.1:{srv.server_address[1]}/api/generate"
        res_det = summarize_achievements(
            achievements, offline=True, gemini_api_key="", ollama_url=dead_url
        )
        self.assertEqual(res_det["provider"], "deterministic")
        self.assertLessEqual(len(res_det["x_post"]), 280)
        self.assertIn("a1b2c3d", res_det["cited_commits"])
        self.assertIn("Engineering progress update", res_det["linkedin_post"])


if __name__ == "__main__":
    unittest.main()
