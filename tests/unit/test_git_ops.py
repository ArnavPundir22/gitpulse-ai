"""Unit tests for gitpulse.core.git_ops."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from gitpulse.core.git_ops import (  # noqa: E402
    GitOpsError,
    _validate_rel_path,
    append_daily_log,
    collect_daily_achievements,
    commit_and_push,
    get_repo_snapshot,
    validate_repo,
    write_achievements_file,
)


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


def _init_repo(repo: Path, initial_commit: bool = True) -> None:
    subprocess.run(["git", "init", "-b", "main", str(repo)], capture_output=True, check=True)
    _git(repo, "config", "user.name", "GitPulse Tester")
    _git(repo, "config", "user.email", "tester@gitpulse.local")
    if initial_commit:
        (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-m", "Initial commit")


class TestGitOps(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_clean_repo_and_rejected_commit(self) -> None:
        repo = self.tmp_dir / "clean_repo"
        repo.mkdir()
        _init_repo(repo, initial_commit=True)

        snap = get_repo_snapshot(repo)
        self.assertFalse(snap["has_changes"])
        self.assertFalse(snap["unborn_head"])
        self.assertFalse(snap["detached_head"])
        self.assertEqual(snap["branch"], "main")
        self.assertEqual(snap["changed_files"], [])
        self.assertEqual(snap["raw_diff"], "")

        with self.assertRaises(GitOpsError) as ctx:
            commit_and_push(repo, "Should fail on clean tree")
        self.assertEqual(ctx.exception.code, "clean_working_tree")

    def test_invalid_nonexistent_and_non_git_dir(self) -> None:
        missing = self.tmp_dir / "does_not_exist"
        with self.assertRaises(GitOpsError) as ctx_missing:
            validate_repo(missing)
        self.assertEqual(ctx_missing.exception.code, "invalid_repo")

        non_git = self.tmp_dir / "plain_dir"
        non_git.mkdir()
        with self.assertRaises(GitOpsError) as ctx_nongit:
            validate_repo(non_git)
        self.assertEqual(ctx_nongit.exception.code, "not_a_git_repo")

        with self.assertRaises(GitOpsError) as ctx_none:
            validate_repo(None)  # type: ignore[arg-type]
        self.assertEqual(ctx_none.exception.code, "invalid_repo")

    def test_path_traversal_and_null_byte_validation(self) -> None:
        for bad in ("", "../secret.txt", "sub/../../etc/passwd", "/etc/passwd", "a\x00b"):
            with self.subTest(bad=bad):
                with self.assertRaises(GitOpsError) as ctx:
                    _validate_rel_path(bad)
                self.assertEqual(ctx.exception.code, "invalid_path")

        with self.assertRaises(GitOpsError) as ctx_repo:
            validate_repo(str(self.tmp_dir) + "\x00bad")
        self.assertEqual(ctx_repo.exception.code, "invalid_repo")

        self.assertEqual(_validate_rel_path("src\\mod\\app.py"), "src/mod/app.py")

        # Symlink escaping the repository must be rejected during untracked preview.
        repo = self.tmp_dir / "symlink_repo"
        repo.mkdir()
        _init_repo(repo, initial_commit=True)
        outside = self.tmp_dir / "outside.txt"
        outside.write_text("secret outside\n", encoding="utf-8")
        (repo / "escape_link.txt").symlink_to(outside)

        with self.assertRaises(GitOpsError) as ctx_link:
            get_repo_snapshot(repo)
        self.assertEqual(ctx_link.exception.code, "invalid_path")

    def test_unborn_head_staged_and_untracked(self) -> None:
        repo = self.tmp_dir / "unborn"
        repo.mkdir()
        _init_repo(repo, initial_commit=False)

        (repo / "staged.py").write_text("def alpha():\n    return 1\n", encoding="utf-8")
        _git(repo, "add", "staged.py")
        (repo / "untracked.py").write_text("def beta():\n    return 2\n", encoding="utf-8")

        snap = get_repo_snapshot(repo)
        self.assertTrue(snap["unborn_head"])
        self.assertFalse(snap["detached_head"])
        self.assertEqual(snap["branch"], "UNBORN (main)")
        self.assertTrue(snap["has_changes"])
        self.assertIn("staged.py", snap["changed_files"])
        self.assertIn("untracked.py", snap["changed_files"])
        self.assertEqual(snap["untracked_files"], ["untracked.py"])
        self.assertEqual(snap["added_lines_by_file"]["staged.py"], [1, 2])
        self.assertEqual(snap["added_lines_by_file"]["untracked.py"], [1, 2])
        self.assertIn("def alpha():", snap["raw_diff"])
        self.assertIn("def beta():", snap["raw_diff"])

    def test_detached_head_allows_commit_skips_push_as_dry_run(self) -> None:
        repo = self.tmp_dir / "detached"
        repo.mkdir()
        _init_repo(repo, initial_commit=True)
        (repo / "file.py").write_text("x = 1\n", encoding="utf-8")
        _git(repo, "add", "file.py")
        _git(repo, "commit", "-m", "Add file")
        _git(repo, "checkout", "--detach", "HEAD")

        (repo / "file.py").write_text("x = 2\n", encoding="utf-8")
        snap = get_repo_snapshot(repo)
        self.assertTrue(snap["detached_head"])
        self.assertFalse(snap["unborn_head"])
        self.assertTrue(snap["branch"].startswith("HEAD ("))
        self.assertTrue(snap["has_changes"])

        res = commit_and_push(repo, "Detached commit", push=True)
        self.assertTrue(res["committed"])
        self.assertFalse(res["pushed"])
        self.assertEqual(res["push_status"], "dry_run")
        self.assertEqual(_git(repo, "log", "-1", "--pretty=%s"), "Detached commit")

    def test_binary_files_tracked_and_untracked_skipped_by_text_diff(self) -> None:
        repo = self.tmp_dir / "binary_repo"
        repo.mkdir()
        _init_repo(repo, initial_commit=True)
        (repo / "tracked.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x01\x02\x03")
        _git(repo, "add", "tracked.bin")
        _git(repo, "commit", "-m", "Add binary")

        (repo / "tracked.bin").write_bytes(b"\x89PNG\r\n\x1a\n\x00\xff\xfe\xfd")
        (repo / "untracked.bin").write_bytes(b"BIN\x00DATA\x00PAYLOAD")
        (repo / "notes.txt").write_text("hello\n", encoding="utf-8")

        snap = get_repo_snapshot(repo)
        self.assertIn("tracked.bin", snap["binary_files"])
        self.assertIn("untracked.bin", snap["binary_files"])
        self.assertIn("[binary file omitted: tracked.bin]", snap["raw_diff"])
        self.assertIn("[binary untracked file omitted: untracked.bin]", snap["raw_diff"])
        self.assertIn("+hello", snap["raw_diff"])

    def test_large_diff_truncation_preserves_stats(self) -> None:
        repo = self.tmp_dir / "large_diff"
        repo.mkdir()
        _init_repo(repo, initial_commit=True)

        big_lines = [f"line_{i} = '{'a' * 80}'" for i in range(120)]
        (repo / "big.py").write_text("\n".join(big_lines) + "\n", encoding="utf-8")

        snap = get_repo_snapshot(repo, max_diff_bytes=500)
        self.assertTrue(snap["diff_truncated"])
        self.assertLessEqual(len(snap["raw_diff"].encode("utf-8")), 500)
        self.assertIn("DIFF TRUNCATED", snap["raw_diff"])
        self.assertEqual(snap["changed_files"], ["big.py"])
        self.assertIn("big.py", snap["diff_stat"])
        self.assertEqual(len(snap["added_lines_by_file"]["big.py"]), 120)

    def test_commit_dry_run_push_real_push_and_daily_log(self) -> None:
        repo = self.tmp_dir / "work"
        repo.mkdir()
        _init_repo(repo, initial_commit=True)

        (repo / "feature.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")

        with self.assertRaises(GitOpsError) as ctx_empty:
            commit_and_push(repo, "   ")
        self.assertEqual(ctx_empty.exception.code, "empty_commit_message")

        res_dry = commit_and_push(repo, "feat: add greet", push=True)
        self.assertTrue(res_dry["committed"])
        self.assertFalse(res_dry["pushed"])
        self.assertEqual(res_dry["push_status"], "dry_run")
        self.assertEqual(_git(repo, "log", "-1", "--pretty=%s"), "feat: add greet")

        # Configure a local bare remote and verify real push succeeds.
        bare = self.tmp_dir / "origin.git"
        subprocess.run(["git", "init", "--bare", str(bare)], capture_output=True, check=True)
        _git(repo, "remote", "add", "origin", str(bare))
        (repo / "feature.py").write_text("def greet():\n    return 'hello'\n", encoding="utf-8")

        res_push = commit_and_push(repo, "feat: update greet", push=True)
        self.assertTrue(res_push["committed"])
        self.assertTrue(res_push["pushed"])
        self.assertEqual(res_push["push_status"], "pushed")

        log_path_1 = append_daily_log(
            repo,
            {
                "branch": res_push["branch"],
                "commit_sha": res_push["commit_sha"],
                "daily_update": "Updated greeting output.",
                "cited_files": ["feature.py"],
                "risk_notes": ["Verify downstream callers."],
            },
        )
        log_path_2 = append_daily_log(
            repo,
            {
                "branch": res_push["branch"],
                "commit_sha": "working-tree",
                "daily_update": "Second log entry.",
                "cited_files": [],
                "risk_notes": [],
            },
        )
        self.assertEqual(log_path_1, log_path_2)
        content = Path(log_path_1).read_text(encoding="utf-8")
        self.assertIn("# Daily Engineering Log", content)
        self.assertIn("Updated greeting output.", content)
        self.assertIn("Second log entry.", content)
        self.assertIn("`feature.py`", content)
        self.assertIn("Verify downstream callers.", content)

    def test_collect_daily_achievements_and_write_achievements_file(self) -> None:
        repo = self.tmp_dir / "digest_repo"
        repo.mkdir()
        _init_repo(repo, initial_commit=True)

        (repo / "utils.py").write_text("def double(x):\n    return x * 2\n", encoding="utf-8")
        c1 = commit_and_push(repo, "feat: add double helper", push=False)
        append_daily_log(
            repo,
            {
                "branch": c1["branch"],
                "commit_sha": c1["commit_sha"],
                "daily_update": "Added double helper.",
                "cited_files": ["utils.py"],
                "risk_notes": [],
            },
        )

        ach = collect_daily_achievements(repo, since="24 hours ago", limit=10)
        self.assertTrue(ach["has_activity"])
        self.assertGreaterEqual(len(ach["commits"]), 2)
        self.assertEqual(ach["commits"][0]["subject"], "feat: add double helper")
        self.assertIn("utils.py", ach["touched_files"])
        self.assertEqual(len(ach["daily_log_entries"]), 1)
        self.assertIn("Added double helper.", ach["daily_log_entries"][0]["summary"])

        # Idempotent same-day update preserves earlier days cleanly.
        write_achievements_file(repo, "## 2026-12-25\nFirst draft", date_label="2026-12-25")
        write_achievements_file(repo, "## 2026-12-25\nRevised draft", date_label="2026-12-25")
        out_path = write_achievements_file(repo, "## 2026-12-26\nNext day", date_label="2026-12-26")

        text = Path(out_path).read_text(encoding="utf-8")
        self.assertNotIn("First draft", text)
        self.assertIn("Revised draft", text)
        self.assertIn("Next day", text)


if __name__ == "__main__":
    unittest.main()
