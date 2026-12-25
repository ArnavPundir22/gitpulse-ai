"""CI/CD integration, PR comment upsert, and Git hook automation."""

from gitpulse.automation.runner import (
    format_markdown_report,
    install_pre_commit_hook,
    post_pr_comment,
    run_ci_analysis,
)

__all__ = [
    "format_markdown_report",
    "install_pre_commit_hook",
    "post_pr_comment",
    "run_ci_analysis",
]
