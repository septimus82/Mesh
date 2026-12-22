from __future__ import annotations

import argparse
from typing import Callable

# The CLI's apply-plan command (``mesh_cli.ai``): the CLI passes it in, so engine.tooling never imports the CLI.
ApplyPlanHandler = Callable[[argparse.Namespace], int]


def apply_plan(
    *,
    plan_path: str,
    ai_safe: bool = False,
    dry_run: bool = False,
    no_lint: bool = False,
    run_tests: bool = False,
    handler: ApplyPlanHandler | None = None,
) -> int:
    """Shared apply-plan entrypoint for pipeline/orchestrators: runs ``handler``, the CLI's apply-plan command."""
    if handler is None:
        raise ValueError("applying a plan needs the CLI's apply-plan handler; run it through the mesh command")
    args = argparse.Namespace(
        command="apply-plan",
        plan_path=plan_path,
        ai_safe=ai_safe,
        dry_run=dry_run,
        no_lint=no_lint,
        run_tests=run_tests,
    )
    return int(handler(args))

