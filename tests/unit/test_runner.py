"""Unit tests for automated CI runner, PR comment upsert, and git hooks."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from gitpulse.automation.runner import (  # noqa: E402
    install_pre_commit_hook,
    run_ci_analysis,
    run_daily_digest,
)
from gitpulse.cli import main as cli_main  # noqa: E402
from gitpulse.core.git_ops import get_repo_snapshot  # noqa: E402


def _git(repo: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=check,
        env=env,
    )


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", str(repo)], capture_output=True, check=True)
    _git(repo, "config", "user.name", "GitPulse Tester")
    _git(repo, "config", "user.email", "tester@gitpulse.local")
    (repo / "app.py").write_text("def base_fn(x):\n    return x + 1\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text(
        "import unittest\nfrom app import base_fn\n\n"
        "class T(unittest.TestCase):\n"
        "    def test_base(self):\n"
        "        self.assertEqual(base_fn(1), 2)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "Base commit")


class TestCIAutomation(unittest.TestCase):
    _GH_ENV_KEYS = (
        "GITHUB_EVENT_PATH",
        "GITHUB_BASE_REF",
        "GITHUB_REPOSITORY",
        "GITHUB_TOKEN",
        "GITHUB_API_URL",
        "GITHUB_STEP_SUMMARY",
    )

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self._saved_gh_env = {k: os.environ.pop(k, None) for k in self._GH_ENV_KEYS}

    def tearDown(self) -> None:
        for k, v in self._saved_gh_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_base_ref_snapshot_and_pr_comment_upsert(self) -> None:
        repo = self.tmp_dir / "pr_repo"
        repo.mkdir()
        _init_repo(repo)
        _git(repo, "checkout", "-b", "feat/add-helper")
        (repo / "app.py").write_text(
            "def base_fn(x):\n    return x + 1\n\n"
            "def new_helper(items):\n"
            "    total = 0\n"
            "    for a in items:\n"
            "        for b in items:\n"
            "            total += a + b\n"
            "    return total\n",
            encoding="utf-8",
        )
        _git(repo, "add", "app.py")
        _git(repo, "commit", "-m", "Add new_helper")

        snap = get_repo_snapshot(repo, base_ref="main")
        self.assertEqual(snap["base_ref"], "main")
        self.assertEqual(snap["changed_files"], ["app.py"])

        comments: list[dict] = []
        calls: list[tuple[str, str]] = []

        class _MockGH(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                calls.append(("GET", self.path))
                body = json.dumps(comments).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                calls.append(("POST", self.path))
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                created = {"id": 101, "body": data["body"]}
                comments.append(created)
                body = json.dumps(created).encode("utf-8")
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_PATCH(self) -> None:  # noqa: N802
                calls.append(("PATCH", self.path))
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                comments[0]["body"] = data["body"]
                body = json.dumps(comments[0]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockGH)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        event_file = self.tmp_dir / "event.json"
        event_file.write_text(
            json.dumps({"pull_request": {"number": 7, "base": {"ref": "main"}}}),
            encoding="utf-8",
        )
        summary_file = self.tmp_dir / "step_summary.md"
        report_file = self.tmp_dir / "report.json"

        os.environ["GITHUB_EVENT_PATH"] = str(event_file)
        os.environ["GITHUB_BASE_REF"] = "main"
        os.environ["GITHUB_REPOSITORY"] = "ArnavPundir22/demo"
        os.environ["GITHUB_TOKEN"] = "ghs_test_ci_token"
        os.environ["GITHUB_API_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"
        os.environ["GITHUB_STEP_SUMMARY"] = str(summary_file)
        try:
            code1, res1, md1 = run_ci_analysis(repo, offline=True, post_pr=True, report_out=report_file)
            self.assertEqual(code1, 0)
            self.assertEqual(res1["pr_comment"]["action"], "created")
            self.assertIn("new_helper", md1)
            self.assertTrue(summary_file.is_file())
            self.assertTrue(report_file.is_file())

            code2, res2, _ = run_ci_analysis(repo, offline=True, post_pr=True)
            self.assertEqual(code2, 0)
            self.assertEqual(res2["pr_comment"]["action"], "updated")
            self.assertEqual(len(comments), 1)
            self.assertIn(("PATCH", "/repos/ArnavPundir22/demo/issues/comments/101"), calls)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_ci_blocks_secret_in_pr_and_masks_report(self) -> None:
        repo = self.tmp_dir / "secret_pr"
        repo.mkdir()
        _init_repo(repo)
        _git(repo, "checkout", "-b", "feat/leak")
        fake_sk = "sk-live-" + "SecretLeakInPR9876543210xy"
        (repo / "cfg.py").write_text(f'KEY = "{fake_sk}"\n', encoding="utf-8")
        _git(repo, "add", "cfg.py")
        _git(repo, "commit", "-m", "Add config")

        report_file = self.tmp_dir / "sec_report.json"
        code, res, md = run_ci_analysis(repo, base_ref="main", offline=True, report_out=report_file)
        self.assertEqual(code, 1)
        self.assertTrue(res["checks"]["blocked"])
        self.assertIn("BLOCKED", md)
        self.assertNotIn(fake_sk, md)
        self.assertNotIn(fake_sk, report_file.read_text(encoding="utf-8"))

    def test_install_hook_and_automatic_pre_commit_enforcement(self) -> None:
        repo = self.tmp_dir / "hook_repo"
        repo.mkdir()
        _init_repo(repo)
        hook_path = install_pre_commit_hook(repo)
        self.assertTrue(hook_path.is_file())

        fake_gh = "ghp_" + "BlockedByAutoPreCommitHook123456"
        (repo / "leak.py").write_text(f'TOKEN = "{fake_gh}"\n', encoding="utf-8")
        _git(repo, "add", "leak.py")
        blocked_commit = _git(repo, "commit", "-m", "Blocked commit", check=False)
        self.assertNotEqual(blocked_commit.returncode, 0)
        self.assertIn("BLOCKED", blocked_commit.stderr)

        (repo / "leak.py").unlink()
        (repo / "app.py").write_text(
            "def base_fn(x):\n    return x + 1\n\ndef extra(y):\n    return y * 2\n",
            encoding="utf-8",
        )
        _git(repo, "add", "-A")
        ok_commit = _git(repo, "commit", "-m", "Clean automated commit", check=False)
        self.assertEqual(ok_commit.returncode, 0, msg=ok_commit.stderr)
        self.assertEqual(cli_main(["pre-commit", "--repo", str(repo)]), 0)

    def test_daily_digest_runner_and_github_issue_upsert(self) -> None:
        repo = self.tmp_dir / "digest_ci"
        repo.mkdir()
        _init_repo(repo)
        (repo / "DAILY_LOG.md").write_text(
            "# Daily Engineering Log\n\n## 2026-12-25 — `main` (`abc1234`)\n\n"
            "Implemented PR gate.\n\n**Cited Files:** `app.py`\n\n---\n",
            encoding="utf-8",
        )

        # Include a PR item in /issues response to ensure pull_request items are skipped.
        issues: list[dict] = [
            {
                "number": 99,
                "body": "<!-- gitpulse-digest: -->",
                "pull_request": {"url": "https://api.github.com/repos/x/y/pulls/99"},
            }
        ]
        calls: list[tuple[str, str]] = []

        class _MockDigestGH(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                calls.append(("GET", self.path))
                body = json.dumps(issues).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                calls.append(("POST", self.path))
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                created = {
                    "number": 12,
                    "title": data["title"],
                    "body": data["body"],
                    "html_url": "https://github.com/ArnavPundir22/demo/issues/12",
                }
                issues.append(created)
                body = json.dumps(created).encode("utf-8")
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_PATCH(self) -> None:  # noqa: N802
                calls.append(("PATCH", self.path))
                length = int(self.headers.get("Content-Length", "0"))
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                issues[1]["title"] = data["title"]
                issues[1]["body"] = data["body"]
                body = json.dumps(issues[1]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockDigestGH)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        out_md = self.tmp_dir / "ACHIEVEMENTS.md"
        step_summary = self.tmp_dir / "digest_summary.md"
        os.environ["GITHUB_REPOSITORY"] = "ArnavPundir22/demo"
        os.environ["GITHUB_TOKEN"] = "ghs_test_digest_token"
        os.environ["GITHUB_API_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"
        os.environ["GITHUB_STEP_SUMMARY"] = str(step_summary)
        try:
            code1, res1, md1 = run_daily_digest(
                repo, since="all", offline=True, post_issue=True, write_md=out_md
            )
            self.assertEqual(code1, 0)
            self.assertEqual(res1["digest_issue"]["action"], "created")
            self.assertEqual(res1["digest_issue"]["issue_number"], 12)
            self.assertTrue(out_md.is_file())
            self.assertIn("LinkedIn Draft", md1)
            self.assertTrue(step_summary.is_file())

            code2, res2, _ = run_daily_digest(repo, since="all", offline=True, post_issue=True)
            self.assertEqual(code2, 0)
            self.assertEqual(res2["digest_issue"]["action"], "updated")
            self.assertIn(("PATCH", "/repos/ArnavPundir22/demo/issues/12"), calls)
            with patch("sys.stdout", io.StringIO()):
                self.assertEqual(
                    cli_main(["digest", "--repo", str(repo), "--since", "all", "--offline"]), 0
                )
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
