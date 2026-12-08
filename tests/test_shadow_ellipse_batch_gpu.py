"""R-P2: the 2D blob, contact and AO shadow ellipses draw in one instanced call, with Arcade's pixels, in real GL.

A hidden window draws the same overlapping, partly off-screen shadow ellipses (sizes 3-160 px, alphas 10-220) one by one
with ``arcade.draw_ellipse_filled`` and through ``engine.shadow_ellipse_batch``, at camera zooms 1, 2 and 0.5: the
pictures match. A frame of 3 ellipses and a frame of 600 each cost one GL draw call; BLEND is on for the draw whatever it
was before and off after it (as Arcade leaves it). GL-gated: MESH_GL_SMOKE=1.
"""

from __future__ import annotations

import os
import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]

REPO = Path(__file__).resolve().parents[1]
SIZE = 160
BACKGROUND = (110, 150, 80, 255)


@pytest.fixture(scope="module")
def window() -> Iterator[Any]:
    with pytest.MonkeyPatch.context() as env:  # (no_activate marks the process as automation: for this module only)
        env.syspath_prepend(str(REPO / "tooling"))
        env.setenv("MESH_AUTOMATION", "1")
        from hidden_windows import no_activate

        no_activate()  # hidden and never activated: no focus or keys taken from the person
        win = optional_arcade.arcade.Window(SIZE, SIZE, "Mesh shadow batch check", visible=False, vsync=False)
        try:
            yield win
        finally:
            win.close()


def _ellipses(count: int, seed: int = 5) -> list[Any]:
    rng = random.Random(seed)
    ops = []
    for _ in range(count):
        width = rng.uniform(3.0, 160.0)
        ops.append(SimpleNamespace(cx=rng.uniform(-20.0, SIZE + 20.0), cy=rng.uniform(-20.0, SIZE + 20.0), width=width,
                                   height=max(2.0, width / rng.uniform(1.5, 4.0)), color=(20, 20, 20, rng.randint(10, 220))))
    return ops


def _frame(window: Any, zoom: float, draw: Any) -> Any:
    arcade = optional_arcade.arcade
    window.clear(color=BACKGROUND)
    camera = arcade.Camera2D(zoom=zoom)
    camera.position = (SIZE / 2, SIZE / 2)
    camera.use()
    draw()
    window.default_camera.use()
    return arcade.get_image(0, 0, SIZE, SIZE).convert("RGBA")


def _one_by_one(ops: list[Any]) -> None:
    for op in ops:
        optional_arcade.arcade.draw_ellipse_filled(op.cx, op.cy, op.width, op.height, op.color)


@pytest.mark.parametrize("zoom", [1.0, 2.0, 0.5])
def test_batched_shadow_ellipses_match_arcades_pixels(window: Any, zoom: float) -> None:
    from PIL import ImageChops

    from engine.shadow_ellipse_batch import ShadowEllipseBatch, draw_shadow_ellipses

    ops = _ellipses(40)
    before = _frame(window, zoom, lambda: _one_by_one(ops))
    after = _frame(window, zoom, lambda: draw_shadow_ellipses(ops))
    assert isinstance(getattr(window.ctx, "_mesh_shadow_ellipse_batch", None), ShadowEllipseBatch)  # (not the fallback)
    assert before.getpixel((SIZE // 2, SIZE // 2)) != BACKGROUND  # (something was drawn)
    diff = ImageChops.difference(before, after)
    deltas = [max(px) for px in diff.getdata()]
    # Same triangles, same order, same blend: at most a level of rounding on a few pixels.
    assert max(deltas) <= 1 and sum(1 for d in deltas if d) <= 8, (max(deltas), sum(1 for d in deltas if d))


def test_shadow_ellipses_cost_one_draw_call_however_many(window: Any) -> None:
    from render_bench import DrawCounter

    from engine.shadow_ellipse_batch import draw_shadow_ellipses

    calls = []
    for count in (3, 600):
        ops = _ellipses(count)
        counter = DrawCounter()
        counter.install()
        try:
            _frame(window, 1.0, lambda: draw_shadow_ellipses(ops))
        finally:
            counter.uninstall()
        calls.append(counter.count)
    assert calls == [1, 1]


@pytest.mark.parametrize("blend_before", [False, True])
def test_shadow_ellipses_blend_whatever_the_state_before_and_leave_blend_off(window: Any, blend_before: bool) -> None:
    from engine.shadow_ellipse_batch import draw_shadow_ellipses

    ctx = window.ctx
    ops = _ellipses(10, seed=9)
    expected = _frame(window, 1.0, lambda: _one_by_one(ops))

    def draw() -> None:
        (ctx.enable if blend_before else ctx.disable)(ctx.BLEND)
        draw_shadow_ellipses(ops)

    assert _frame(window, 1.0, draw) == expected
    assert not ctx.is_enabled(ctx.BLEND)


def test_a_refused_batch_warns_once_and_draws_the_ellipses_one_by_one(window: Any, caplog: pytest.LogCaptureFixture,
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    import logging

    from render_bench import DrawCounter

    import engine.shadow_ellipse_batch as batch_module

    def refuse(_self: Any, _ctx: Any) -> None:
        raise optional_arcade.arcade.gl.ShaderException("refused for the test")

    ctx = window.ctx
    saved = ctx.__dict__.pop("_mesh_shadow_ellipse_batch", None)
    monkeypatch.setattr(batch_module.ShadowEllipseBatch, "__init__", refuse)
    logger = logging.getLogger(batch_module.__name__)  # (engine loggers don't propagate: caplog's handler, attached)
    logger.addHandler(caplog.handler)
    ops = _ellipses(10, seed=3)
    try:
        expected = _frame(window, 1.0, lambda: _one_by_one(ops))
        counter = DrawCounter()
        counter.install()
        try:
            pictures = [_frame(window, 1.0, lambda: batch_module.draw_shadow_ellipses(ops)) for _ in range(2)]
        finally:
            counter.uninstall()
    finally:
        logger.removeHandler(caplog.handler)
        if saved is None:
            ctx.__dict__.pop("_mesh_shadow_ellipse_batch", None)
        else:
            ctx._mesh_shadow_ellipse_batch = saved
    assert pictures == [expected, expected]
    assert counter.count == 2 * len(ops)  # (one draw each, both frames)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and "batched 2D shadows are off" in r.getMessage()]
    assert len(warnings) == 1 and "ShaderException" in warnings[0].getMessage()
