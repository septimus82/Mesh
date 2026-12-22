"""TD4 Q10: the slowest-tick budget judges processor time; a tick that only waited passes it and is still reported."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

import pytest

import mesh_cli
from mesh_cli import episode as episode_module
from mesh_cli import replays as replays_module

LIMIT_MS = 250.0
PLANT_S = 0.3  # over the limit, whichever clock measures it
PLANTED_TICK = 4


def _repo_case(case_id: str) -> dict[str, Any]:
    cases = json.loads(Path("replays/suite.json").read_text(encoding="utf-8"))
    return next(case for case in cases if case["id"] == case_id)


def _run(tmp_path: Path, case: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps([case]), encoding="utf-8")
    code = mesh_cli.main(["replays", "run", "--suite", str(suite), "--out-dir", str(tmp_path / "out"), "--quiet"])
    return code, json.loads((tmp_path / "out" / case["id"] / "performance.json").read_text(encoding="utf-8"))


def _busy() -> None:
    end = time.thread_time() + PLANT_S
    while time.thread_time() < end:
        pass


def _busy_in_a_thread_the_tick_waits_for() -> None:
    worker = threading.Thread(target=_busy)
    worker.start()
    worker.join()


def _plant(monkeypatch: pytest.MonkeyPatch, work: Callable[[], None]) -> None:
    """Run ``work`` inside one tick of the first (judged) execution."""
    real, calls = episode_module._advance, {"n": 0}

    def advance(ctx: Any, dt: float) -> Any:
        if calls["n"] == PLANTED_TICK:
            work()
        calls["n"] += 1
        return real(ctx, dt)

    monkeypatch.setattr(episode_module, "_advance", advance)


@pytest.mark.integration
@pytest.mark.parametrize("work", [_busy, _busy_in_a_thread_the_tick_waits_for])
def test_one_tick_of_slow_code_fails_ep05s_own_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, work: Callable[[], None]
) -> None:
    _plant(monkeypatch, work)
    code, perf = _run(tmp_path, _repo_case("ep05"))
    assert code == 1, perf["budget"]
    violation = next(v for v in perf["budget"]["violations"] if v["metric"] == "tick_cpu_ms_max")
    assert violation["threshold"] == LIMIT_MS < violation["observed"]
    assert [(t["execution"], t["tick"]) for t in violation["ticks_over_threshold"]] == [(1, PLANTED_TICK)]


@pytest.mark.integration
def test_one_tick_that_only_waited_passes_ep05s_own_budget_and_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _plant(monkeypatch, lambda: time.sleep(PLANT_S))
    code, perf = _run(tmp_path, _repo_case("ep05"))
    assert code == 0 and perf["budget"]["ok"] is True, perf["budget"]
    assert perf["performance"]["tick_ms_max"] > LIMIT_MS
    stall = next(t for t in perf["budget"]["slow_on_clock"] if (t["execution"], t["tick"]) == (1, PLANTED_TICK))
    assert stall["ms"] > LIMIT_MS > stall["cpu_ms"]
    report = (tmp_path / "out" / "suite_report.txt").read_text(encoding="utf-8")
    assert f"slow on the clock (report only): execution 1 tick {PLANTED_TICK}: {stall['ms']} ms" in report


@pytest.mark.integration
def test_campaign_timings_are_real_and_cannot_fail_the_run(tmp_path: Path) -> None:
    tiny = {"max_total_ms": 0.001, "max_tick_ms_p95": 0.001, "max_tick_cpu_ms_max": 0.001}
    code, perf = _run(tmp_path, {**_repo_case("campaign02"), "budgets": tiny})
    assert code == 0, perf["budget"]
    measured = perf["performance"]
    assert measured["total_ms"] == pytest.approx(sum(measured["tick_ms_list"]), abs=0.01)
    assert 0.001 < measured["tick_ms_p95"] <= measured["pooled"]["tick_ms_max"]
    assert measured["tick_cpu_ms_max"] > 0.001 and measured["tick_ms_max"] == max(measured["tick_ms_list"])
    assert (perf["budget"]["enforced"], perf["budget"]["limits"]) == (False, tiny)
    report = (tmp_path / "out" / "suite_report.txt").read_text(encoding="utf-8")
    assert "budget: SKIPPED (not enforced: campaign timings are report only" in report


@pytest.mark.fast
def test_the_busiest_tick_is_judged_not_the_slowest_on_the_clock() -> None:
    ticks = [{"tick": 0, "ms": 335.0, "cpu_ms": 25.6}, {"tick": 1, "ms": 120.0, "cpu_ms": 110.0}]
    timing = episode_module.tick_cpu_timing(ticks)
    assert timing["tick_cpu_ms_max"] == 110.0 and timing["busiest_ticks"][0]["tick"] == 1


@pytest.mark.fast
@pytest.mark.parametrize(
    ("change", "violated"),
    [
        ({}, []),
        ({"tick_ms_max": 900.0}, []),
        ({"tick_cpu_ms_max": LIMIT_MS + 0.1}, ["tick_cpu_ms_max"]),
        ({"tick_cpu_ms_max": None}, ["tick_cpu_ms_max"]),  # not measured: never a pass
        ({"tick_ms_p95": 200.1}, ["tick_ms_p95"]),  # many smaller slowdowns: still on the clock
        ({"total_ms": 3000.1}, ["total_ms"]),
    ],
)
def test_ep05s_limits_judge_cpu_for_the_slowest_tick_and_the_clock_for_the_rest(
    change: dict[str, float | None], violated: list[str]
) -> None:
    performance = {"total_ms": 3000.0, "tick_ms_p95": 200.0, "tick_ms_max": 249.0, "tick_cpu_ms_max": LIMIT_MS, **change}
    budgets = replays_module._parse_case_budgets(_repo_case("ep05")["budgets"], index=0)
    result = replays_module._evaluate_case_budget(budgets=budgets, performance=performance, enforce_budgets=True)
    assert [v["metric"] for v in result["violations"]] == violated


@pytest.mark.fast
def test_every_suite_case_names_the_cpu_limit() -> None:
    cases = json.loads(Path("replays/suite.json").read_text(encoding="utf-8"))
    assert {tuple(sorted(case["budgets"])) for case in cases} == {
        ("max_tick_cpu_ms_max", "max_tick_ms_p95", "max_total_ms")
    }
    assert {c["budgets"]["max_tick_cpu_ms_max"] for c in cases if c.get("mode") != "campaign"} == {LIMIT_MS}
