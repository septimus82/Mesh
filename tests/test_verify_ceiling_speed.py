"""On the platforms verify_step_budget.json's ceiling_speed_caps lists (Linux), a report-only step's hard ceiling is
judged on speed-normalised time (owner decision on #923): 130 s means 130 s on a median (speed 1.0) runner. The speed
is the leave-one-out estimate without the judged step, from all but one of the reference steps, capped at the platform's
value; unlisted, or without an estimate, the fixed ceiling decides as before. Where the platform's entry is an object
(Windows pytest-fast, owner decision 2026-12-19; its real runs: tests/test_verify_windows_fast_tier_policy.py) a step it
lists stretches only beyond its from speed, by (speed / from) ** slope, and never tightens; a step it doesn't list
validly keeps the fixed ceiling. Enforced steps and the thresholds are untouched (tests/test_verify_timing_policy.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import mesh_cli.verify as verify_mod
from mesh_cli.verify_speed_advisory import MODEL_RELATIVE_PATH, load_speed_model

pytestmark = [pytest.mark.fast]

_REPO = Path(__file__).resolve().parents[1]
REFS = ("ref-a", "ref-b", "ref-c", "ref-d", "ref-e", "ref-f")
# pytest-fast: threshold max(63237 + 50, 63237 x 1.25) = 79046 ms, hard ceiling 79046 x 1.65 = 130425 ms.
CEILING_MS = 130425
CAP = 1.4
MODEL = {"min_reference_steps": 3, "platforms": {"linux": {"speed_reference_ms": {**{r: 1000 for r in REFS},
                                                                                  "pytest-fast": 60000}}}}


def _budget(tmp_path: Path, caps: dict[str, Any] | None = None) -> Path:
    path = tmp_path / "verify_step_budget.json"
    path.write_text(json.dumps({"schema_version": 2, "tolerance_ms": 50,
                                "budgets_ms": {"pytest-fast": 63237, "verify-demo": 10000},
                                "ratio_limits": {"pytest-fast": 1.25, "verify-demo": 1.25},
                                "report_only_ceiling_ratios": {"pytest-fast": 1.65},
                                "ceiling_speed_caps": {"linux": CAP} if caps is None else caps}), encoding="utf-8")
    return path


def _guard(monkeypatch: pytest.MonkeyPatch, budget: Path, ms: dict[str, int],
           model: dict[str, Any] | None = MODEL, platform: str = "linux") -> tuple[int, str, dict[str, Any]]:
    monkeypatch.setenv("MESH_VERIFY_STEP_BUDGET_NO_HISTORY", "1")
    monkeypatch.setattr(verify_mod, "_verify_step_budget_platform", lambda: platform)
    durations = {"schema_version": 1, "steps": [{"name": n, "ok": True, "ms": v} for n, v in ms.items()]}
    return verify_mod._evaluate_verify_step_budget_guard(step_durations_payload=durations, baseline_path=budget,
                                                         update_command="noop", artifacts_dir=None, speed_model=model)


def _run(speeds: tuple[float, ...], pytest_fast_ms: int) -> dict[str, int]:
    """A run whose reference steps took their reference time x the given speeds."""
    return {**{r: round(1000 * s) for r, s in zip(REFS, speeds)}, "pytest-fast": pytest_fast_ms, "verify-demo": 9000}


def _row(payload: dict[str, Any], name: str = "pytest-fast") -> dict[str, Any]:
    return next(r for r in payload["checked_steps"] if r["name"] == name)


def test_a_slow_runner_whose_other_steps_are_as_slow_passes_on_normalised_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # 107 s on a median runner, on a runner 1.3x slower in every step: 139.1 s raw, over the fixed 130.4 s ceiling.
    code, error, payload = _guard(monkeypatch, _budget(tmp_path), _run((1.3,) * 6, 139100))

    row = _row(payload)
    assert (code, error, payload["offenders"]) == (0, "", [])
    assert (row["ok"], row["gate_ok"], row["effective_ms"], row["ceiling_ms"]) == (False, True, 139100, CEILING_MS)
    assert row["ceiling_speed"] == {"measured": 1.3, "used": 1.3, "cap": CAP, "steps": list(REFS),
                                    "normalised_ms": 107000}
    assert [o["name"] for o in payload["report_only_over"]] == ["pytest-fast"]
    assert verify_mod._report_only_timing_lines(payload) == [
        "pytest-fast took 139.10 s, over its 79.05 s threshold: reported, not failed (report-only, #422 F13); it fails "
        "over 130.43 s at speed 1.0: 139100 ms / speed 1.3 (leave-one-out from ref-a, ref-b, ref-c, ref-d, ref-e, "
        "ref-f; cap 1.4) = 107000 ms normalised against the ceiling 130425 ms (1.0 = median runner: a slower runner "
        "gets more time, a faster one less)"]


def test_a_fast_tier_regression_on_a_normal_runner_fails_and_cannot_raise_its_own_allowance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The other steps put this runner at about 1.05 (the median of six speeds 0.8-1.3); pytest-fast alone took 140 s.
    # Counted in its own speed estimate, its time would move the median to 1.1 and normalise to 127.3 s: a pass.
    code, error, payload = _guard(monkeypatch, _budget(tmp_path), _run((0.8, 0.9, 1.0, 1.1, 1.2, 1.3), 140000))

    row = _row(payload)
    assert (code, row["gate_ok"]) == (2, False)
    assert "pytest-fast" not in row["ceiling_speed"]["steps"]
    assert (row["ceiling_speed"]["used"], row["ceiling_speed"]["normalised_ms"]) == (1.0488, 133486)
    assert payload["offenders"] == [{"name": "pytest-fast", "delta_ms": 140000 - 79046, "effective_ms": 140000,
                                     "over_ceiling": True}]
    assert ("ceiling_ms=130425 (report-only step over its hard ceiling: 140000 ms / speed 1.0488 (leave-one-out from "
            "ref-a, ref-b, ref-c, ref-d, ref-e, ref-f; cap 1.4) = 133486 ms normalised against the ceiling 130425 ms")\
        in error


def test_a_runner_slower_than_the_cap_gets_no_more_than_the_cap(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Every step twice as slow: uncapped, 214 s would normalise to 107 s; capped at 1.4 it is 152.9 s, over the ceiling.
    code, error, payload = _guard(monkeypatch, _budget(tmp_path), _run((2.0,) * 6, 214000))

    row = _row(payload)
    assert (code, row["gate_ok"]) == (2, False)
    assert row["ceiling_speed"] == {"measured": 2.0, "used": CAP, "cap": CAP, "steps": list(REFS), "normalised_ms": 152857}
    assert "214000 ms / speed 1.4, capped from 2.0 (leave-one-out" in error
    # Within the cap's allowance it passes: 182 s / 1.4 = 130 s.
    assert _guard(monkeypatch, _budget(tmp_path), _run((2.0,) * 6, 182000))[0] == 0


_LINUX = MODEL["platforms"]["linux"]


@pytest.mark.parametrize("model, speeds, caps", [
    (None, (1.3,) * 6, None),  # no model
    ({"platforms": {"windows": _LINUX}}, (1.3,) * 6, None),  # no model for this platform
    (MODEL, (1.3,) * 5, None),  # five of the six other reference steps measured: all but one of the seven are needed
    (MODEL, (1.3,) * 6, {}),  # the platform isn't in ceiling_speed_caps
    (MODEL, (1.3,) * 6, {"windows": 1.4}),
    (MODEL, (1.3,) * 6, {"linux": 0.9}),  # not a cap (under 1.0)
    # a malformed but parseable model: a reference time that isn't a positive number, platforms that aren't an object
    ({"platforms": {"linux": {"speed_reference_ms": {**_LINUX["speed_reference_ms"], "ref-a": "fast"}}}}, (1.3,) * 6, None),
    ({"platforms": {"linux": {"speed_reference_ms": {**_LINUX["speed_reference_ms"], "ref-a": 0}}}}, (1.3,) * 6, None),
    ({"platforms": {"linux": {"speed_reference_ms": ["ref-a"]}}}, (1.3,) * 6, None),
    ({"platforms": ["linux"]}, (1.3,) * 6, None),
])
def test_without_a_speed_estimate_the_fixed_ceiling_decides_as_before(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, model: dict[str, Any] | None, speeds: tuple[float, ...],
    caps: dict[str, float] | None,
) -> None:
    for pytest_fast_ms, expected_code in ((130425, 0), (130426, 2)):
        ms = {**{r: round(1000 * s) for r, s in zip(REFS, speeds)}, "pytest-fast": pytest_fast_ms, "verify-demo": 9000}
        code, error, payload = _guard(monkeypatch, _budget(tmp_path, caps), ms, model)
        assert (code, _row(payload)["ceiling_speed"]) == (expected_code, None)
    assert "130426 ms against the fixed ceiling 130425 ms (no runner-speed estimate)" in error


def test_a_fast_runner_is_judged_stricter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # 110 s is under the fixed ceiling, but on a runner 0.8x the median it is 137.5 s of median-runner time.
    code, error, payload = _guard(monkeypatch, _budget(tmp_path), _run((0.8,) * 6, 110000))

    assert (code, _row(payload)["ceiling_speed"]["normalised_ms"]) == (2, 137500)
    assert "110000 ms / speed 0.8 (leave-one-out" in error and "a faster one less" in error


def test_enforced_steps_and_thresholds_do_not_use_the_speed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # verify-demo is enforced: over its 12.75 s threshold (12.5 s + the no-history margin) it fails on any runner, and a slow one changes nothing.
    ms = {**_run((1.4,) * 6, 100000), "verify-demo": 13000}
    code, error, payload = _guard(monkeypatch, _budget(tmp_path), ms)

    demo, fast = _row(payload, "verify-demo"), _row(payload)
    assert (code, demo["ok"], demo["gate_ok"], demo["ceiling_speed"], demo["threshold_ms"]) == (2, False, False, None, 12750)
    assert (fast["ok"], fast["threshold_ms"], fast["delta_ms"]) == (False, 79046, 100000 - 79046)  # threshold: raw time
    assert [o["name"] for o in payload["offenders"]] == ["verify-demo"]


def test_an_unreadable_speed_model_leaves_the_fixed_ceilings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / MODEL_RELATIVE_PATH).parent.mkdir(parents=True)
    (tmp_path / MODEL_RELATIVE_PATH).write_text("{not json", encoding="utf-8")
    assert verify_mod._ceiling_speed_model(tmp_path) is None
    assert "runner-speed model unreadable, hard ceilings fixed" in capsys.readouterr().err
    assert verify_mod._ceiling_speed_model(_REPO) == load_speed_model(_REPO / MODEL_RELATIVE_PATH) is not None


# --- the committed budgets and model against real CI runs ------------------------------------------------------------
_BUDGET = _REPO / "tooling" / "metrics" / "verify_step_budget.json"
_MODEL = _REPO / MODEL_RELATIVE_PATH
# ubuntu verify jobs with their verify_step_durations.json (every reference step), and the leave-one-out speed the
# job's log printed for pytest-fast.
FULL_RUNS = {
    "49208188737 (3dda7524)": ({"encounter-audit": 222, "exception-policy-scan": 2979, "player-package-gate": 891,
                                "pytest-fast": 90754, "swallow-scan-gate": 2774, "verify-demo": 7380, "verify-strict": 357,
                                "web-smoke": 3048}, 0.85),
    "49248109163 attempt 2 (5673c507)": ({"encounter-audit": 359, "exception-policy-scan": 4232, "player-package-gate": 1297,
                                          "pytest-fast": 132676, "swallow-scan-gate": 4138, "verify-demo": 12211,
                                          "verify-strict": 586, "web-smoke": 4321}, 1.23),
}
# Jobs known only from their logs: the advisory table's six steps (not encounter-audit or verify-strict: five of the
# seven other reference steps, which read 1.31-1.40 where the job's own seven-step speed read 1.25-1.31) and the speed
# the log printed. The gate needs all but one, so it gives these no estimate and the fixed ceiling decides.
LOGGED_RUNS = {
    "49248109163 attempt 1 (5673c507)": ({"exception-policy-scan": 4690, "player-package-gate": 1310, "pytest-fast": 136550,
                                          "swallow-scan-gate": 4470, "verify-demo": 12640, "web-smoke": 4280}, 1.25),
    "49248109163 attempt 3 (5673c507)": ({"exception-policy-scan": 4380, "player-package-gate": 1330, "pytest-fast": 134570,
                                          "swallow-scan-gate": 4170, "verify-demo": 12450, "web-smoke": 4280}, 1.27),
    "49318434323 (#923, 67927d06)": ({"exception-policy-scan": 4820, "player-package-gate": 1380, "pytest-fast": 140330,
                                      "swallow-scan-gate": 4430, "verify-demo": 12980, "web-smoke": 4360}, 1.31),
}


@pytest.mark.parametrize("run", FULL_RUNS)
def test_the_runs_with_every_step_pass_at_about_107_s(monkeypatch: pytest.MonkeyPatch, run: str) -> None:
    ms, logged_speed = FULL_RUNS[run]
    code, _, payload = _guard(monkeypatch, _BUDGET, ms, load_speed_model(_MODEL))
    row = _row(payload)
    assert code == 0 and row["gate_ok"], payload["offenders"]
    assert abs(row["ceiling_speed"]["measured"] - logged_speed) < 0.005  # the speed the job itself printed
    assert 106000 <= row["ceiling_speed"]["normalised_ms"] <= 108000


@pytest.mark.parametrize("run", LOGGED_RUNS)
def test_a_partial_step_set_gets_the_fixed_ceiling(monkeypatch: pytest.MonkeyPatch, run: str) -> None:
    ms, logged_speed = LOGGED_RUNS[run]
    code, error, payload = _guard(monkeypatch, _BUDGET, ms, load_speed_model(_MODEL))
    assert (code, _row(payload)["ceiling_speed"]) == (2, None)
    assert "against the fixed ceiling 130425 ms (no runner-speed estimate)" in error
    # With every step (as the job had), the job's own seven-step speed puts it at about 107 s.
    assert 105000 <= ms["pytest-fast"] / logged_speed <= 110000


def test_windows_ceilings_stay_on_raw_time_within_the_calibrated_range(monkeypatch: pytest.MonkeyPatch) -> None:
    # A Windows run at 1.3 (under the 1.302 pytest-fast stretches from) with every reference step: the fixed ceiling.
    model = load_speed_model(_MODEL)
    assert model is not None
    ms = {name: round(int(v) * 1.3) for name, v in model["platforms"]["windows"]["speed_reference_ms"].items()}
    for pytest_fast_ms, expected_code in ((201003, 0), (201004, 2)):
        code, error, payload = _guard(monkeypatch, _BUDGET, {**ms, "pytest-fast": pytest_fast_ms}, model, platform="windows")
        assert (code, _row(payload)["ceiling_speed"]["stretch"], _row(payload)["ceiling_ms"]) == (expected_code, 1.0, 201003)
    assert "201004 ms / stretch 1.0 (speed 1.3, not over 1.302: no stretch; leave-one-out" in error
    assert json.loads(_BUDGET.read_text(encoding="utf-8"))["ceiling_speed_caps"] == {
        "linux": 1.4, "windows": {"cap": 1.5, "from": {"pytest-fast": {"slope": 0.797, "speed": 1.302}}}}


def _from(speed: object = 1.2, slope: object = 1.0, cap: object = CAP) -> dict[str, Any]:
    """A ceiling_speed_caps entry (on the synthetic budget's platform, linux) in the per-step form Windows uses."""
    return {"linux": {"cap": cap, "from": {"pytest-fast": {"speed": speed, "slope": slope}}}}


def test_with_a_from_speed_the_ceiling_stretches_only_beyond_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    budget = _budget(tmp_path, _from())
    # At 1.3 the stretch is 1.3 / 1.2 (slope 1): 141 s is 130.16 s against the 130.4 s ceiling, a pass; 141.3 s fails.
    code, error, payload = _guard(monkeypatch, budget, _run((1.3,) * 6, 141000))
    assert (code, _row(payload)["ceiling_speed"]) == (0, {"measured": 1.3, "used": 1.3, "cap": CAP, "steps": list(REFS),
                                                          "from": 1.2, "slope": 1.0, "stretch": 1.0833,
                                                          "normalised_ms": 130158})
    code, error, payload = _guard(monkeypatch, budget, _run((1.3,) * 6, 141300))
    assert code == 2
    assert ("141300 ms / stretch 1.0833 (speed 1.3 over 1.2, to the power 1.0; leave-one-out from ref-a, ref-b, ref-c,"
            " ref-d, ref-e, ref-f; cap 1.4) = 130435 ms against the ceiling 130425 ms (the fixed ceiling covers runners up"
            " to speed 1.2; a slower one gets more time by the model's slope, a faster one no less)") in error
    # Up to the from speed, and on a faster runner, the fixed ceiling exactly: no runner gets less than it.
    for speeds in ((1.2,) * 6, (1.1,) * 6, (0.7,) * 6):
        for pytest_fast_ms, expected_code in ((130425, 0), (130426, 2)):
            code, _, payload = _guard(monkeypatch, budget, _run(speeds, pytest_fast_ms))
            assert (code, _row(payload)["ceiling_speed"]["stretch"]) == (expected_code, 1.0), speeds
    # The cap bounds the stretch: at speed 2.0, 1.4 / 1.2 at most (152.17 s).
    code, _, payload = _guard(monkeypatch, budget, _run((2.0,) * 6, 152100))
    assert (code, _row(payload)["ceiling_speed"]["stretch"], _row(payload)["ceiling_speed"]["used"]) == (0, 1.1667, CAP)
    assert _guard(monkeypatch, budget, _run((2.0,) * 6, 152200))[0] == 2
    over = verify_mod._report_only_timing_lines(_guard(monkeypatch, budget, _run((1.3,) * 6, 141000))[2])
    assert "it fails over 130.43 s on a runner up to speed 1.2: 141000 ms / stretch 1.0833" in over[0], over
    # The slope: (1.3 / 1.2) ** 0.5 = 1.0408, so 141 s is 135.47 s, a failure.
    code, _, payload = _guard(monkeypatch, _budget(tmp_path, _from(slope=0.5)), _run((1.3,) * 6, 141000))
    assert (code, _row(payload)["ceiling_speed"]["stretch"], _row(payload)["ceiling_speed"]["normalised_ms"]) == (
        2, 1.0408, 135473)


@pytest.mark.parametrize("caps", [
    _from(speed=0.9), _from(speed=1.5), _from(speed=True), _from(speed="1.2"), _from(speed=None),  # not a from speed
    _from(slope=0), _from(slope=1.5), _from(slope="0.8"), _from(cap=0.9), _from(cap=None),  # no slope, no cap
    {"linux": {"cap": CAP, "from": {"verify-demo": {"speed": 1.2, "slope": 1.0}}}},  # pytest-fast not listed
    {"linux": {"cap": CAP, "from": ["pytest-fast"]}}, {"linux": {"cap": CAP}}, {"linux": {}},
])
def test_a_malformed_stretch_rule_fails_closed_to_the_fixed_ceiling(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                                    caps: dict[str, Any]) -> None:
    # Never the plain rule (139.1 s at 1.3 normalises to 107 s there, a pass): the fixed 130.4 s ceiling, a failure.
    code, error, payload = _guard(monkeypatch, _budget(tmp_path, caps), _run((1.3,) * 6, 139100))
    assert (code, _row(payload)["ceiling_speed"]) == (2, None)
    assert "139100 ms against the fixed ceiling 130425 ms (no runner-speed estimate)" in error


def test_a_25_percent_fast_tier_regression_on_a_median_runner_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    model = load_speed_model(_MODEL)
    assert model is not None
    reference = model["platforms"]["linux"]["speed_reference_ms"]
    ms = {name: int(v) for name, v in reference.items() if name != "pytest-fast"}  # every other step at speed 1.0
    code, error, payload = _guard(monkeypatch, _BUDGET, {**ms, "pytest-fast": round(107000 * 1.25)}, model)

    assert code == 2 and _row(payload)["ceiling_speed"]["used"] == 1.0
    assert "133750 ms / speed 1.0 (leave-one-out" in error
