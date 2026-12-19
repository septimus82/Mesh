"""tooling/render_bench.py's pure parts (R-P0): percentiles and aggregation, the seeded layout and motion, the summary
table and the metric methods it records. No window, GL, arcade or filesystem: the bench itself needs a real GPU and is
run by hand (its raw JSON is the evidence)."""

from __future__ import annotations

import pytest

from tooling import render_bench as rb

pytestmark = [pytest.mark.fast]


def test_summarize_nearest_rank_percentiles_like_perfstats() -> None:
    s = rb.summarize([float(v) for v in range(101, 0, -1)])  # 1..101, unsorted
    assert (s["count"], s["min"], s["max"], s["mean"]) == (101, 1.0, 101.0, 51.0)
    # index int(n * q) into the sorted values, as engine.perf.PerfStats.snapshot picks them
    assert (s["p50"], s["p90"], s["p95"], s["p99"]) == (51.0, 91.0, 96.0, 100.0)
    assert rb.summarize([]) == {"count": 0}


def test_a_percentile_with_no_sample_above_it_is_not_reported() -> None:
    hundred = rb.summarize([float(v) for v in range(1, 101)])
    assert hundred["p99"] is None and hundred["p95"] == 96.0  # 100 samples: p99 would just be the maximum
    ninety = rb.summarize([float(v) for v in range(1, 91)])  # the old defaults' 3 x 30 pooled frames
    assert ninety["p99"] is None and ninety["p95"] == 86.0
    assert rb.summarize([2.5])["p50"] is None and rb.summarize([1.0, 2.0, 3.0])["p50"] == 2.0


def test_layout_is_seeded_prefix_stable_and_half_on_screen() -> None:
    big = rb.layout(500, 7)
    assert big == rb.layout(500, 7)
    assert rb.layout(100, 7) == big[:100]  # a smaller count is the start of a larger one
    assert rb.layout(100, 8) != big[:100]
    w, h = rb.MAP_TILES[0] * rb.TILE, rb.MAP_TILES[1] * rb.TILE
    x0, y0 = rb.CENTRE[0] - rb.VIEW[0] / 2, rb.CENTRE[1] - rb.VIEW[1] / 2

    def inside(e: dict) -> bool:
        return x0 <= e["x"] <= x0 + rb.VIEW[0] and y0 <= e["y"] <= y0 + rb.VIEW[1]

    assert all(inside(e) for e in big[0::2])
    assert not any(inside(e) for e in big[1::2])
    assert all(0 < e["x"] < w and 0 < e["y"] < h for e in big)
    assert {e["texture"] for e in big} == set(range(len(rb.SHEETS) * 4))  # every texture in use: mixed batches


def test_moving_position_depends_only_on_the_frame_index() -> None:
    item = rb.layout(1, 7)[0]
    assert rb.moving_position(item, 120) == rb.moving_position(item, 120)
    x, y = rb.moving_position(item, 37)
    assert (x - item["x"]) ** 2 + (y - item["y"]) ** 2 == pytest.approx(item["radius"] ** 2)
    period = round(2 * 3.141592653589793 / rb.OMEGA / rb.DT)  # (about one turn later: nearly back)
    assert rb.moving_position(item, period) == pytest.approx(rb.moving_position(item, 0), abs=0.5)


def test_default_frames_give_every_scenario_a_p99() -> None:
    args = rb.parse_args(["--out", "unused"])
    for count in rb.COUNTS:
        assert rb.frames_for(count, args.frames, args.min_frames) * args.repeats >= 101, count


def test_repeat_spread_flags_disagreeing_repeats() -> None:
    assert rb.repeat_spread([162.0, 245.0, 165.0]) == {"spread": round(83 / 162, 4), "flagged": True}  # the smoke's r0/r1
    assert rb.repeat_spread([100.0, 114.0])["flagged"] is False
    assert rb.repeat_spread([100.0, None]) == {"spread": None, "flagged": False}


def test_draw_entry_points_cover_indirect_and_base_vertex_draws_not_state_setters() -> None:
    names = ["glDrawArrays", "glDrawBuffer", "glDrawBuffers", "glMultiDrawArraysIndirect", "glMultiDrawElementsIndirect",
             "glMultiDrawElementsBaseVertex", "glDrawElementsInstancedBaseVertex", "glClear", "glDrawTransformFeedback"]
    assert rb.draw_names(names) == ["glDrawArrays", "glDrawElementsInstancedBaseVertex", "glDrawTransformFeedback",
                                    "glMultiDrawArraysIndirect", "glMultiDrawElementsBaseVertex", "glMultiDrawElementsIndirect"]


