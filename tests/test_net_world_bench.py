"""tooling/net_world_bench.py: its statistics, its deterministic scripts, a tiny run's report, the ceiling guard."""

from __future__ import annotations

import pytest

from mesh_net import world as world_mod
from tooling import net_world_bench as bench


@pytest.mark.fast
def test_stats_nearest_rank() -> None:
    s = bench.stats([float(v) for v in range(100, 0, -1)])
    assert s == {"n": 100, "p50": 50.0, "p95": 95.0, "max": 100.0, "mean": 50.5}
    assert bench.stats([2.0]) == {"n": 1, "p50": 2.0, "p95": 2.0, "max": 2.0, "mean": 2.0}
    assert bench.stats([])["p50"] is None


@pytest.mark.fast
def test_script_is_deterministic_and_net_zero() -> None:
    a, b = bench.script(7, 3, 400), bench.script(7, 3, 400)
    assert a == b and bench.digest(a) == bench.digest(b)
    assert bench.script(8, 3, 400) != a
    assert len(a) == 3 and all(len(moves) == 400 for moves in a)
    assert a[0] != a[1]  # (each player its own stream)
    for moves in bench.script(7, 3, 4000):  # every hold is followed by its reverse: a player never wanders far
        x = y = 0
        for dx, dy, action in moves:
            x, y = x + dx, y + dy
            assert abs(x) <= bench.MAX_HOLD and abs(y) <= bench.MAX_HOLD
            assert action in (None, "attack")


@pytest.mark.integration
def test_tiny_run_report_shape() -> None:
    report = bench.bench(["generated"], ["shared", "party"], [1], [1, 3], ticks=4, warmup=1, seed=3, trace=True,
                         shared=2, layers=2, beyond=False)  # (a small generated world: its build is most of the time)
    rows = {s["name"]: s for s in report["scenarios"]}
    assert len(rows) == 4
    assert rows["generated/party/p1/i1"]["skipped"]  # (the hub alone is one shared instance)
    shared = rows["generated/shared/p1/i3"]  # one player opens two shared rooms and stays in the last
    assert shared["instances"]["start"] == 3 and shared["instances"]["kept_at_start"] == 2
    assert shared["placement_transfers"] == {"moved": 3}  # (out to room 1, back to the hub, out to room 2)
    party = rows["generated/party/p1/i3"]  # a party of one two layers down keeps layer 1
    assert party["instances"]["by_kind"] == {"shared": 1, "party": 2} and party["instances"]["kept_at_start"] == 2
    assert [c["key"] for c in party["creates"]] == ["start", "ancient_ruins_layer_1", "ancient_ruins_layer_2"]
    assert all(c["ms"] > 0 and "tracemalloc_kib" in c for c in party["creates"])
    for s in (shared, party):
        assert s["world_step_ms"]["n"] == 4 and s["instance_step_ms"]["occupied"]["n"] == 4
        assert s["instance_step_ms"]["kept"]["n"] == 8
        assert s["room_state_bytes"]["n"] == 4 and s["room_state_bytes"]["p50"] > 100
        assert s["wire_bytes_per_tick"]["p50"] >= s["room_state_bytes"]["p50"]
        assert s["enter_bytes"]["n"] == 1 and s["oversize_frames"] == 0
        assert s["script_sha256"] == bench.digest(bench.script(3, 1, 5))
    assert report["ceilings"] == {"MAX_INSTANCES": 8, "MAX_CONNECTIONS": 8, "MAX_CHARACTERS": 16}
    text = bench.markdown(report)
    assert "| generated/shared/p1/i3 | 3 (2) |" in text and "| generated | ancient_ruins_layer_2 | party | 1 |" in text
    assert "recommend" in text.splitlines()[0]  # (it says it recommends nothing)


@pytest.mark.integration
def test_ceilings_are_lifted_only_inside_the_bench_and_only_on_request() -> None:
    with pytest.raises(SystemExit, match="beyond-ceilings"):
        bench.bench(["generated"], ["party"], [4], [9], ticks=1, warmup=0, seed=1, trace=False, shared=2, layers=2,
                    beyond=False)
    report = bench.bench(["generated"], ["party"], [4], [9], ticks=1, warmup=0, seed=1, trace=False, shared=2,
                         layers=2, beyond=True)  # (four parties of one, two layers each, and the hub)
    assert report["scenarios"][0]["instances"]["start"] == 9
    assert report["beyond_ceilings"] is True and report["lifted"] == {"MAX_INSTANCES": 9}
    assert report["ceilings"]["MAX_INSTANCES"] == 8  # (the server's default, as reported)
    assert world_mod.MAX_INSTANCES == 8  # (restored: the server's default never changes)
    within = bench.bench(["generated"], ["party"], [1], [2], ticks=1, warmup=0, seed=1, trace=False, shared=1,
                         layers=2, beyond=True)  # (asked for, but nothing needs lifting)
    assert within["beyond_ceilings"] is False and within["lifted"] == {}
