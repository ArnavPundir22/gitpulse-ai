"""Core Git inspection, static analysis, secret scanning, and test execution."""

from gitpulse.core.checks import (
    SECRET_ENTROPY_THRESHOLD,
    run_all_checks,
    run_ast_checks,
    run_test_gate,
    scan_secrets_and_mask,
    shannon_entropy,
)
from gitpulse.core.git_ops import (
    GitOpsError,
    append_daily_log,
    commit_and_push,
    get_repo_snapshot,
    validate_repo,
)

__all__ = [
    "GitOpsError",
    "SECRET_ENTROPY_THRESHOLD",
    "append_daily_log",
    "commit_and_push",
    "get_repo_snapshot",
    "run_all_checks",
    "run_ast_checks",
    "run_test_gate",
    "scan_secrets_and_mask",
    "shannon_entropy",
    "validate_repo",
]