def test_frames_scale_down_with_the_count_but_never_below_the_floor() -> None:
    assert [rb.frames_for(n, 60, 30) for n in (100, 250, 500, 1000, 2000)] == [60, 60, 30, 30, 30]
    assert [rb.frames_for(n, 200, 20) for n in (100, 250, 500, 1000, 2000)] == [200, 200, 100, 50, 25]
    assert rb.frames_for(2000, 60, 60) == 60  # min-frames = frames: the same everywhere
    assert rb.frames_for(2000, 10, 30) == 10  # never more than asked for


def _pass(frame_ms: list[float], created: list[int], load_ms: float = 10.0) -> dict:
    return {"load_ms": load_ms, "memory_end": {"rss_mb": 200.0}, "vram_end": {"used_mb": 1.0}, "vram_delta_mb": 0.5,
            "frames": {"update_ms": [1.0] * len(frame_ms), "draw_ms": [2.0] * len(frame_ms), "frame_ms": frame_ms,
                       "gpu_ms": [0.5] * len(frame_ms), "gpu_tail_ms": [0.1] * len(frame_ms), "visible": [51] * len(frame_ms),
                       "gl_created": {"buffer": created}}}


def test_aggregate_pools_timing_passes_and_takes_counts_from_the_instrumented_pass() -> None:
    passes = [_pass([10.0, 10.0, 30.0], [5, 5, 5]), _pass([20.0, 20.0, 20.0], [5, 5, 5], load_ms=12.0)]
    instrumented = {"frames": {"draw_calls": [164] * 3, "engine_draw_calls": [51] * 3, "frame_ms": [999.0] * 3}}
    a = rb.aggregate(passes, instrumented)
    assert a["frame_ms"]["count"] == 6 and a["frame_ms"]["max"] == 30.0  # the instrumented pass's timings are left out
    assert a["mean_fps"] == round(1000 / (110 / 6), 2)
    assert [p["frame_p50"] for p in a["per_pass"]] == [10.0, 20.0] and a["per_pass"][1]["load_ms"] == 12.0
    assert a["draw_calls"]["p50"] == 164 and a["engine_draw_calls"]["p50"] == 51
    assert a["buffers_created_per_frame"]["mean"] == 5.0 and a["visible"]["p50"] == 51
    assert "hd2d_draw_calls" not in a and a["memory_end"] == {"rss_mb": 200.0}
    assert a["repeat_spread"] == {"spread": 1.0, "flagged": True} and a["vram_delta_mb"]["mean"] == 0.5


def test_summary_markdown_has_one_row_per_scenario_and_reports_an_abort() -> None:
    meta = {"commit": {"sha": "db57ed9b" + "0" * 32, "dirty": False}, "gpu_timing": {"measurable": False, "reason": "no GL 3.3"},
            "vram_start": {"measurable": False, "reason": "no extension"}, "aborted": "free RAM 7.0 GB < 8 GB"}
    scenario = {"room": "2d", "mode": "static", "count": 100,
                "aggregate": rb.aggregate([_pass([10.0, 12.0], [5, 5])], {"frames": {"draw_calls": [164] * 3}})}
    text = rb.summary_markdown(meta, [scenario, {**scenario, "room": "hd2d"}])
    rows = [line for line in text.splitlines() if line.startswith("| 2d ") or line.startswith("| hd2d ")]
    lines = text.splitlines()
    header = next(i for i, line in enumerate(lines) if line.startswith("| room "))
    assert lines[header + 1].startswith("|---")
    assert len(rows) == 2 and all(row.count("|") == lines[header].count("|") for row in [*rows, lines[header + 1]])
    assert "db57ed9b0000" in text and "not measurable: no GL 3.3" in text and "Run stopped early" in text
    flagged = {**scenario, "aggregate": rb.aggregate([_pass([10.0, 10.0, 10.0], [5] * 3), _pass([20.0, 20.0, 20.0], [5] * 3)],
                                                     {"frames": {"draw_calls": [164]}})}
    text = rb.summary_markdown(meta, [flagged])
    assert "**100%**" in text and "Repeats disagree by more than 15%:** 2d/static/100" in text
    best = rb.summary_markdown({**meta, "args": {"textures": 1}}, [scenario])
    worst = rb.summary_markdown({**meta, "args": {"textures": rb.TEXTURES}}, [scenario])
    assert "best case" in best and "worst case" not in best and "worst case" in worst


def test_every_metric_has_its_method_recorded() -> None:
    methods = rb.methods()
    for key in ("update_ms / draw_ms", "frame_ms", "gpu_ms", "gpu_tail_ms", "draw_calls", "visible", "GL objects",
                "percentiles", "repeat spread", "gc_collections", "process memory", "VRAM", "moving",
                "gameplay performance"):
        assert methods.get(key), key
