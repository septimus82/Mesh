from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]


def test_ci_workflow_keeps_the_baseline_check_and_its_reports_without_the_pr_comment() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    workflow = repo_root / ".github" / "workflows" / "ci.yml"
    assert workflow.exists()

    text = workflow.read_text(encoding="utf-8")
    assert "Baseline diff markdown artifact" in text
    assert "artifacts/baseline_diff.md" in text
    assert "Baseline diff JSON artifact" in text
    assert "artifacts/baseline_diff.json" in text
    assert "--format json" in text
    assert "if regressions > 0" in text
    # The check itself: on both OSes, on every run, and a regression fails the job.
    gate = text[text.index("      - name: Diff against baseline\n"):text.index("      - name: Baseline diff markdown artifact\n")]
    assert gate.rstrip().endswith("--base tooling/metrics/ci_baseline_artifacts --curr artifacts --fail-on-regression")
    assert "if:" not in gate and "continue-on-error" not in gate
    # The PR comment is gone (TD5 Q3, the owner's decision), and so is the permission only it needed.
    assert "mesh-baseline-diff" not in text and "create-or-update-comment" not in text
    assert "pull-requests: write" not in text
