"""Every commit pushed to a long-lived branch keeps its own finished CI and Extended run (TD5 A2).

GitHub allows one running and one waiting run per concurrency group. A newer run cancels the running one if the
workflow asks for that, and always replaces the waiting one, so a trunk push is only safe in a group of its own. These
tests work out each workflow's group from its own expression, for the events that start it."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from tooling import ci_timing_collect

pytestmark = [pytest.mark.fast]

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
TRUNKS = ("redesign/visual-editor", "main")
BOTH = pytest.mark.parametrize("workflow", ["ci.yml", "extended.yml"])


def _text(workflow: str) -> str:
    return (WORKFLOWS / workflow).read_text(encoding="utf-8-sig")


def _push(run_id: int, branch: str = TRUNKS[0], sha: str = "a" * 40) -> dict[str, Any]:
    return {"event_name": "push", "run_id": run_id, "ref": f"refs/heads/{branch}", "ref_name": branch, "sha": sha}


def _pull_request(run_id: int, number: int) -> dict[str, Any]:
    return {"event_name": "pull_request", "run_id": run_id, "ref": f"refs/pull/{number}/merge",
            "event": {"pull_request": {"number": number}}}


def _on_branch(event: str, run_id: int, branch: str = TRUNKS[0]) -> dict[str, Any]:
    return {**_push(run_id, branch), "event_name": event}


def _value(expression: str, github: dict[str, Any]) -> Any:
    """A GitHub expression of contexts, strings, ``==``, ``&&`` and ``||``: these mean what Python's do."""
    def context(match: re.Match[str]) -> str:
        value: Any = github
        for key in match[1].split("."):
            value = value.get(key) if isinstance(value, dict) else None
        return repr(value)

    python = re.sub(r"\bgithub\.([\w.]+)", context, expression).replace("&&", " and ").replace("||", " or ")
    return eval(python, {"__builtins__": {}}, {"true": True, "false": False})  # noqa: S307 - the repository's own file


def _concurrency(workflow: str, github: dict[str, Any]) -> tuple[str, bool]:
    """(the run's group, whether it cancels the run it finds there)."""
    text = _text(workflow)
    block = re.search(r"^concurrency:\n  group: (.+)\n  cancel-in-progress: (.+)\n", text, re.M)
    assert block and len(re.findall(r"^\s*concurrency:", text, re.M)) == 1, "one concurrency block, for the whole workflow"
    github = {"workflow": workflow, **github}
    group, cancel = (re.sub(r"\$\{\{(.+?)\}\}", lambda m: str(_value(m[1], github)), part) for part in block.groups())
    return group, {"true": True, "false": False}[cancel.lower()]


@BOTH
def test_no_run_can_cancel_or_replace_a_trunk_push(workflow: str) -> None:
    pushes = [_push(run_id, branch, sha) for run_id, (branch, sha) in enumerate(
        [(b, s * 40) for b in (*TRUNKS, "release/1") for s in "abc"] + [(TRUNKS[0], "a" * 40)],  # (one sha twice)
        start=51_000_000_000)]
    others = [_on_branch("workflow_dispatch", 52_000_000_000), _on_branch("workflow_dispatch", 52_000_000_001, "main"),
              _on_branch("schedule", 52_000_000_002), _pull_request(52_000_000_003, 344)]
    groups = [_concurrency(workflow, run)[0] for run in pushes]
    assert len(set(groups)) == len(pushes), f"trunk pushes share a group: {groups}"
    assert not set(groups) & {_concurrency(workflow, run)[0] for run in others}


@BOTH
def test_a_new_push_to_a_pull_request_still_cancels_its_older_run_only(workflow: str) -> None:
    older, newer, other = (_concurrency(workflow, _pull_request(i, n)) for i, n in ((1, 700), (2, 700), (3, 701)))
    assert older == newer and newer[1] is True
    assert other[0] != newer[0]


def test_manual_and_scheduled_runs_are_grouped_by_branch_as_before() -> None:
    for workflow, cancels in (("ci.yml", True), ("extended.yml", False)):
        first, second, elsewhere = (_concurrency(workflow, _on_branch("workflow_dispatch", i, b))
                                    for i, b in ((1, "x"), (2, "x"), (3, "y")))
        assert first == second == (second[0], cancels) and elsewhere[0] != first[0], workflow
    assert _concurrency("extended.yml", _on_branch("schedule", 4)) == _concurrency(
        "extended.yml", _on_branch("workflow_dispatch", 5))


