"""TD4 Q10: the slowest-tick and p95 budgets judge processor time; ticks that only waited pass them, still reported."""

from __future__ import annotations

import gc
import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

import pytest

import mesh_cli
from mesh_cli import episode as episode_module
from mesh_cli import replays as replays_module
from tooling import campaign_replay

LIMIT_MS = 250.0
P95_LIMIT_MS = 200.0
PLANT_S = 0.3  # over the limit, whichever clock measures it
PLANTED_TICK = 4
EP05_TICKS = 18


def _repo_case(case_id: str) -> dict[str, Any]:
    cases = json.loads(Path("replays/suite.json").read_text(encoding="utf-8"))
    return next(case for case in cases if case["id"] == case_id)


def _run(tmp_path: Path, case: dict[str, Any], *args: str) -> tuple[int, dict[str, Any]]:
    suite = tmp_path / "suite.json"
    suite.write_text(json.dumps([case]), encoding="utf-8")
    code = mesh_cli.main(["replays", "run", "--suite", str(suite), "--out-dir", str(tmp_path / "out"), "--quiet", *args])
    return code, json.loads((tmp_path / "out" / case["id"] / "performance.json").read_text(encoding="utf-8"))


def _step_names(case: dict[str, Any]) -> list[str]:
    """What the campaign's script calls each load and step, in order: its tick numbers."""
    script = json.loads(Path(case["script"]).read_text(encoding="utf-8"))
    return [step for scene in script["scenes"] for step in (f"load {scene['scene_id']}", *(s["action"] for s in scene["steps"]))]


def _busy(seconds: float = PLANT_S) -> None:
    end = time.thread_time() + seconds
    while time.thread_time() < end:
        pass


def _busy_in_a_thread_the_tick_waits_for() -> None:
    worker = threading.Thread(target=_busy)
    worker.start()
    worker.join()


def _plant(monkeypatch: pytest.MonkeyPatch, work: Callable[[], None], every_run_at: tuple[int, ...] = ()) -> None:
    """Run ``work`` inside one tick of the first (judged) execution, or in these ticks of every execution of ep05."""
    real, calls = episode_module._advance, {"n": 0}

    def advance(ctx: Any, dt: float) -> Any:
        if calls["n"] % EP05_TICKS in every_run_at if every_run_at else calls["n"] == PLANTED_TICK:
            work()
        calls["n"] += 1
        return real(ctx, dt)

    monkeypatch.setattr(episode_module, "_advance", advance)


def _plant_in_steps(monkeypatch: pytest.MonkeyPatch, work: Callable[[], None], steps: tuple[int, ...], runs: int) -> None:
    """Run ``work`` inside these scripted steps (tick numbers) of campaign02's first ``runs`` runs."""
    real, seen = campaign_replay._execute_step, []

    def execute(step: Any, game: Any, result: Any) -> None:
        if result not in seen:
            seen.append(result)
        if len(result.ticks) in steps and len(seen) <= runs:
            work()
        real(step, game, result)

    monkeypatch.setattr(campaign_replay, "_execute_step", execute)


def _record_ticks(monkeypatch: pytest.MonkeyPatch) -> list[list[dict[str, Any]]]:
    """Every tick of every execution, filled in by the run. The reports keep 3 per execution, and which 3 depends on the
    machine: a save that stalls on a slow runner pushes a planted tick out (run 51552467957)."""
    real, record = episode_module.pooled_timing_summary, []

    def pooled(tick_lists: Any, *, tick_details: Any, **kwargs: Any) -> Any:
        record[:] = tick_details
        return real(tick_lists, tick_details=tick_details, **kwargs)

    monkeypatch.setattr(episode_module, "pooled_timing_summary", pooled)
    return record


