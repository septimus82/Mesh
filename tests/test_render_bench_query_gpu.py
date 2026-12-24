"""render_bench's GPU timer queries survive the engine running ctx.gc() inside on_draw (#864), in real GL.

arcade 3.3's Query.delete() doesn't clear its GL name, and in context_gc mode a dropped Query is queued and deleted
again by the next ctx.gc(). The driver hands the freed name to the next query, so a tool that deleted its query
explicitly had the next pass's live query deleted under it: GL_INVALID_OPERATION at its end (the R-P1 final benchmark
crashed so at 2d/moving/500). GL-gated: MESH_GL_SMOKE=1.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def window() -> Iterator[Any]:
    with pytest.MonkeyPatch.context() as env:  # (MESH_AUTOMATION for this module only; no_activate's patch stays)
        env.syspath_prepend(str(REPO / "tooling"))
        env.setenv("MESH_AUTOMATION", "1")
        from hidden_windows import no_activate

        no_activate()  # hidden and never activated: no focus or keys taken from the person
        win = optional_arcade.arcade.Window(64, 64, "Mesh render_bench query check", visible=False, vsync=False)
        win._allow_dispatch_event = True  # (the probe draws a frame; pyglet only queues it outside its own loop)
        try:
            yield win
        finally:
            win.close()


def test_the_timing_probe_leaves_the_next_query_alive_through_a_mid_draw_gc(window: Any,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    from tooling import render_bench as rb

    ctx = window.ctx
    assert ctx.gc_mode == "context_gc"
    drawn: list[int] = []
    monkeypatch.setattr(window, "on_draw", lambda: drawn.append(1))
    timing = rb._gpu_timing(window)
    assert drawn, "the probe timed no frame (_allow_dispatch_event is off?)"
    if not timing.get("measurable"):
        pytest.skip(f"this context has no timer queries: {timing.get('reason')}")
    # (the probe's dropped query is already queued on ctx.objects: its __del__ ran as _gpu_timing returned)
    query = ctx.query(samples=False, time=True, primitives=False)
    with query:  # (its exit reads the result: a deleted live query raises GLException there, via pyglet's debug_gl
        # error check, which is on by default and nothing in Mesh turns off)
        ctx.gc()  # what the render-queue batcher's begin_frame does inside on_draw
    assert query.time_elapsed >= 0
