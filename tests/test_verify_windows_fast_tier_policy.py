"""#422 F13-D: what the committed Windows timing policy (tooling/metrics/verify_step_budget.json and the runner-speed model
verify_step_speed_model.json, as mesh_cli.verify applies them) does with the fast tier this change restores, on every
runner speed CI has been calibrated on, and with a fast tier that really regressed. Nothing here changes the policy:
it pins what the policy decides, so a later change that would stop it catching a regression fails here.

- The restored fast tier (``RESTORED_MS`` at runner speed 1.0, the level after #437 on 2026-11-02, 111-120 s) is reported
  but never failed, on the fastest, the median and the slowest calibrated runner.
- The run that failed (43367798102: 213.97 s at speed 1.28) fails as it did; the waterfall PR's run at the same speed
  (43298153060: 181.34 s at 1.27) passes as it did.
- pytest-fast (only: every other Windows ceiling stays on raw time) is speed-adjusted beyond the calibrated range
  (owner decision 2026-12-19): the fixed ceiling covers runners up to the slowest calibrated speed (1.302); beyond it,
  it stretches by (speed / 1.302) ** 0.797, the model's slope, speed capped at 1.5. Every Windows verify run logged
  since 2026-11-13 gets the verdict below (the four timing-only failures of Dec 2026, unchanged code that passed on a
  rerun, now pass; 43367798102 still fails), and the F13-D fast tier is caught on exactly the runner speeds it was
  caught on before (1.19 and up), however slow the runner, with a 7.9% margin wherever the ceiling stretches.
- A substantial regression is still caught, and never excused by the speed advisory: on the slowest calibrated runner
  from x1.4 the restored time, on a median runner from x1.7, on the fastest only from x2.5 (the ceiling is a fixed
  time; gradual growth on fast runners is the rolling check's to see, ci_timing_analysis.py --rolling).
- An enforced step's overrun is excused only on a runner slow enough to explain it (rule f): the same duration fails on
  a median runner.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import mesh_cli.verify as verify_mod
from mesh_cli.verify_speed_advisory import build_speed_advisory

pytestmark = pytest.mark.fast

_REPO = Path(__file__).resolve().parents[1]
_BUDGET = _REPO / "tooling" / "metrics" / "verify_step_budget.json"
_MODEL = json.loads((_REPO / "tooling" / "metrics" / "verify_step_speed_model.json").read_text(encoding="utf-8"))
_WIN = _MODEL["platforms"]["windows"]
SLOWEST, FASTEST = (float(v) for v in reversed(_WIN["speed_seen"]))
RESTORED_MS = 120_000  # the fast tier at runner speed 1.0 that this change restores (CI after #437: 111-120 s)


def _run(speed: float, **steps_ms: int) -> dict[str, Any]:
    """A Windows verify-all run on a runner of ``speed``: every reference step its reference time x speed (so the speed
    estimate is exactly ``speed``), the named steps as given."""
    ms = {name: round(ref * speed) for name, ref in _WIN["speed_reference_ms"].items()}
    ms.update({name.replace("_", "-"): value for name, value in steps_ms.items()})
    return {"schema_version": 1, "steps": [{"name": n, "ok": True, "ms": v} for n, v in ms.items()]}


def _gate(monkeypatch: pytest.MonkeyPatch, run: dict[str, Any],
          budget: Path = _BUDGET) -> tuple[int, dict[str, Any], dict[str, Any]]:
    """The step-budget gate as verify-all runs it (the committed budgets and speed model, or ``budget``), rule f applied
    with the committed advisory: (code, payload, advisory). With the model passed, a Windows ceiling normalised for
    runner speed as on Linux (both ways, from speed 1.0) would show here: 43367798102 would pass."""
    monkeypatch.setenv("MESH_VERIFY_STEP_BUDGET_NO_HISTORY", "1")
    monkeypatch.setattr(verify_mod, "_verify_step_budget_platform", lambda: "windows")
    code, _error, payload = verify_mod._evaluate_verify_step_budget_guard(
        step_durations_payload=run, baseline_path=budget, update_command="noop", artifacts_dir=None,
        speed_model=verify_mod._ceiling_speed_model(_REPO))
    advisory = build_speed_advisory(step_durations_payload=run, budget_payload=payload, model=_MODEL,
                                    platform="windows", enforcement_active=True)
    code, _record = verify_mod._apply_rule_f(code, payload, advisory)
    return code, payload, advisory


def _fast_tier_at(speed: float, at_median_ms: float = RESTORED_MS) -> int:
    """The fast tier's time on a runner of ``speed``, by the model's own slope for it."""
    return round(at_median_ms * speed ** float(_WIN["steps"]["pytest-fast"]["slope"]))


def _row(payload: dict[str, Any], name: str) -> dict[str, Any]:
    return next(r for r in payload["checked_steps"] if r["name"] == name)


@pytest.mark.parametrize("speed", [FASTEST, 1.0, SLOWEST])
def test_the_restored_fast_tier_is_never_failed_on_any_calibrated_runner(monkeypatch: pytest.MonkeyPatch,
                                                                         speed: float) -> None:
    code, payload, _advisory = _gate(monkeypatch, _run(speed, pytest_fast=_fast_tier_at(speed)))
    row = _row(payload, "pytest-fast")
    assert code == 0 and row["gate_ok"] and row["policy"] == "report-only", row
    assert row["effective_ms"] < 0.8 * row["ceiling_ms"], ("a fifth or more of headroom under the hard ceiling", row)


def test_the_failed_post_merge_run_fails_as_it_did_and_the_pr_run_passes_as_it_did(
        monkeypatch: pytest.MonkeyPatch) -> None:
    code, payload, _advisory = _gate(monkeypatch, _run(1.28, pytest_fast=213_973))
    assert code != 0 and payload["offenders"][0]["name"] == "pytest-fast" and payload["offenders"][0]["over_ceiling"]
    assert _row(payload, "pytest-fast")["ceiling_ms"] == 201_003
    speed = _row(payload, "pytest-fast")["ceiling_speed"]  # under 1.302: the fixed ceiling, unstretched
    assert (round(speed["used"], 2), speed["stretch"], speed["normalised_ms"]) == (1.28, 1.0, 213_973), speed
    code, payload, _advisory = _gate(monkeypatch, _run(1.27, pytest_fast=181_341))
    assert code == 0 and _row(payload, "pytest-fast")["gate_ok"]


@pytest.mark.parametrize(("speed", "growth"), [(SLOWEST, 1.4), (1.0, 1.7), (FASTEST, 2.5)])
def test_a_substantial_fast_tier_regression_is_still_caught_and_never_excused(monkeypatch: pytest.MonkeyPatch,
                                                                              speed: float, growth: float) -> None:
    regressed = round(_fast_tier_at(speed) * growth)
    code, payload, advisory = _gate(monkeypatch, _run(speed, pytest_fast=regressed))
    assert code != 0, (speed, growth, regressed)
    assert payload["rule_f"]["failed"] == ["pytest-fast"], payload["rule_f"]  # (no runner speed excuses it)
    flagged = next(s for s in advisory["steps"] if s["name"] == "pytest-fast")
    assert flagged["advisory_verdict"] == "slow", flagged


def test_an_enforced_step_s_overrun_is_excused_only_on_a_runner_slow_enough_to_explain_it(
        monkeypatch: pytest.MonkeyPatch) -> None:
    params = _WIN["steps"]["verify-demo"]
    # what the slowest calibrated runner is expected to take (just over the fixed threshold, well within its allowance)
    on_slowest = round(float(params["base_ms"]) * SLOWEST ** float(params["slope"]) * 1.05)
    run = _run(SLOWEST, pytest_fast=_fast_tier_at(SLOWEST), verify_demo=on_slowest)
    code, payload, _advisory = _gate(monkeypatch, run)
    assert not _row(payload, "verify-demo")["ok"] and _row(payload, "verify-demo")["policy"] == "enforced"
    assert code == 0 and payload["rule_f"]["excused_by_advisory"] == ["verify-demo"], payload["rule_f"]
    run = _run(1.0, pytest_fast=_fast_tier_at(1.0), verify_demo=on_slowest)  # the same time on a median runner
    code, payload, _advisory = _gate(monkeypatch, run)
    assert code != 0 and payload["rule_f"]["failed"] == ["verify-demo"], payload["rule_f"]


# Every Windows verify job logged since #422 F13-D: (pytest-fast ms, the leave-one-out runner speed its log printed for
# pytest-fast). The logs print only six steps, so each replay sets every reference step at that (2-decimal) speed: the
# gate's speed estimate is then the logged one, through the same function. The four timing-only failures of Dec 2026
# are unchanged code that passed on a rerun (50501785342 is #948's own head, not rerun); 43367798102 is the F13-D
# regression. Logs: Mesh-render-evidence/td/td3/windows_ceiling.
REAL_RUNS = {
    "43367798102 F13-D regression": (213_970, 1.28), "43298153060 its PR run": (181_340, 1.27),
    "50417625651 a1 timing-only": (201_390, 1.46), "50449907047 a1 timing-only": (203_260, 1.41),
    "50500318656 a1 timing-only": (204_840, 1.47), "50501785342 a1 timing-only": (222_240, 1.51),
    "50417625651 a2": (133_280, 0.83), "50449907047 a2": (184_660, 1.34), "50500318656 a2": (127_980, 0.74),
    "49405221760": (169_820, 1.31), "49514569463": (114_100, 0.73), "49571995606": (177_530, 1.10),
    "49640308458": (156_230, 1.05), "49780544634": (163_170, 1.10), "49817374807": (123_100, 0.80),
    "49873163796": (190_670, 1.21), "49885007383": (145_350, 0.82), "49919668655": (159_950, 1.06),
    "49952088090": (146_030, 1.00), "50061961290": (149_970, 1.03), "50091344367": (114_450, 0.72),
    "50142671165": (190_970, 1.44), "50185241350": (150_800, 0.76), "50239402111": (193_150, 1.39),
    "50387026923": (144_900, 0.97), "50407072606": (163_800, 1.07), "50444251359": (187_550, 1.25),
    "50489200607": (160_560, 1.02), "50492599298": (157_480, 1.14), "50494363956": (132_110, 0.87),
    "50509416976 (#948)": (157_150, 1.10),
    # this PR's own first CI (base fast tier): about F13-D's size at speed 1.0, so not excused either
    "50512891619 timing-only, not excused": (232_790, 1.42),
}


def _fixed_ceiling_budget(tmp_path: Path) -> Path:
    """The committed budgets as they were before the 2026-12-19 decision: Windows on raw time."""
    budget = json.loads(_BUDGET.read_text(encoding="utf-8"))
    del budget["ceiling_speed_caps"]["windows"]
    path = tmp_path / "verify_step_budget.json"
    path.write_text(json.dumps(budget), encoding="utf-8")
    return path


@pytest.mark.parametrize("run", REAL_RUNS)
def test_every_logged_windows_run_gets_its_verdict_and_only_the_f13d_regression_fails(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path, run: str) -> None:
    wall_ms, speed = REAL_RUNS[run]
    old_code, old, _advisory = _gate(monkeypatch, _run(speed, pytest_fast=wall_ms), _fixed_ceiling_budget(tmp_path))
    assert (old_code != 0) == (wall_ms > 201_003) == ("F13-D" in run or "timing-only" in run), old["offenders"]
    code, payload, _advisory = _gate(monkeypatch, _run(speed, pytest_fast=wall_ms))
    row = _row(payload, "pytest-fast")
    assert row["ceiling_ms"] == 201_003  # the ceiling value itself is unchanged
    fails = "F13-D" in run or "not excused" in run
    assert (code != 0, row["gate_ok"]) == (fails, not fails), row
    assert row["ceiling_speed"]["stretch"] == pytest.approx((min(max(speed, 1.302), 1.5) / 1.302) ** 0.797, abs=2e-4)


def test_the_windows_adjustment_is_pinned() -> None:
    budget = json.loads(_BUDGET.read_text(encoding="utf-8"))
    assert budget["ceiling_speed_caps"]["windows"] == {"cap": 1.5, "from": {"pytest-fast": {"slope": 0.797, "speed": SLOWEST}}}
    assert round(float(_WIN["steps"]["pytest-fast"]["slope"]), 3) == 0.797  # the model's own slope for pytest-fast


def test_only_pytest_fast_is_speed_adjusted_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    # exception-policy-scan (ceiling 6.91 s) at 7.5 s on a 1.5 runner: raw time, over its ceiling, a failure
    code, payload, _advisory = _gate(monkeypatch, _run(1.5, pytest_fast=_fast_tier_at(1.5), exception_policy_scan=7500))
    scan = _row(payload, "exception-policy-scan")
    assert (code != 0, scan["ceiling_ms"], scan["ceiling_speed"], scan["gate_ok"]) == (True, 6911, None, False), scan
    assert payload["rule_f"]["failed"] == ["exception-policy-scan"], payload["rule_f"]  # (enforced steps: excused)
    assert _row(payload, "pytest-fast")["ceiling_speed"]["stretch"] > 1.0


def test_the_f13d_fast_tier_is_caught_on_the_same_runner_speeds_as_before_however_slow_the_runner(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # 43367798102's fast tier at speed 1.0 (213.97 s at 1.28, by the model's slope), on runners from 0.6 to 2.5.
    f13d_at_median = 213_970 / 1.28 ** float(_WIN["steps"]["pytest-fast"]["slope"])
    old_budget = _fixed_ceiling_budget(tmp_path)
    caught_before, caught_now = [], []
    for speed in [s / 100 for s in range(60, 251, 2)] + [1.302, 1.5]:
        run = _run(speed, pytest_fast=_fast_tier_at(speed, f13d_at_median))
        caught_before.append(_gate(monkeypatch, run, old_budget)[0] != 0)
        code, payload, _advisory = _gate(monkeypatch, run)
        caught_now.append(code != 0)
        row = _row(payload, "pytest-fast")
        if speed >= 1.302:  # where the ceiling stretches (and beyond the cap): 7.9% over it, flat
            assert row["ceiling_speed"]["normalised_ms"] >= 1.078 * row["ceiling_ms"], (speed, row)
    assert caught_now == caught_before and caught_now[-2:] == [True, True]
    assert sum(caught_now) == 68, sum(caught_now)  # from 1.20 (of 0.60, 0.62, ...) to 2.50, and 1.302 and 1.5