def _check_ticks_judged_in_cpu_time(perf: dict[str, Any], ticks: list[list[dict[str, Any]]]) -> None:
    """The tick limits judged this run's own CPU times, and the reports name exactly the ticks they should, whatever else
    was slow on this machine."""
    budget, limits = perf["budget"], perf["budget"]["limits"]
    assert budget["enforced"] is True
    slowest = [(n, t) for n, run in enumerate(ticks, start=1) for t in sorted(run, key=lambda t: (-t["ms"], t["tick"]))[:3]]
    busiest = [(1, t) for t in sorted(ticks[0], key=lambda t: (-t["cpu_ms"], t["tick"]))[:3]]
    cpu = sorted(t["cpu_ms"] for run in ticks for t in run)
    p95 = cpu[math.ceil(0.95 * len(cpu)) - 1]
    expected = {}
    for metric, value, shown in (("tick_cpu_ms_p95", p95, slowest), ("tick_cpu_ms_max", busiest[0][1]["cpu_ms"], busiest)):
        limit = limits[f"max_{metric}"]
        if value > limit:
            expected[metric] = (value, [(n, t["tick"]) for n, t in shown if t["cpu_ms"] > limit])
    assert {v["metric"]: (v["observed"], [(t["execution"], t["tick"]) for t in v["ticks_over_threshold"]])
            for v in budget["violations"] if v["metric"] != "total_ms"} == expected
    limit = min(limits["max_tick_cpu_ms_p95"], limits["max_tick_cpu_ms_max"])
    assert [(t["execution"], t["tick"]) for t in budget["slow_on_clock"]] == [(n, t["tick"]) for n, t in slowest if t["ms"] > limit]


def _heap_frozen(monkeypatch: pytest.MonkeyPatch) -> Callable[[], bool]:
    """Says whether the heap is frozen now. ``gc.get_freeze_count()`` walks every frozen object (0.6 s a call late in a CI
    shard, where asking at each of 110 steps took 70 s), and only ``gc.freeze`` and ``gc.unfreeze`` can change the
    answer: it is counted for real once after each of those, and at the first question. A call through a name imported
    from ``gc`` earlier isn't seen here, so a caller also counts for real after each run."""
    known: list[bool] = []

    def counted_again(real: Callable[[], None]) -> Callable[[], None]:
        def call() -> None:
            real()
            known.clear()

        return call

    for name in ("freeze", "unfreeze"):
        monkeypatch.setattr(gc, name, counted_again(getattr(gc, name)))

    def frozen() -> bool:
        if not known:
            known.append(gc.get_freeze_count() > 0)
        return known[0]

    return frozen


def _check_waited(tick: dict[str, Any], seconds: float) -> None:
    """The planted wait is in the tick's clock time and not in its CPU time."""
    assert tick["ms"] >= seconds * 1000.0 - 10.0 and tick["ms"] - tick["cpu_ms"] > seconds * 500.0, tick


@pytest.mark.integration
@pytest.mark.parametrize("work", [_busy, _busy_in_a_thread_the_tick_waits_for])
def test_one_tick_of_slow_code_fails_ep05s_own_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, work: Callable[[], None]
) -> None:
    _plant(monkeypatch, work)
    ticks = _record_ticks(monkeypatch)
    code, perf = _run(tmp_path, _repo_case("ep05"))
    assert code == 1, perf["budget"]
    violation = next(v for v in perf["budget"]["violations"] if v["metric"] == "tick_cpu_ms_max")
    assert violation["threshold"] == LIMIT_MS < violation["observed"]
    assert ticks[0][PLANTED_TICK]["cpu_ms"] > LIMIT_MS
    _check_ticks_judged_in_cpu_time(perf, ticks)  # (one busy tick of 54 is not the p95's business)


@pytest.mark.integration
def test_one_tick_that_only_waited_passes_the_slowest_tick_limit_and_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _plant(monkeypatch, lambda: time.sleep(PLANT_S))
    ticks = _record_ticks(monkeypatch)
    _, perf = _run(tmp_path, _repo_case("ep05"))
    assert perf["performance"]["tick_ms_max"] > LIMIT_MS
    _check_waited(ticks[0][PLANTED_TICK], PLANT_S)
    _check_ticks_judged_in_cpu_time(perf, ticks)
    report = (tmp_path / "out" / "suite_report.txt").read_text(encoding="utf-8")
    assert perf["budget"]["slow_on_clock"]
    for stall in perf["budget"]["slow_on_clock"]:
        assert (f"slow on the clock (report only): execution {stall['execution']} tick {stall['tick']}: {stall['ms']} ms, "
                f"{stall['cpu_ms']} ms of it CPU") in report


