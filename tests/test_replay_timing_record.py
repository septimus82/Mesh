"""TD4 P0a: the CI replay-timing record reads both sources the gates write, and writes nothing when there is none."""

from __future__ import annotations

import json
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

from tooling import replay_timing_record

pytestmark = pytest.mark.fast

PERF = {"id": "ep05", "performance": {"tick_cpu_ms_p95": 2.9, "tick_ms_p95": 3.1, "tick_cpu_ms_max": 256.2,
                                        "tick_ms_max": 312.4, "total_ms": 480.0, "saves": [
            {"execution": 1, "tick": 6, "slot": "a", "ms": 40.0, "cpu_ms": 24.0, "wait_ms": 16.0, "flush_ms": 15.0, "flushes": 2},
            {"execution": 3, "tick": 6, "slot": "a", "ms": 285.4, "cpu_ms": 23.7, "wait_ms": 261.7, "flush_ms": 260.1, "flushes": 2}]},
        "budget": {"ok": False, "enforced": True,
                   "slow_on_clock": [{"execution": 2, "tick": 4, "ms": 335.0, "cpu_ms": 25.6}],
                   "limits": {"max_tick_cpu_ms_p95": 200.0, "max_tick_cpu_ms_max": 250.0, "max_total_ms": 5000.0}}}


def test_performance_json_and_junit_property_give_the_same_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "suite" / "ep05").mkdir(parents=True)
    (tmp_path / "suite" / "ep05" / "performance.json").write_text(json.dumps(PERF), encoding="utf-8")
    prop = quoteattr(json.dumps(PERF))
    (tmp_path / "junit-1.xml").write_text(
        f'<testsuites><testsuite><properties><property name="other" value={quoteattr(json.dumps({**PERF, "id": "x"}))}/>'
        f'<property name="replay_timing" value={prop}/></properties></testsuite></testsuites>', encoding="utf-8")
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.chdir(tmp_path)
    assert replay_timing_record.main(["suite/*/performance.json", "junit-*.xml", "--out", "out/t.json"]) == 0
    cases = json.loads((tmp_path / "out" / "t.json").read_text(encoding="utf-8"))["cases"]
    assert [c["source"] for c in cases] == ["junit-1.xml", "performance.json"]
    for case in cases:
        assert {k: v for k, v in case.items() if k != "source"} == {
            "id": "ep05", "tick_cpu_ms_p95": 2.9, "max_tick_cpu_ms_p95": 200.0,
            "tick_ms_p95": 3.1, "max_tick_ms_p95": None, "tick_cpu_ms_max": 256.2, "max_tick_cpu_ms_max": 250.0,
            "tick_ms_max": 312.4, "max_tick_ms_max": None, "total_ms": 480.0, "max_total_ms": 5000.0,
            "budget_ok": False, "budget_enforced": True, "slow_on_clock": PERF["budget"]["slow_on_clock"],
            "saves": PERF["performance"]["saves"]}
    text = summary.read_text("utf-8")
    assert "| ep05 | junit-1.xml | 2.9 (200.0) | 3.1 | 256.2 (250.0) | 312.4 | 480.0 (5000.0) | False |" in text
    assert "ep05: execution 2 tick 4 was slow on the clock (report only): 335.0 ms, 25.6 ms of it CPU" in text
    assert "| ep05 | junit-1.xml | 2 | 6 (execution 3) | 285.4 | 23.7 | 261.7 | 260.1 (2) |" in text  # the longest wait


def test_a_case_whose_limits_are_not_enforced_says_so() -> None:
    case = replay_timing_record.row({**PERF, "budget": {**PERF["budget"], "ok": True, "enforced": False}}, "p.json")
    assert "| 480.0 (5000.0) | not enforced |" in replay_timing_record.markdown({"os": "Linux", "cases": [case]})


def test_every_attempt_uploads_its_own_timings() -> None:
    uploads = [step for step in Path(".github/workflows/ci.yml").read_text("utf-8").split("      - name: ")
               if step.startswith("Upload replay timings")]
    assert len(uploads) == 2
    for step in uploads:
        assert "-attempt-${{ github.run_attempt }}" in step and "overwrite" not in step


def test_nothing_found_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "junit-2.xml").write_text("<testsuites><testsuite/></testsuites>", encoding="utf-8")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.chdir(tmp_path)
    assert replay_timing_record.main(["junit-*.xml", "missing/*.json", "--out", "out/t.json"]) == 0
    assert not (tmp_path / "out").exists()