@BOTH
def test_every_trunk_push_starts_the_workflow(workflow: str) -> None:
    push = re.search(r"^  push:\n((?:    .+\n)+)", _text(workflow), re.M)
    assert push and TRUNKS[0] in push[1] and "paths" not in push[1]
    if workflow == "ci.yml":
        assert push[1] == f"    branches: [{TRUNKS[1]}, {TRUNKS[0]}, 'release/**']\n"


# Every job, with its condition if it has one. #422's duplicate check could leave the jobs out of a pull request from the
# trunk itself; it went with the only one there was, #344 (TD5 C2). A new job, or a new condition, is put here on purpose.
_ASKED = "github.event_name != 'workflow_dispatch' || inputs.python313"
CONDITIONS: dict[str, dict[str, str | None]] = {
    "ci.yml": {**dict.fromkeys(("arcade3-canary", "web-smoke", "pytest", "verify", "installed", "acceptance", "replays",
                                "baseline-growth")), "tests": "${{ always() }}", "ship": ">-"},  # (ship: release branches)
    "extended.yml": {"lane": None, "gpu-shards": "${{ always() }}", "default": f"${{{{ {_ASKED} }}}}",
                     "default-shards": f"${{{{ ({_ASKED}) && always() }}}}", "quarantine": None},
}


@BOTH
def test_every_job_runs_for_every_push_and_pull_request(workflow: str) -> None:
    text = _text(workflow)
    parts = re.split(r"^  ([\w-]+):\n", text[text.index("\njobs:\n") + len("\njobs:\n"):], flags=re.M)
    jobs = dict(zip(parts[1::2], parts[2::2]))
    found = {name: (re.findall(r"^    if: (.*?)(?:  #.*)?$", job, re.M) or [None]) for name, job in jobs.items()}
    assert found == {name: [condition] for name, condition in CONDITIONS[workflow].items()}
    # Only a fan-in waits for other jobs, and it runs whatever they did.
    waiting = {name for name, job in jobs.items() if re.search(r"^    needs:", job, re.M)}
    assert waiting == {name for name, condition in CONDITIONS[workflow].items() if "always()" in (condition or "")}
    for name in {"arcade3-canary", "web-smoke"} & set(jobs):  # (their checks' names: "<job> (required, py3.11)")
        assert f"    name: {name} (required, py${{{{ matrix.python }}}})\n" in jobs[name]
        assert '      matrix:\n        python: ["3.11"]\n' in jobs[name]


def test_two_workflows_run_by_themselves_once_a_week_on_different_days() -> None:
    crons = {path.name: re.findall(r'^    - cron: "(.+?)"', _text(path.name), re.M) for path in WORKFLOWS.glob("*.yml")}
    assert {name for name, found in crons.items() if found} == {"extended.yml", "new_releases.yml"}
    days = []
    for (cron,) in filter(None, crons.values()):
        weekly = re.fullmatch(r"\d+ \d+ \* \* ([0-6])", cron)
        assert weekly, cron
        days.append(weekly[1])
    assert len(set(days)) == len(days), "one a day: each takes many runners"


def test_a_workflow_started_by_hand_works_on_the_trunk_unless_told_otherwise() -> None:
    defaults = {path.name: re.findall(r'^      target_ref:\n(?:        .+\n)*?        default: "(.+?)"', _text(path.name), re.M)
                for path in WORKFLOWS.glob("*.yml")}
    assert {name: found for name, found in defaults.items() if found} == {
        "release_draft.yml": [TRUNKS[0]], "update_ci_baseline.yml": [TRUNKS[0]]}


def test_the_timings_collected_by_hand_are_the_merges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def gh(*args: str) -> str:
        calls.append(args)
        return "[]"

    monkeypatch.setattr(ci_timing_collect, "_gh", gh)
    assert ci_timing_collect.collect(TRUNKS[0], 30, tmp_path) == []
    listing = calls[0]
    assert listing[:2] == ("run", "list") and listing[listing.index("--event") + 1] == "push"


def test_ci_reports_only_what_somebody_reads() -> None:
    # TD5 Q3: the rolling timing job warned on every run, and the PR comment compared with a February baseline.
    text = _text("ci.yml")
    for gone in ("--rolling", "ci_timing_collect", "find-comment", "create-or-update-comment", "mesh-baseline-diff",
                 "issues/comments", "pull-requests:", ": write"):
        assert gone not in text, gone