@pytest.mark.integration
def test_slow_code_in_the_same_tick_of_every_run_fails_ep05s_p95(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _plant(monkeypatch, lambda: _busy(0.21), every_run_at=(PLANTED_TICK,))  # 3 of 54 samples: more than p95 ignores
    ticks = _record_ticks(monkeypatch)
    code, perf = _run(tmp_path, _repo_case("ep05"))
    assert code == 1, perf["budget"]
    violation = next(v for v in perf["budget"]["violations"] if v["metric"] == "tick_cpu_ms_p95")
    assert violation["threshold"] == P95_LIMIT_MS < violation["observed"]
    assert [run[PLANTED_TICK]["cpu_ms"] > P95_LIMIT_MS for run in ticks] == [True] * 3
    _check_ticks_judged_in_cpu_time(perf, ticks)


@pytest.mark.integration
def test_waits_in_two_ticks_of_every_run_pass_both_cpu_limits_and_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The owner's ruling, and its price: repeated waits this long are caught only by the total."""
    _plant(monkeypatch, lambda: time.sleep(0.21), every_run_at=(PLANTED_TICK, 10))
    ticks = _record_ticks(monkeypatch)
    _, perf = _run(tmp_path, _repo_case("ep05"))
    assert perf["performance"]["tick_ms_p95"] > P95_LIMIT_MS and perf["performance"]["tick_cpu_ms_p95"] > 0.0
    assert len(ticks) == 3
    for run in ticks:
        for planted in (PLANTED_TICK, 10):
            _check_waited(run[planted], 0.21)
    _check_ticks_judged_in_cpu_time(perf, ticks)


@pytest.mark.integration
def test_a_long_wait_still_fails_ep05s_total(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    case = _repo_case("ep05")
    _plant(monkeypatch, lambda: time.sleep(case["budgets"]["max_total_ms"] / 1000.0 + 0.05))
    code, perf = _run(tmp_path, case)
    assert code == 1 and "total_ms" in [v["metric"] for v in perf["budget"]["violations"]], perf["budget"]


@pytest.mark.integration
@pytest.mark.parametrize("case_id", ["ep05", "campaign02"])
def test_every_save_records_how_long_it_held_the_game_and_its_flushes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case_id: str
) -> None:
    case = _repo_case(case_id)
    if case_id == "ep05":
        script = json.loads(Path(case["script"]).read_text(encoding="utf-8"))
        ticks, runs = [a["t"] for a in script["actions"] if a["type"] == "save"], 3
    else:
        ticks, runs = [n for n, step in enumerate(_step_names(case)) if step == "save_restore_boundary"], 2
    real = os.fsync

    def slow_disk(fd: int) -> None:
        time.sleep(0.1)
        real(fd)

    monkeypatch.setattr(os, "fsync", slow_disk)
    _, perf = _run(tmp_path, case)
    assert os.fsync is slow_disk  # the recorder put back what it wrapped
    saves = perf["performance"]["saves"]
    assert ticks and [(s["execution"], s["tick"]) for s in saves] == [(n, t) for n in range(1, runs + 1) for t in ticks]
    for save in saves:
        assert save["flushes"] >= 1 and save["flush_ms"] >= 95.0 * save["flushes"]
        assert save["ms"] >= save["flush_ms"] and save["wait_ms"] >= 95.0 * save["flushes"] - 40.0  # (Windows' CPU steps)
        assert save["wait_ms"] == pytest.approx(save["ms"] - save["cpu_ms"], abs=0.002)


@pytest.mark.integration
def test_campaign_timings_are_real_and_judged(tmp_path: Path) -> None:
    tiny = {"max_total_ms": 0.001, "max_tick_cpu_ms_p95": 0.001, "max_tick_cpu_ms_max": 0.001}
    code, perf = _run(tmp_path, {**_repo_case("campaign02"), "budgets": tiny})
    assert code == 1, perf["budget"]
    measured = perf["performance"]
    assert measured["total_ms"] == pytest.approx(sum(measured["tick_ms_list"]), abs=0.01)
    assert 0.001 < measured["tick_ms_p95"] <= measured["pooled"]["tick_ms_max"]
    assert 0.0 < measured["tick_cpu_ms_p95"] == measured["pooled"]["tick_cpu_ms_p95"]
    assert measured["tick_cpu_ms_max"] > 0.001 and measured["tick_ms_max"] == max(measured["tick_ms_list"])
    assert (perf["budget"]["enforced"], perf["budget"]["limits"]) == (True, tiny)
    assert [v["metric"] for v in perf["budget"]["violations"]] == ["total_ms", "tick_cpu_ms_p95", "tick_cpu_ms_max"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("metric", "limit", "work", "steps", "runs"),
    [
        # 3 emits of each run: 6 of 110 samples, one more than the p95 ignores
        ("tick_cpu_ms_p95", 100.0, lambda: _busy(0.15), (1, 15, 37), 2),
        ("tick_cpu_ms_max", 250.0, _busy, (15,), 1),
        ("total_ms", 3000.0, lambda: time.sleep(3.05), (15,), 1),
    ],
)
def test_a_campaign_over_one_of_its_own_limits_fails_and_says_which(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    metric: str, limit: float, work: Callable[[], None], steps: tuple[int, ...], runs: int,
) -> None:
    _plant_in_steps(monkeypatch, work, steps, runs)
    ticks = _record_ticks(monkeypatch)
    case = _repo_case("campaign02")
    code, perf = _run(tmp_path, case)
    assert code == 1, perf["budget"]
    violation = next(v for v in perf["budget"]["violations"] if v["metric"] == metric)
    assert violation["threshold"] == limit < violation["observed"]
    printed = capsys.readouterr().out  # (what CI's log shows: the job runs with --quiet)
    assert "- campaign02 [campaign]: FAILED (budget exceeded)" in printed
    assert f"* budget {metric}: threshold={limit} observed={violation['observed']}" in printed
    if metric != "total_ms":
        assert all(run[step]["cpu_ms"] > limit for run in ticks[:runs] for step in steps)
    _check_ticks_judged_in_cpu_time(perf, ticks)
    names = _step_names(case)  # (from the script: the record's names come from where the printed ones do)
    assert [[tick["step"] for tick in run] for run in ticks] == [names] * 2
    for tick in violation.get("ticks_over_threshold", []):
        assert f"execution {tick['execution']} tick {tick['tick']} ({names[tick['tick']]}): {tick['ms']} ms (cpu {tick['cpu_ms']} ms)" in printed


@pytest.mark.integration
@pytest.mark.parametrize("slower", [(), (12, 34)])  # (12, 34: the saves, which outlasted the planted waits on a CI runner)
def test_campaign_steps_that_only_waited_break_no_step_limit_and_are_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, slower: tuple[int, ...]
) -> None:
    steps = (1, 15, 37)
    _plant_in_steps(monkeypatch, lambda: time.sleep(0.3), steps, runs=2)
    _plant_in_steps(monkeypatch, lambda: time.sleep(0.6), slower, runs=2)
    ticks = _record_ticks(monkeypatch)
    _, perf = _run(tmp_path, _repo_case("campaign02"))
    assert perf["performance"]["tick_ms_p95"] > 100.0 and perf["performance"]["tick_ms_max"] > 250.0
    assert len(ticks) == 2
    for run in ticks:
        for step in steps:
            _check_waited(run[step], 0.3)
    _check_ticks_judged_in_cpu_time(perf, ticks)
    assert len(perf["budget"]["slow_on_clock"]) == 6  # (3 of each run's steps waited longer than the 100 ms limit)


