"""Sample repository generator for local integration verification and testing."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

DEFAULT_SANDBOX_REPO = Path(__file__).resolve().parents[3] / ".sandbox"
SCENARIOS = ("clean", "secret", "syntax", "failing_test")

_BASE_README = """# Task Metrics Service

Sample service repository for verifying GitPulse static, secret, and test gates.
"""

_BASE_APP = '''"""Sprint velocity and task metrics helpers."""

from __future__ import annotations


def calculate_velocity(tasks: list[dict]) -> int:
    """Sum story points for completed tasks."""
    return sum(int(t.get("points", 0)) for t in tasks if t.get("done"))


def summarize_sprint(tasks: list[dict]) -> dict[str, int]:
    """Return total, done, and velocity metrics for a sprint."""
    done_count = sum(1 for t in tasks if t.get("done"))
    return {
        "total": len(tasks),
        "done": done_count,
        "velocity": calculate_velocity(tasks),
    }
'''

_BASE_TEST = '''"""Unit tests for Task Metrics Service."""

import unittest

from app import calculate_velocity, summarize_sprint


class TestMetrics(unittest.TestCase):
    def test_calculate_velocity(self) -> None:
        tasks = [
            {"title": "Auth", "points": 5, "done": True},
            {"title": "UI", "points": 3, "done": False},
            {"title": "Tests", "points": 8, "done": True},
        ]
        self.assertEqual(calculate_velocity(tasks), 13)

    def test_summarize_sprint(self) -> None:
        tasks = [{"points": 2, "done": True}, {"points": 4, "done": False}]
        self.assertEqual(
            summarize_sprint(tasks),
            {"total": 2, "done": 1, "velocity": 2},
        )


if __name__ == "__main__":
    unittest.main()
'''


def _git(repo: Path, args: list[str]) -> None:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        errors="replace",
        env=env,
        timeout=30,
    )
    if res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {res.stderr.strip()}")


def reset_sandbox_repo(
    scenario: str = "clean", target_dir: Path = DEFAULT_SANDBOX_REPO
) -> dict:
    """Create or reset a local sample repository with the specified verification state."""
    if scenario not in SCENARIOS:
        raise ValueError(
            f"Unsupported scenario {scenario!r}. Choose from: {', '.join(SCENARIOS)}"
        )

    target = Path(target_dir).resolve()
    if (
        target.exists()
        and not (target / ".gitpulse_sandbox").exists()
        and target != DEFAULT_SANDBOX_REPO.resolve()
    ):
        raise ValueError("Refusing to overwrite non-sandbox directory")
    if target.exists():
        shutil.rmtree(target)
    (target / "tests").mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    init_res = subprocess.run(
        ["git", "init", "-b", "main", str(target)],
        capture_output=True,
        text=True,
        errors="replace",
        env=env,
        timeout=30,
    )
    if init_res.returncode != 0:
        raise RuntimeError(f"git init failed: {init_res.stderr.strip()}")

    _git(target, ["config", "user.name", "Sandbox User"])
    _git(target, ["config", "user.email", "dev@example.local"])

    (target / ".gitignore").write_text(
        "__pycache__/\n*.pyc\n.pytest_cache/\n.gitpulse_sandbox\n", encoding="utf-8"
    )
    (target / ".gitpulse_sandbox").write_text("gitpulse-sandbox\n", encoding="utf-8")
    (target / "README.md").write_text(_BASE_README, encoding="utf-8")
    (target / "app.py").write_text(_BASE_APP, encoding="utf-8")
    (target / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (target / "tests" / "test_app.py").write_text(_BASE_TEST, encoding="utf-8")

    _git(target, ["add", "-A"])
    _git(target, ["commit", "-m", "Initial base commit"])

    if scenario == "clean":
        (target / "app.py").write_text(
            _BASE_APP
            + '''

def calculate_completion_rate(tasks: list[dict]) -> float:
    """Return completion percentage in [0.0, 100.0]."""
    if not tasks:
        return 0.0
    done = sum(1 for t in tasks if t.get("done"))
    return round((done / len(tasks)) * 100.0, 2)
''',
            encoding="utf-8",
        )
        (target / "tests" / "test_app.py").write_text(
            _BASE_TEST.replace(
                "from app import calculate_velocity, summarize_sprint",
                "from app import calculate_completion_rate, calculate_velocity, summarize_sprint",
            ).replace(
                'if __name__ == "__main__":',
                '''    def test_completion_rate(self) -> None:
        tasks = [{"done": True}, {"done": False}, {"done": True}, {"done": True}]
        self.assertEqual(calculate_completion_rate(tasks), 75.0)
        self.assertEqual(calculate_completion_rate([]), 0.0)


if __name__ == "__main__":''',
            ),
            encoding="utf-8",
        )
    elif scenario == "secret":
        fixture_key = "sk-live-" + "example_fixture_9876543210"
        (target / "config.py").write_text(
            f'"""Service configuration with intentional credential fixture."""\n\n'
            f'SERVICE_NAME = "task-metrics"\n'
            f'STRIPE_API_KEY = "{fixture_key}"\n',
            encoding="utf-8",
        )
    elif scenario == "syntax":
        (target / "app.py").write_text(
            _BASE_APP
            + '''

def broken_metric(tasks: list[dict])
    """Syntax error fixture: missing colon."""
    return len(tasks)
''',
            encoding="utf-8",
        )
    elif scenario == "failing_test":
        (target / "app.py").write_text(
            _BASE_APP.replace(
                'return sum(int(t.get("points", 0)) for t in tasks if t.get("done"))',
                'return sum(int(t.get("points", 0)) for t in tasks if t.get("done")) + 999',
            ),
            encoding="utf-8",
        )

    return {
        "scenario": scenario,
        "repo_path": str(target),
        "status": "ready",
    }
