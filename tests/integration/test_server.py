"""Live ThreadingHTTPServer integration tests for gitpulse.web.server."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from gitpulse.automation.sandbox import reset_sandbox_repo  # noqa: E402
from gitpulse.web.server import create_server  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return res.stdout.strip()


class TestServer(unittest.TestCase):
    def setUp(self) -> None:
        self._old_quiet = os.environ.get("GITPULSE_QUIET")
        os.environ["GITPULSE_QUIET"] = "1"
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.sandbox_dir = self.tmp_dir / "sandbox_repo"
        reset_sandbox_repo("clean", target_dir=self.sandbox_dir)

        self.server = create_server(host="127.0.0.1", port=0, default_repo=self.sandbox_dir)
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()
        if self._old_quiet is None:
            os.environ.pop("GITPULSE_QUIET", None)
        else:
            os.environ["GITPULSE_QUIET"] = self._old_quiet

    def _get(self, path: str) -> tuple[int, str]:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8")

    def _post_json(self, path: str, payload: dict) -> tuple[int, str, dict]:
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, raw, json.loads(raw)
        except urllib.error.HTTPError as err:
            try:
                raw = err.read().decode("utf-8")
                return err.code, raw, json.loads(raw)
            finally:
                err.close()

    def test_get_index_and_health(self) -> None:
        status_ui, html = self._get("/")
        self.assertEqual(status_ui, 200)
        self.assertIn("GitPulse", html)
        self.assertIn("Offline Mode", html)
        self.assertIn("/api/scan", html)
        self.assertIn("/api/approve", html)

        status_h, raw_h = self._get("/api/health")
        self.assertEqual(status_h, 200)
        health = json.loads(raw_h)
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["service"], "gitpulse")
        self.assertEqual(Path(health["default_repo"]), self.sandbox_dir.resolve())

    def test_scan_invalid_repo_and_secret_redaction(self) -> None:
        bad_dir = self.tmp_dir / "not_a_repo"
        bad_dir.mkdir()
        status_bad, _, body_bad = self._post_json(
            "/api/scan", {"repo_path": str(bad_dir), "offline": True}
        )
        self.assertEqual(status_bad, 400)
        self.assertEqual(body_bad["error"], "not_a_git_repo")

        reset_sandbox_repo("secret", target_dir=self.sandbox_dir)
        status_sec, raw_sec, body_sec = self._post_json("/api/scan", {"offline": True})
        self.assertEqual(status_sec, 200)
        self.assertTrue(body_sec["checks"]["blocked"])
        self.assertFalse(body_sec["checks"]["secrets"]["passed"])
        self.assertIn("[REDACTED_SECRET]", body_sec["checks"]["masked_diff"])
        self.assertIn("[REDACTED_SECRET]", body_sec["snapshot"]["raw_diff"])
        fixture_secret = "sk-live-" + "example_fixture_9876543210"
        self.assertNotIn(fixture_secret, raw_sec)

    def test_approve_defense_in_depth_blocks_all_gates(self) -> None:
        for scenario in ("secret", "syntax", "failing_test"):
            with self.subTest(scenario=scenario):
                reset_sandbox_repo(scenario, target_dir=self.sandbox_dir)
                before_count = int(_git(self.sandbox_dir, "rev-list", "--count", "HEAD"))

                for action in ("commit", "commit_push"):
                    status_app, _, body_app = self._post_json(
                        "/api/approve",
                        {
                            "action": action,
                            "commit_msg": "Bypass attempt",
                            "daily_update": "Attempted bypass",
                        },
                    )
                    self.assertEqual(status_app, 409)
                    self.assertEqual(body_app["error"], "checks_blocked")

                after_count = int(_git(self.sandbox_dir, "rev-list", "--count", "HEAD"))
                self.assertEqual(before_count, after_count)

    def test_approve_reject_log_only_commit_and_commit_push(self) -> None:
        before_count = int(_git(self.sandbox_dir, "rev-list", "--count", "HEAD"))
        s_rej, _, b_rej = self._post_json("/api/approve", {"action": "reject"})
        self.assertEqual(s_rej, 200)
        self.assertEqual(b_rej["status"], "rejected")
        self.assertFalse(b_rej["committed"])
        self.assertFalse(b_rej["log_written"])
        self.assertFalse((self.sandbox_dir / "DAILY_LOG.md").exists())
        self.assertEqual(int(_git(self.sandbox_dir, "rev-list", "--count", "HEAD")), before_count)

        s_log, _, b_log = self._post_json(
            "/api/approve",
            {
                "action": "log_only",
                "daily_update": "Documented WIP completion rate.",
                "cited_files": ["app.py"],
            },
        )
        self.assertEqual(s_log, 200)
        self.assertEqual(b_log["status"], "logged")
        self.assertFalse(b_log["committed"])
        self.assertTrue(b_log["log_written"])
        self.assertTrue((self.sandbox_dir / "DAILY_LOG.md").is_file())
        self.assertEqual(int(_git(self.sandbox_dir, "rev-list", "--count", "HEAD")), before_count)

        s_com, _, b_com = self._post_json(
            "/api/approve",
            {
                "action": "commit",
                "commit_msg": "feat: add completion rate metric",
                "daily_update": "Added calculate_completion_rate with unit tests.",
                "cited_files": ["app.py", "tests/test_app.py"],
            },
        )
        self.assertEqual(s_com, 200)
        self.assertTrue(b_com["committed"])
        self.assertFalse(b_com["pushed"])
        self.assertEqual(b_com["push_status"], "skipped")
        self.assertEqual(
            int(_git(self.sandbox_dir, "rev-list", "--count", "HEAD")), before_count + 1
        )
        self.assertEqual(
            _git(self.sandbox_dir, "log", "-1", "--pretty=%s"),
            "feat: add completion rate metric",
        )

        reset_sandbox_repo("clean", target_dir=self.sandbox_dir)
        s_cp, _, b_cp = self._post_json(
            "/api/approve",
            {
                "action": "commit_push",
                "commit_msg": "feat: add completion rate dry-run push",
            },
        )
        self.assertEqual(s_cp, 200)
        self.assertTrue(b_cp["committed"])
        self.assertFalse(b_cp["pushed"])
        self.assertEqual(b_cp["push_status"], "dry_run")

    def test_sandbox_scenarios_scan_correctly(self) -> None:
        expected = {
            "clean": (False, True, True, "PASS"),
            "secret": (True, True, False, "PASS"),
            "syntax": (True, False, True, "FAIL"),
            "failing_test": (True, True, True, "FAIL"),
        }
        for scenario, (exp_blocked, exp_ast, exp_sec, exp_test) in expected.items():
            with self.subTest(scenario=scenario):
                reset_sandbox_repo(scenario, target_dir=self.sandbox_dir)
                s_scan, _, b_scan = self._post_json("/api/scan", {"offline": True})
                self.assertEqual(s_scan, 200)
                self.assertEqual(b_scan["checks"]["blocked"], exp_blocked)
                self.assertEqual(b_scan["checks"]["ast"]["passed"], exp_ast)
                self.assertEqual(b_scan["checks"]["secrets"]["passed"], exp_sec)
                self.assertEqual(b_scan["checks"]["tests"]["status"], exp_test)

    def test_digest_api_and_human_approval(self) -> None:
        _, html = self._get("/")
        self.assertIn("/api/digest", html)
        self.assertIn("/api/digest/approve", html)

        s_dig, _, b_dig = self._post_json(
            "/api/digest", {"since": "all", "offline": True}
        )
        self.assertEqual(s_dig, 200)
        self.assertTrue(b_dig["achievements"]["has_activity"])
        self.assertIn("daily_summary", b_dig["digest"])
        self.assertIn("linkedin_post", b_dig["digest"])
        self.assertLessEqual(len(b_dig["digest"]["x_post"]), 280)

        s_rej, _, b_rej = self._post_json(
            "/api/digest/approve", {"action": "reject"}
        )
        self.assertEqual(s_rej, 200)
        self.assertFalse(b_rej["saved"])
        self.assertFalse((self.sandbox_dir / "ACHIEVEMENTS.md").exists())

        s_save, _, b_save = self._post_json(
            "/api/digest/approve",
            {
                "action": "save",
                "date": "2026-12-25",
                "daily_summary": "Completed end-to-end daily achievement workflow.",
                "linkedin_post": "Shipped GitPulse daily digest + approval flow.",
                "x_post": "Shipped GitPulse daily digest.",
                "standup_note": "Done: daily digest endpoint.",
                "highlights": ["Added /api/digest and /api/digest/approve"],
            },
        )
        self.assertEqual(s_save, 200)
        self.assertTrue(b_save["saved"])
        ach_file = self.sandbox_dir / "ACHIEVEMENTS.md"
        self.assertTrue(ach_file.is_file())
        content = ach_file.read_text(encoding="utf-8")
        self.assertIn("Shipped GitPulse daily digest + approval flow.", content)


if __name__ == "__main__":
    unittest.main()