@pytest.mark.integration
def test_every_campaign_load_and_step_is_a_tick_and_a_wait_in_one_is_clock_not_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The campaign limits judge these numbers: nothing scripted goes untimed, and CPU isn't the clock."""
    case = _repo_case("campaign02")
    script = json.loads(Path(case["script"]).read_text(encoding="utf-8"))
    kinds = [kind for scene in script["scenes"] for kind in ("load", *("step" for _ in scene.get("steps", [])))]
    load = kinds.index("load", 1)  # the second room, and the step after it
    assert kinds[load + 1] == "step"
    calls, frozen = {"n": 0}, []
    heap_frozen = _heap_frozen(monkeypatch)

    def waiting(real: Callable[..., None]) -> Callable[..., None]:
        def wait(*args: Any) -> None:
            if calls["n"] in (load, load + 1):  # (counts on through both runs: only the first is planted)
                time.sleep(0.5)
            calls["n"] += 1
            frozen.append(heap_frozen())
            real(*args)

        return wait

    real_run, frozen_after = campaign_replay.run_campaign_replay, []

    def run_then_count(*args: Any) -> Any:
        result = real_run(*args)
        frozen_after.append(gc.get_freeze_count() > 0)
        return result

    monkeypatch.setattr(campaign_replay, "run_campaign_replay", run_then_count)
    ticks = _record_ticks(monkeypatch)
    monkeypatch.setattr(campaign_replay._Game, "load_scene", waiting(campaign_replay._Game.load_scene))
    monkeypatch.setattr(campaign_replay, "_execute_step", waiting(campaign_replay._execute_step))
    code, perf = _run(tmp_path, case, "--budgets-only-on", "none")
    assert code == 0
    measured = perf["performance"]
    assert measured["tick_ms_count"] == len(measured["tick_ms_list"]) == len(kinds)
    assert measured["pooled"]["samples_per_execution"] == [len(kinds)] * 2 and calls["n"] == 2 * len(kinds)
    assert measured["tick_ms_list"] == [tick["ms"] for tick in ticks[0]]
    assert measured["pooled"]["slowest_ticks_per_execution"][0] == sorted(ticks[0], key=lambda t: (-t["ms"], t["tick"]))[:3]
    for planted in (load, load + 1):
        assert ticks[0][planted]["ms"] >= 490.0 and ticks[0][planted]["ms"] - ticks[0][planted]["cpu_ms"] > 250.0
    # the host's old heap stays out of the timed runs, as for the episodes (counted for real after both)
    assert all(frozen) and frozen_after == [True, True]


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
        ({"tick_ms_max": 900.0, "tick_ms_p95": 900.0}, []),
        ({"tick_cpu_ms_max": LIMIT_MS + 0.1}, ["tick_cpu_ms_max"]),
        ({"tick_cpu_ms_max": None}, ["tick_cpu_ms_max"]),  # not measured: never a pass
        ({"tick_cpu_ms_p95": P95_LIMIT_MS + 0.1}, ["tick_cpu_ms_p95"]),
        ({"tick_cpu_ms_p95": None}, ["tick_cpu_ms_p95"]),
        ({"total_ms": 3000.1}, ["total_ms"]),
    ],
)
def test_ep05s_limits_judge_cpu_for_the_ticks_and_the_clock_for_the_total(
    change: dict[str, float | None], violated: list[str]
) -> None:
    performance = {"total_ms": 3000.0, "tick_ms_p95": 199.0, "tick_ms_max": 249.0,
                   "tick_cpu_ms_p95": P95_LIMIT_MS, "tick_cpu_ms_max": LIMIT_MS, **change}
    budgets = replays_module._parse_case_budgets(_repo_case("ep05")["budgets"], index=0)
    result = replays_module._evaluate_case_budget(budgets=budgets, performance=performance, enforce_budgets=True)
    assert [v["metric"] for v in result["violations"]] == violated


