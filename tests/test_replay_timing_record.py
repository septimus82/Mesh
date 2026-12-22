"""TD4 P0a: the CI replay-timing record reads both sources the gates write, and writes nothing when there is none."""

from __future__ import annotations

import json
from pathlib import Path
from xml.sax.saxutils import quoteattr

import pytest

from tooling import replay_timing_record

pytestmark = pytest.mark.fast

PERF = {"id": "ep05", "performance": {"tick_ms_p95": 3.1, "tick_ms_max": 212.4, "total_ms": 480.0},
        "budget": {"ok": False, "enforced": True,
                   "limits": {"max_tick_ms_p95": 200.0, "max_tick_ms_max": 250.0, "max_total_ms": 5000.0}}}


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
            "id": "ep05", "tick_ms_p95": 3.1, "max_tick_ms_p95": 200.0, "tick_ms_max": 212.4, "max_tick_ms_max": 250.0,
            "total_ms": 480.0, "max_total_ms": 5000.0, "budget_ok": False, "budget_enforced": True}
    assert "| ep05 | junit-1.xml | 3.1 (200.0) | 212.4 (250.0) | 480.0 (5000.0) | False |" in summary.read_text("utf-8")


def test_nothing_found_writes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "junit-2.xml").write_text("<testsuites><testsuite/></testsuites>", encoding="utf-8")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.chdir(tmp_path)
    assert replay_timing_record.main(["junit-*.xml", "missing/*.json", "--out", "out/t.json"]) == 0
    assert not (tmp_path / "out").exists()
