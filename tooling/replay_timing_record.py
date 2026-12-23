"""TD4 P0a (Option B): record replay tick timings in the CI job summary and a JSON artifact. Report only.

It reads what the gates already measured, never runs a replay and never judges: the budgets stay in
``replays/suite.json``, judged by ``mesh_cli/replays.py``. Inputs (glob patterns, relative to the working folder):
``performance.json`` files written by ``mesh_cli replays run``, and JUnit reports holding a ``replay_timing`` testsuite
property (``tests/test_replay_tick_sample_pooling.py`` records ep05's). Nothing found: nothing written, exit 0.

    python tooling/replay_timing_record.py "artifacts/replay_suite/*/performance.json" --out artifacts/replay_timing/x.json
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

METRICS = (("tick_cpu_ms_p95", "max_tick_cpu_ms_p95"), ("tick_ms_p95", "max_tick_ms_p95"),
           ("tick_cpu_ms_max", "max_tick_cpu_ms_max"), ("tick_ms_max", "max_tick_ms_max"), ("total_ms", "max_total_ms"))


def payloads(path: Path) -> list[dict[str, Any]]:
    if path.suffix == ".xml":
        return [json.loads(p.get("value") or "{}") for p in ET.parse(path).iter("property")
                if p.get("name") == "replay_timing"]
    return [json.loads(path.read_text(encoding="utf-8"))]


def row(payload: dict[str, Any], source: str) -> dict[str, Any]:
    performance, budget = payload.get("performance") or {}, payload.get("budget") or {}
    limits = budget.get("limits") or {}
    out: dict[str, Any] = {"id": payload.get("id"), "source": source}
    for metric, limit in METRICS:
        out[metric], out[limit] = performance.get(metric), limits.get(limit)
    out["budget_ok"], out["budget_enforced"] = budget.get("ok"), budget.get("enforced")
    out["slow_on_clock"] = budget.get("slow_on_clock") or []
    out["saves"] = performance.get("saves") or []
    return out


def markdown(record: dict[str, Any]) -> str:
    lines = [f"### Replay timings ({record['os']}, report only; budgets unchanged)", "",
             "| case | source | p95 CPU ms (budget) | p95 ms on the clock | max CPU ms (budget) | max ms on the clock "
             "| total ms (budget) | within budget |",
             "|---|---|---|---|---|---|---|---|"]
    for r in record["cases"]:
        cells = [f"{r[m]}" if r[lim] is None else f"{r[m]} ({r[lim]})" for m, lim in METRICS]
        verdict = r["budget_ok"] if r["budget_enforced"] else "not enforced"
        lines.append(f"| {r['id']} | {r['source']} | {' | '.join(cells)} | {verdict} |")
    for r in record["cases"]:
        for tick in r["slow_on_clock"]:
            lines.append(f"\n{r['id']}: execution {tick.get('execution')} tick {tick.get('tick')} was slow on the clock "
                         f"(report only): {tick.get('ms')} ms, {tick.get('cpu_ms')} ms of it CPU")
    lines += ["", "Saves (report only, no limit): how long the longest-waiting save of each case held the game.", "",
              "| case | source | saves | tick | whole save ms | CPU ms | waited ms | of that in disk flushes ms (count) |",
              "|---|---|---|---|---|---|---|---|"]
    for r in record["cases"]:
        if r["saves"]:
            s = max(r["saves"], key=lambda save: float(save["wait_ms"]))
            lines.append(f"| {r['id']} | {r['source']} | {len(r['saves'])} | {s['tick']} (execution {s['execution']}) "
                         f"| {s['ms']} | {s['cpu_ms']} | {s['wait_ms']} | {s['flush_ms']} ({s['flushes']}) |")
    return "\n".join(lines) + "\n\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("patterns", nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    paths = sorted({p for pattern in args.patterns for p in Path().glob(pattern)})
    cases = [row(payload, path.name) for path in paths for payload in payloads(path)]
    if not cases:
        print("replay timings: nothing recorded here")
        return 0
    record = {"os": os.environ.get("RUNNER_OS") or platform.system(), "sha": os.environ.get("GITHUB_SHA"),
              "run_id": os.environ.get("GITHUB_RUN_ID"), "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
              "job": os.environ.get("GITHUB_JOB"), "head_ref": os.environ.get("GITHUB_HEAD_REF"), "cases": cases}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    text = markdown(record)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(text)
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