@pytest.mark.fast
@pytest.mark.parametrize(
    ("change", "violated"),
    [
        ({}, []),
        ({"tick_ms_max": 900.0, "tick_ms_p95": 900.0}, []),
        ({"tick_cpu_ms_p95": 100.1}, ["tick_cpu_ms_p95"]),
        ({"tick_cpu_ms_max": 250.1}, ["tick_cpu_ms_max"]),
        ({"total_ms": 3000.1}, ["total_ms"]),
    ],
)
def test_every_campaign_passes_at_its_limits_and_fails_over_one(change: dict[str, float], violated: list[str]) -> None:
    performance = {"total_ms": 3000.0, "tick_ms_p95": 99.0, "tick_ms_max": 249.0,
                   "tick_cpu_ms_p95": 100.0, "tick_cpu_ms_max": 250.0, **change}
    cases = json.loads(Path("replays/suite.json").read_text(encoding="utf-8"))
    campaigns = [case for case in cases if case.get("mode") == "campaign"]
    assert len(campaigns) == 7
    for case in campaigns:
        budgets = replays_module._parse_case_budgets(case["budgets"], index=0)
        result = replays_module._evaluate_case_budget(budgets=budgets, performance=performance, enforce_budgets=True)
        assert [v["metric"] for v in result["violations"]] == violated, case["id"]


@pytest.mark.fast
def test_every_suite_case_names_the_cpu_limits() -> None:
    cases = json.loads(Path("replays/suite.json").read_text(encoding="utf-8"))
    assert {tuple(sorted(case["budgets"])) for case in cases} == {
        ("max_tick_cpu_ms_max", "max_tick_cpu_ms_p95", "max_total_ms")
    }
    episodes = [case["budgets"] for case in cases if case.get("mode") != "campaign"]
    assert {(b["max_tick_cpu_ms_p95"], b["max_tick_cpu_ms_max"]) for b in episodes} == {(P95_LIMIT_MS, LIMIT_MS)}
