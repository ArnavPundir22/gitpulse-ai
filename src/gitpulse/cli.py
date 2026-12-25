"""Unified command-line entrypoint for GitPulse."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from gitpulse.automation.runner import (
    install_pre_commit_hook,
    run_ci_analysis,
    run_daily_digest,
)
from gitpulse.automation.sandbox import DEFAULT_SANDBOX_REPO, SCENARIOS, reset_sandbox_repo
from gitpulse.core.checks import run_all_checks
from gitpulse.core.git_ops import GitOpsError, get_repo_snapshot, validate_repo
from gitpulse.web.server import serve


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="gitpulse",
        description="Automated pre-commit quality gate, PR reviewer, and changelog generator.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_srv = sub.add_parser("serve", help="Start the local review dashboard and HTTP API")
    p_srv.add_argument("--host", default=None)
    p_srv.add_argument("--port", type=int, default=None)
    p_srv.add_argument("--repo", default=None, help="Default repository path for the UI")

    p_ana = sub.add_parser("analyze", help="Analyze PR or working-tree diff and output Markdown report")
    p_ana.add_argument("--repo", default=".")
    p_ana.add_argument("--base", default=None)
    p_ana.add_argument("--offline", action="store_true")
    p_ana.add_argument("--post-pr", action="store_true")
    p_ana.add_argument("--report-out", default=None)

    p_hook = sub.add_parser("pre-commit", help="Run static, secret, and test checks before committing")
    p_hook.add_argument("--repo", default=".")

    p_inst = sub.add_parser("install-hook", help="Install automatic git pre-commit hook")
    p_inst.add_argument("repo", nargs="?", default=".")
    p_inst.add_argument("--force", action="store_true")

    p_sb = sub.add_parser("sandbox", help="Create or reset a local fixture repository for testing")
    p_sb.add_argument("--scenario", choices=SCENARIOS, default="clean")
    p_sb.add_argument("--dir", default=str(DEFAULT_SANDBOX_REPO))

    p_dig = sub.add_parser(
        "digest",
        help="Collect daily commits/logs and draft achievement & social media updates",
    )
    p_dig.add_argument("--repo", default=".")
    p_dig.add_argument("--since", default="24 hours ago")
    p_dig.add_argument("--limit", type=int, default=25)
    p_dig.add_argument("--offline", action="store_true")
    p_dig.add_argument("--post-issue", action="store_true")
    p_dig.add_argument("--out", default=None)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "serve":
            return serve(
                host=args.host,
                port=args.port,
                default_repo=Path(args.repo) if args.repo else None,
            )

        if args.cmd == "analyze":
            code, _, md = run_ci_analysis(
                repo_path=args.repo,
                base_ref=args.base,
                offline=args.offline,
                post_pr=args.post_pr,
                report_out=args.report_out,
            )
            print(md)
            return code

        if args.cmd == "pre-commit":
            root = validate_repo(args.repo)
            snap = get_repo_snapshot(root)
            if not snap["has_changes"]:
                return 0
            checks = run_all_checks(root, snapshot=snap)
            for warn in checks["ast"]["warnings"]:
                print(f"[gitpulse WARN] {warn['message']}", file=sys.stderr)
            if checks["blocked"]:
                for reason in checks["block_reasons"]:
                    print(f"[gitpulse BLOCKED] {reason}", file=sys.stderr)
                return 1
            print("[gitpulse PASS] All pre-commit checks passed.")
            return 0

        if args.cmd == "install-hook":
            hook_path = install_pre_commit_hook(args.repo, force=args.force)
            print(f"Installed pre-commit hook at {hook_path}")
            return 0

        if args.cmd == "sandbox":
            result = reset_sandbox_repo(scenario=args.scenario, target_dir=Path(args.dir))
            print(json.dumps(result, indent=2))
            return 0

        if args.cmd == "digest":
            code, _, md = run_daily_digest(
                repo_path=args.repo,
                since=args.since,
                limit=args.limit,
                offline=args.offline,
                post_issue=args.post_issue,
                write_md=args.out,
            )
            print(md)
            return code
    except (GitOpsError, RuntimeError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    return 0
