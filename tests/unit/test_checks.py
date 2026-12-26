"""Unit tests for gitpulse.core.checks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from gitpulse.core.checks import (  # noqa: E402
    SECRET_ENTROPY_THRESHOLD,
    run_all_checks,
    run_ast_checks,
    run_test_gate,
    scan_secrets_and_mask,
    shannon_entropy,
)
from gitpulse.core.git_ops import get_repo_snapshot  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main", str(repo)], capture_output=True, check=True)
    _git(repo, "config", "user.name", "GitPulse Tester")
    _git(repo, "config", "user.email", "tester@gitpulse.local")
    (repo / "README.md").write_text("# Checks Repo\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "Initial commit")


class TestChecks(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_syntax_error_exact_lineno_blocks_commit(self) -> None:
        repo = self.tmp_dir / "syntax_repo"
        repo.mkdir()
        _init_repo(repo)
        (repo / "broken.py").write_text(
            "def good():\n    return 1\n\ndef bad(x)\n    return x\n",
            encoding="utf-8",
        )

        snap = get_repo_snapshot(repo)
        res = run_all_checks(repo, snapshot=snap)
        self.assertFalse(res["ast"]["passed"])
        self.assertEqual(len(res["ast"]["syntax_errors"]), 1)
        err = res["ast"]["syntax_errors"][0]
        self.assertEqual(err["file"], "broken.py")
        self.assertEqual(err["lineno"], 4)
        self.assertTrue(res["blocked"])
        self.assertTrue(any("syntax error" in r.lower() for r in res["block_reasons"]))

    def test_changed_function_symbols_and_async_def(self) -> None:
        repo = self.tmp_dir / "funcs_repo"
        repo.mkdir()
        _init_repo(repo)
        (repo / "service.py").write_text(
            "def untouched():\n"
            "    return 10\n\n"
            "def compute(x):\n"
            "    return x + 1\n\n"
            "async def fetch(url):\n"
            "    return url\n",
            encoding="utf-8",
        )
        _git(repo, "add", "service.py")
        _git(repo, "commit", "-m", "Add service")

        # Edit only compute and async fetch; leave untouched alone.
        (repo / "service.py").write_text(
            "def untouched():\n"
            "    return 10\n\n"
            "def compute(x):\n"
            "    return x + 2\n\n"
            "async def fetch(url):\n"
            "    return url.strip()\n",
            encoding="utf-8",
        )

        snap = get_repo_snapshot(repo)
        ast_res = run_ast_checks(
            repo,
            snap["changed_files"],
            snap["deleted_files"],
            snap["binary_files"],
            snap["added_lines_by_file"],
        )
        self.assertTrue(ast_res["passed"])
        self.assertIn("service.py:compute", ast_res["changed_functions"])
        self.assertIn("service.py:fetch", ast_res["changed_functions"])
        self.assertNotIn("service.py:untouched", ast_res["changed_functions"])

    def test_nested_loop_warning_non_blocking(self) -> None:
        repo = self.tmp_dir / "loops_repo"
        repo.mkdir()
        _init_repo(repo)
        (repo / "matrix.py").write_text(
            "def pair_sum(items):\n"
            "    total = 0\n"
            "    for a in items:\n"
            "        for b in items:\n"
            "            total += a + b\n"
            "    return total\n",
            encoding="utf-8",
        )

        snap = get_repo_snapshot(repo)
        res = run_all_checks(repo, snapshot=snap)
        self.assertTrue(res["ast"]["passed"])
        self.assertFalse(res["blocked"])
        self.assertEqual(len(res["ast"]["warnings"]), 1)
        warn = res["ast"]["warnings"][0]
        self.assertEqual(warn["depth"], 2)
        self.assertEqual(warn["function"], "pair_sum")
        self.assertEqual(warn["line"], 4)
        self.assertIn("O(n^2)", warn["message"])

    def test_non_python_and_deleted_py_safely_skipped(self) -> None:
        repo = self.tmp_dir / "skip_repo"
        repo.mkdir()
        _init_repo(repo)
        (repo / "legacy.py").write_text("x = 1\n", encoding="utf-8")
        _git(repo, "add", "legacy.py")
        _git(repo, "commit", "-m", "Add legacy.py")

        (repo / "legacy.py").unlink()
        (repo / "notes.md").write_text("updated notes\n", encoding="utf-8")
        (repo / "blob.bin").write_bytes(b"\x00\x01\x02\x03")

        snap = get_repo_snapshot(repo)
        ast_res = run_ast_checks(
            repo,
            snap["changed_files"],
            snap["deleted_files"],
            snap["binary_files"],
            snap["added_lines_by_file"],
        )
        self.assertTrue(ast_res["passed"])
        self.assertEqual(ast_res["checked_files"], [])
        for rel in ("legacy.py", "notes.md", "blob.bin"):
            self.assertIn(rel, ast_res["skipped_files"])

    def test_secret_patterns_and_entropy_redaction(self) -> None:
        # Build synthetic test tokens dynamically so static scanners don't flag test source.
        google_key = "AIza" + "SyDummyTestKey1234567890abcd"
        aws_key = "AKIA" + "IOSFODNN7EXAMPLE1"
        gh_token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
        sk_key = "sk-live-" + "SyntheticToken9876543210xy"
        assigned_secret = "SuperSecretAssign_42!"
        high_ent_val = "k9X!mQ7#pL2$vR8@zW4&nJ6^tB"
        self.assertGreaterEqual(shannon_entropy(high_ent_val), SECRET_ENTROPY_THRESHOLD)
        self.assertEqual(shannon_entropy("aaaa"), 0.0)
        self.assertAlmostEqual(shannon_entropy("ab"), 1.0)

        pem_header = "-----BEGIN RSA " + "PRIVATE KEY-----"
        pem_body = "MIIEowIBAAKCAQEAtEstBodyLineNotARealKey12345"
        pem_footer = "-----END RSA " + "PRIVATE KEY-----"

        diff_text = "\n".join(
            [
                "diff --git a/secrets.py b/secrets.py",
                "new file mode 100644",
                "--- /dev/null",
                "+++ b/secrets.py",
                "@@ -0,0 +1,9 @@",
                f'+G_KEY = "{google_key}"',
                f'+AWS = "{aws_key}"',
                f'+GH = "{gh_token}"',
                f'+SK = "{sk_key}"',
                f'+password = "{assigned_secret}"',
                f'+ENTROPY_BLOB = "{high_ent_val}"',
                f'+PEM = """{pem_header}',
                f"+{pem_body}",
                f'+{pem_footer}"""',
            ]
        )

        res = scan_secrets_and_mask(diff_text)
        self.assertFalse(res["passed"])
        rules = {f["rule"] for f in res["findings"]}
        self.assertIn("google_api_key", rules)
        self.assertIn("aws_access_key", rules)
        self.assertIn("github_token", rules)
        self.assertIn("sk_api_key", rules)
        self.assertIn("secret_assignment", rules)
        self.assertIn("high_entropy_string", rules)
        self.assertIn("private_key_block", rules)

        findings_json = json.dumps(res["findings"])
        masked = res["masked_diff"]
        self.assertIn("[REDACTED_SECRET]", masked)
        for raw in (
            google_key,
            aws_key,
            gh_token,
            sk_key,
            assigned_secret,
            high_ent_val,
            pem_header,
            pem_body,
            pem_footer,
        ):
            self.assertNotIn(raw, masked)
            self.assertNotIn(raw, findings_json)

    def test_non_secret_git_hash_and_paths_no_false_positive(self) -> None:
        diff_text = "\n".join(
            [
                "diff --git a/meta.py b/meta.py",
                "new file mode 100644",
                "--- /dev/null",
                "+++ b/meta.py",
                "@@ -0,0 +1,5 @@",
                '+EMPTY_TREE_SHA = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"',
                '+LOG_FILE_PATH = "/var/log/gitpulse/service/worker_output.log"',
                '+COMPONENT_PATH = "components/very_long_component_name.tsx"',
                '+REQUEST_UUID = "123e4567-e89b-12d3-a456-426614174000"',
                '+DOCS_URL = "https://docs.example.org/projects/gitpulse/overview"',
            ]
        )
        res = scan_secrets_and_mask(diff_text)
        self.assertTrue(res["passed"])
        self.assertEqual(res["findings"], [])

    def test_unquoted_yaml_secret_url_credentials_and_pgp_block_redacted(self) -> None:
        yaml_secret = "tok_yaml_SyntheticUnquoted987654"
        url_secret = "DbPass_987654_Secret!"
        pgp_header = "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----"
        pgp_body_1 = "lQOYBGPexampleSyntheticBase64LineOne12345"
        pgp_body_2 = "mQENBFexampleSyntheticBase64LineTwo67890"
        pgp_footer = "-----END PGP " + "PRIVATE KEY BLOCK-----"

        diff_text = "\n".join(
            [
                "diff --git a/deploy.yml b/deploy.yml",
                "new file mode 100644",
                "--- /dev/null",
                "+++ b/deploy.yml",
                "@@ -0,0 +1,7 @@",
                f"+api_token: {yaml_secret}",
                f"+database_url: https://deploy_user:{url_secret}@db.internal.example/app",
                "+signing_key: |",
                f"+  {pgp_header}",
                f"+  {pgp_body_1}",
                f"+  {pgp_body_2}",
                f"+  {pgp_footer}",
            ]
        )
        res = scan_secrets_and_mask(diff_text)
        self.assertFalse(res["passed"])
        rules = {f["rule"] for f in res["findings"]}
        self.assertIn("secret_assignment", rules)
        self.assertIn("url_credentials", rules)
        self.assertIn("private_key_block", rules)

        findings_json = json.dumps(res["findings"])
        masked = res["masked_diff"]
        self.assertIn("[REDACTED_SECRET]", masked)
        for raw in (yaml_secret, url_secret, pgp_header, pgp_body_1, pgp_body_2, pgp_footer):
            self.assertNotIn(raw, masked)
            self.assertNotIn(raw, findings_json)

    def test_deleted_secret_redacted_without_blocking_removal_commit(self) -> None:
        repo = self.tmp_dir / "remove_secret_repo"
        repo.mkdir()
        _init_repo(repo)
        removed_secret = "sk-live-" + "RemovedOldSecretValue987654321"
        (repo / "creds.py").write_text(
            f'API_KEY = "{removed_secret}"\n',
            encoding="utf-8",
        )
        _git(repo, "add", "creds.py")
        _git(repo, "commit", "-m", "Initial creds commit")

        # Remove the hardcoded secret and replace with env lookup.
        (repo / "creds.py").write_text(
            'import os\n\nAPI_KEY = os.getenv("API_KEY", "")\n',
            encoding="utf-8",
        )

        snap = get_repo_snapshot(repo)
        res = run_all_checks(repo, snapshot=snap)
        self.assertTrue(res["secrets"]["passed"])
        self.assertEqual(res["secrets"]["findings"], [])
        self.assertFalse(res["blocked"])
        self.assertNotIn(removed_secret, res["masked_diff"])
        self.assertIn("[REDACTED_SECRET]", res["masked_diff"])

    def test_secret_past_24kb_in_large_file_caught_by_run_all_checks(self) -> None:
        repo = self.tmp_dir / "large_file_secret_repo"
        repo.mkdir()
        _init_repo(repo)

        # Build a ~600KB Python file (>512KB) with a secret appended at the end, past 24KB diff cap.
        filler_line = "# " + ("benign_padding_text_" * 4) + "\n"
        repeat_count = (600_000 // len(filler_line)) + 1
        late_secret = "ghp_" + "Past512KBFileSecretToken12345678"
        content = (filler_line * repeat_count) + f'LATE_TOKEN = "{late_secret}"\n'
        target_file = repo / "large_config.py"
        target_file.write_text(content, encoding="utf-8")
        self.assertGreater(target_file.stat().st_size, 550_000)

        snap = get_repo_snapshot(repo)
        self.assertTrue(snap["diff_truncated"])
        self.assertNotIn(late_secret, snap["raw_diff"])

        res = run_all_checks(repo, snapshot=snap)
        self.assertTrue(res["blocked"])
        self.assertFalse(res["secrets"]["passed"])
        self.assertTrue(
            any(
                f["file"] == "large_config.py" and f["rule"] == "github_token"
                for f in res["secrets"]["findings"]
            )
        )
        self.assertNotIn(late_secret, json.dumps(res["secrets"]["findings"]))
        self.assertNotIn(late_secret, res["masked_diff"])

    def test_test_gate_pass_fail_timeout_and_skip(self) -> None:
        # 1. SKIP when no tests exist
        no_tests_repo = self.tmp_dir / "no_tests"
        no_tests_repo.mkdir()
        _init_repo(no_tests_repo)
        skip_res = run_test_gate(no_tests_repo)
        self.assertEqual(skip_res["status"], "SKIP")
        self.assertTrue(skip_res["passed"])

        # 2. PASS with real unittest suite
        pass_repo = self.tmp_dir / "pass_tests"
        (pass_repo / "tests").mkdir(parents=True)
        _init_repo(pass_repo)
        (pass_repo / "tests" / "test_sample.py").write_text(
            "import unittest\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_ok(self):\n"
            "        self.assertEqual(2 + 2, 4)\n",
            encoding="utf-8",
        )
        pass_res = run_test_gate(pass_repo)
        self.assertEqual(pass_res["status"], "PASS")
        self.assertTrue(pass_res["passed"])
        self.assertEqual(pass_res["exit_code"], 0)

        # 3. FAIL blocks commit via run_all_checks
        (pass_repo / "tests" / "test_sample.py").write_text(
            "import unittest\n\n"
            "class T(unittest.TestCase):\n"
            "    def test_fail(self):\n"
            "        self.assertEqual(2 + 2, 5)\n",
            encoding="utf-8",
        )
        all_fail = run_all_checks(pass_repo)
        self.assertEqual(all_fail["tests"]["status"], "FAIL")
        self.assertFalse(all_fail["tests"]["passed"])
        self.assertTrue(all_fail["blocked"])

        # 4. Timeout handling
        timeout_res = run_test_gate(
            pass_repo,
            timeout_sec=1,
            runner_cmd=[sys.executable, "-c", "import time; time.sleep(5)"],
        )
        self.assertEqual(timeout_res["status"], "FAIL")
        self.assertFalse(timeout_res["passed"])
        self.assertTrue(timeout_res["timed_out"])

        # 5. Missing/unexecutable runner binary
        missing_runner = run_test_gate(
            pass_repo,
            runner_cmd=["/nonexistent/binary/runner_xyz"],
        )
        self.assertEqual(missing_runner["status"], "FAIL")
        self.assertFalse(missing_runner["passed"])

    def test_multilang_js_ts_cpp_and_json_checks(self) -> None:
        repo = self.tmp_dir / "polyglot_repo"
        repo.mkdir()
        _init_repo(repo)

        # 1. Valid JS with nested loop + commented fake loop (comment must be ignored)
        (repo / "calc.js").write_text(
            "// for (let x = 0; x < 5; x++) { for (let y = 0; y < 5; y++) {} }\n"
            "function pairSum(arr) {\n"
            "  let total = 0;\n"
            "  for (let i = 0; i < arr.length; i++) {\n"
            "    for (let j = 0; j < arr.length; j++) {\n"
            "      total += arr[i] + arr[j];\n"
            "    }\n"
            "  }\n"
            "  return total;\n"
            "}\n",
            encoding="utf-8",
        )

        # 2. Valid TS arrow function + valid C++ with missing external header tolerance
        (repo / "view.ts").write_text(
            "export const renderGrid = (rows: number[]) => {\n"
            "  return rows.map((r) => r * 2);\n"
            "};\n",
            encoding="utf-8",
        )
        (repo / "algo.cpp").write_text(
            '#include "external_missing_sdk.hpp"\n'
            "int sumGrid(int n) {\n"
            "  int s = 0;\n"
            "  for (int i = 0; i < n; ++i) {\n"
            "    for (int j = 0; j < n; ++j) {\n"
            "      s += i + j;\n"
            "    }\n"
            "  }\n"
            "  return s;\n"
            "}\n",
            encoding="utf-8",
        )
        (repo / "config.json").write_text('{"name": "polyglot"}\n', encoding="utf-8")

        snap = get_repo_snapshot(repo)
        res = run_all_checks(repo, snapshot=snap)
        self.assertTrue(res["ast"]["passed"])
        self.assertFalse(res["blocked"])
        for rel in ("calc.js", "view.ts", "algo.cpp", "config.json"):
            self.assertIn(rel, res["ast"]["checked_files"])
        self.assertIn("calc.js:pairSum", res["ast"]["changed_functions"])
        self.assertIn("view.ts:renderGrid", res["ast"]["changed_functions"])
        self.assertIn("algo.cpp:sumGrid", res["ast"]["changed_functions"])

        # Only real nested loops in calc.js and algo.cpp should warn (comment in calc.js ignored).
        warn_files = [w["file"] for w in res["ast"]["warnings"]]
        self.assertEqual(warn_files.count("calc.js"), 1)
        self.assertEqual(warn_files.count("algo.cpp"), 1)

        # 3. Broken JSON & JS/TS syntax error should block commit
        (repo / "broken.json").write_text('{\n  "ok": true,\n  "bad": \n}\n', encoding="utf-8")
        (repo / "bad.ts").write_text("function oops() {\n  return 1;\n", encoding="utf-8")
        (repo / "bad.js").write_text("function broken( {\n  return 2;\n}\n", encoding="utf-8")

        bad_snap = get_repo_snapshot(repo)
        bad_res = run_all_checks(repo, snapshot=bad_snap)
        self.assertFalse(bad_res["ast"]["passed"])
        self.assertTrue(bad_res["blocked"])
        err_files = {e["file"] for e in bad_res["ast"]["syntax_errors"]}
        self.assertTrue({"broken.json", "bad.ts", "bad.js"}.issubset(err_files))

    def test_node_package_json_test_gate(self) -> None:
        import shutil
        if not shutil.which("npm") or not shutil.which("node"):
            self.skipTest("node/npm not installed")

        repo = self.tmp_dir / "node_tests_repo"
        repo.mkdir()
        _init_repo(repo)
        (repo / "package.json").write_text(
            json.dumps({"name": "demo-js", "scripts": {"test": "node --test"}}),
            encoding="utf-8",
        )
        (repo / "math.test.mjs").write_text(
            'import test from "node:test";\n'
            'import assert from "node:assert/strict";\n'
            'test("adds numbers", () => { assert.equal(1 + 2, 3); });\n',
            encoding="utf-8",
        )

        pass_res = run_all_checks(repo)
        self.assertEqual(pass_res["tests"]["runner"], "npm test")
        self.assertEqual(pass_res["tests"]["status"], "PASS")
        self.assertFalse(pass_res["blocked"])

        (repo / "math.test.mjs").write_text(
            'import test from "node:test";\n'
            'import assert from "node:assert/strict";\n'
            'test("fails intentionally", () => { assert.equal(1 + 2, 99); });\n',
            encoding="utf-8",
        )
        fail_res = run_all_checks(repo)
        self.assertEqual(fail_res["tests"]["status"], "FAIL")
        self.assertTrue(fail_res["blocked"])

    def test_high_entropy_secret_with_example_substring_not_bypassed(self) -> None:
        # Realistic custom key containing "example_" with high entropy must still block,
        # while short/low-entropy placeholders remain allowed.
        high_ent_fake = "ski-example_" + "9876543210abcdefXY"
        diff_blocked = "\n".join(
            [
                "diff --git a/cfg.py b/cfg.py",
                "new file mode 100644",
                "--- /dev/null",
                "+++ b/cfg.py",
                "@@ -0,0 +1,2 @@",
                f'+API_KEY = "{high_ent_fake}"',
            ]
        )
        blocked_res = scan_secrets_and_mask(diff_blocked)
        self.assertFalse(blocked_res["passed"])
        self.assertIn("[REDACTED_SECRET]", blocked_res["masked_diff"])
        self.assertNotIn(high_ent_fake, blocked_res["masked_diff"])

        diff_placeholder = "\n".join(
            [
                "diff --git a/cfg.py b/cfg.py",
                "new file mode 100644",
                "--- /dev/null",
                "+++ b/cfg.py",
                "@@ -0,0 +1,2 @@",
                '+API_KEY = "dummy-key"',
                '+OTHER_KEY = "your_api_key_here"',
            ]
        )
        ok_res = scan_secrets_and_mask(diff_placeholder)
        self.assertTrue(ok_res["passed"])
        self.assertEqual(ok_res["findings"], [])

    def test_jsx_slash_expressions_and_common_code_data_no_false_positive(self) -> None:
        # JSX expressions like ({p.age}/{p.gender})</td> must not be misparsed as regexes.
        jsx_src = (
            "export const Card = ({ p }) => {\n"
            "  const body = JSON.stringify({ password: cleanPass, token: data.token });\n"
            "  return <td>{p.name} ({p.age}/{p.gender})</td>;\n"
            "};\n"
        )
        repo = self.tmp_dir / "jsx_repo"
        repo.mkdir()
        _init_repo(repo)
        (repo / "Card.jsx").write_text(jsx_src, encoding="utf-8")
        (repo / "package.json").write_text(
            '{\n  "devDependencies": {\n    "@vitejs/plugin-react": "^6.1.0"\n  }\n}\n',
            encoding="utf-8",
        )
        (repo / "styles.css").write_text(
            "@import url('https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;700&display=swap');\n",
            encoding="utf-8",
        )
        (repo / "records.csv").write_text(
            '50,MALE,"Kashipur, Roorkee",Kitibhkusta,KAYACHIKITSA,"TRAYODASHANG GUGGULU-2TAB BD"\n'
            '51,male,"Moh-Kayasthan,Chandpur,Bijnor",SHALYA,PARIKARTIKA,\n',
            encoding="utf-8",
        )
        (repo / "export.py").write_text(
            "path = os.path.join('opd', 'opd_patients_all.csv')\n",
            encoding="utf-8",
        )

        res = run_all_checks(repo)
        self.assertTrue(res["ast"]["passed"], msg=res["ast"]["syntax_errors"])
        self.assertTrue(res["secrets"]["passed"], msg=res["secrets"]["findings"])
        self.assertFalse(res["blocked"])


if __name__ == "__main__":
    unittest.main()
