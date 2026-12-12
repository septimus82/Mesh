"""C-12: the 2D lighting compositor, the post-processing pipeline and the shadow-ellipse batch free their GPU objects
explicitly, as HD-2D does: on every resize (the old targets) and when the window closes. Before, a resize made new
targets and dropped the old ones, and close() left all three for arcade's context GC, which frees an object only once
nothing references it and only at the next flip (a hidden window never flips).

The old objects are kept referenced here, so only an explicit delete frees them (an object the code forgot to delete
stays alive; ctx.gc() would free it otherwise). Live GL objects are counted from the context's own statistics. A real
hidden window. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]
RESIZES = 20


def _live(ctx: Any) -> dict[str, int]:
    """Live GL objects of each kind (created minus freed), after arcade's context GC ran."""
    ctx.gc()
    return {k: getattr(ctx.stats, k)[0] - getattr(ctx.stats, k)[1]
            for k in ("buffer", "texture", "framebuffer", "program")}


def _deleted(obj: Any) -> bool:
    return getattr(obj.glo, "value", obj.glo) == 0  # (a program's glo is an int, the rest a GLuint)


@pytest.fixture()
def window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from tests.test_legacy_editor_gate_real_window import _close, _window

    win = _window(tmp_path, monkeypatch, None)
    try:
        yield win
    finally:
        if not getattr(win, "_test_closed", False):  # (the close test closes it itself)
            _close(win)


def test_the_light_compositor_frees_its_old_targets_on_resize_and_everything_on_release(window: Any) -> None:
    from engine.lighting.light_compositor import LightCompositor

    ctx = window.ctx
    start = _live(ctx)
    compositor = LightCompositor(ctx)
    compositor.ensure((64, 48))
    sized = _live(ctx)
    kept = []
    for i in range(RESIZES):
        kept.append((compositor.accum, compositor.occlusion))
        compositor.ensure((65 + i, 48))
    assert _live(ctx) == sized, "every resize's old light and occlusion targets were deleted"
    assert all(_deleted(fbo) and all(_deleted(t) for t in fbo.color_attachments) for pair in kept for fbo in pair)
    compositor.release()
    compositor.release()  # (a second call does nothing)
    assert _live(ctx) == start


def test_the_post_processing_pipeline_frees_its_old_targets_on_resize_and_everything_on_release(window: Any) -> None:
    from engine.post_processing import PostProcessPipeline, Vignette

    ctx = window.ctx
    start = _live(ctx)
    pipeline = PostProcessPipeline()
    vignette = Vignette()
    pipeline.add_effect(vignette)
    target = SimpleNamespace(ctx=ctx, width=64, height=48)
    assert pipeline._ensure_targets(target) is not None and pipeline._ensure_quad(target) is not None
    vignette._get_program(ctx)
    assert pipeline.reload_shaders(target)["shader_programs_failed"] == 0  # (the passthrough program too)
    sized = _live(ctx)
    replaced = [ctx._mesh_pp_vignette_program]
    for _ in range(3):
        assert pipeline.reload_shaders(target)["shader_programs_reloaded"] == 2
    assert _live(ctx) == sized and _deleted(replaced[0]), "a reload deletes the programs it replaces"
    kept = []
    for i in range(RESIZES):
        kept.append(pipeline._targets)
        target.width = 65 + i
        pipeline._ensure_targets(target)
    assert _live(ctx) == sized, "every resize's old ping-pong targets were deleted"
    assert all(_deleted(t.fbo_a) and _deleted(t.tex_b) for t in kept)
    pipeline.release(target)
    pipeline.release(target)
    assert _live(ctx) == start
    assert not [k for k in vars(ctx) if k.startswith("_mesh_pp_")], "the effect programs it compiled are gone"


def test_closing_the_window_frees_the_compositor_the_pipeline_and_the_ellipse_batch(window: Any) -> None:
    from engine.lighting.light_compositor import LightCompositor
    from engine.shadow_ellipse_batch import ShadowEllipseBatch

    ctx = window.ctx
    compositor = window.lighting._compositor = LightCompositor(ctx)
    compositor.ensure((64, 48))
    pipeline = window.post_process_pipeline
    target = SimpleNamespace(ctx=ctx, width=64, height=48)
    targets, quad = pipeline._ensure_targets(target), pipeline._ensure_quad(target)
    batch = ctx._mesh_shadow_ellipse_batch = ShadowEllipseBatch(ctx)
    held = [compositor.accum, compositor.occlusion, compositor.quad, compositor.combine_program, targets.fbo_a,
            targets.tex_b, pipeline._quad_buffer, batch.program, batch.instances]
    assert quad is not None and not any(_deleted(obj) for obj in held)
    from tests.test_legacy_editor_gate_real_window import _close

    window._test_closed = True
    _close(window)
    assert [obj for obj in held if not _deleted(obj)] == []
    assert window.lighting._compositor is None and pipeline._targets is None
