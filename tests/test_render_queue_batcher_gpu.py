"""R-P1: the 2D render-queue batcher keeps its SpriteLists and their GPU buffers across frames, in real GL.

A hidden window draws solid-colour sprites through ArcadeSpriteBatcher. Across frames whose batches change composition
(sprites added, removed, reordered, textures swapped, tints, alpha, additive batches), every frame's pixels are exactly
what a fresh batcher (no state from earlier frames) draws for the same commands, later sprites cover earlier ones and
alpha blends. Steady-state frames create no GL buffers, nor do frames whose batch keys all change (an animation's
next frame: lists of keys the last frame dropped are reused); many distinct textures over many frames keep the lists,
spares, pooled sprites and live GL buffers bounded; keys two frames left undrawn, and clear_sprite_cache(), free their
buffers there and then, so equal frames have equal live GL object counts. GL-gated: MESH_GL_SMOKE=1.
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
SIZE = 96
BACKGROUND = (0, 0, 0, 255)


@pytest.fixture(scope="module")
def window() -> Iterator[Any]:
    with pytest.MonkeyPatch.context() as env:  # (no_activate marks the process as automation: for this module only)
        env.syspath_prepend(str(REPO / "tooling"))
        env.setenv("MESH_AUTOMATION", "1")
        from hidden_windows import no_activate

        no_activate()  # hidden and never activated: no focus or keys taken from the person
        win = optional_arcade.arcade.Window(SIZE, SIZE, "Mesh batcher check", visible=False, vsync=False)
        try:
            yield win
        finally:
            win.close()


@pytest.fixture(scope="module")
def textures() -> dict[str, Any]:
    from PIL import Image

    arcade = optional_arcade.arcade
    colours = {"red": (255, 0, 0), "green": (0, 255, 0), "blue": (0, 0, 255), "white": (255, 255, 255)}
    return {name: arcade.Texture(Image.new("RGBA", (8, 8), (*rgb, 255)), hash=f"rp1-{name}")
            for name, rgb in colours.items()}


def _cmd(texture: Any, x: float, y: float, *, alpha: float = 255, blend: str = "normal", color: Any = None,
         key: Any = None) -> Any:
    from engine.render_queue import DrawSpriteCmd

    return DrawSpriteCmd(texture_key=key or ("texture_id", id(texture)), texture=texture, x=x, y=y, scale=1.0, alpha=alpha,
                         rotation=0.0, layer=0, blend_mode=blend, color=color)


def _frame(window: Any, batcher: Any, cmds: list[Any], *more_flushes: list[Any]) -> Any:
    from engine.render_queue import SpriteDrawList

    window.clear(color=BACKGROUND)
    window.default_camera.use()
    batcher.begin_frame()
    for flush in (cmds, *more_flushes):  # a frame draws through several flushes: the scene, then each particle system
        batcher.draw(SpriteDrawList(commands=list(flush)))
    return optional_arcade.arcade.get_image(0, 0, SIZE, SIZE).convert("RGBA")


def _pixel(image: Any, x: int, y: int) -> tuple[int, ...]:
    return image.getpixel((x, SIZE - 1 - y))  # (world y up; image rows top-down)


SHARED = ("texture", "same name")  # one key, different texture objects (texture keys are names): drawn as given
SHARED_AT = (80, 12)
SHARED_ORDER = ("red", "green", "blue", None, "white", "red")  # each frame's texture under SHARED (None: not drawn)


def _frames(t: dict[str, Any]) -> list[list[Any]]:
    r, g, b, w = t["red"], t["green"], t["blue"], t["white"]
    first = [_cmd(r, 20, 20), _cmd(r, 26, 20), _cmd(g, 23, 23, alpha=128), _cmd(b, 50, 50), _cmd(r, 54, 54)]
    frames = [
        first,
        # reordered, one batch fewer, and the red pair split: lists change length and content
        [_cmd(g, 23, 23), _cmd(r, 20, 20), _cmd(b, 50, 50, color=(128, 128, 128, 200)), _cmd(b, 54, 54), _cmd(r, 26, 20)],
        # the same places with textures swapped, a tint, and additive batches between normal ones
        [_cmd(b, 20, 20), _cmd(w, 30, 30, blend="additive"), _cmd(g, 26, 20, color=(255, 128, 128, 255)),
         _cmd(w, 34, 34, blend="additive"), _cmd(r, 23, 23), _cmd(r, 70, 70, alpha=90)],
        [_cmd(r, 20, 20)],  # nearly everything removed
        # back, and more: one batch of two overlapping sprites told apart by their tints
        [*first, _cmd(w, 60, 30, color=(255, 0, 0, 255)), _cmd(w, 64, 30, color=(0, 0, 255, 255)),
         _cmd(g, 62, 40, alpha=60)],
        first,
    ]
    return [cmds + ([_cmd(t[name], *SHARED_AT, key=SHARED)] if name else []) for cmds, name in zip(frames, SHARED_ORDER)]


def test_each_frame_draws_exactly_what_a_fresh_batcher_draws(window: Any, textures: dict[str, Any]) -> None:
    from engine.render_queue_arcade import ArcadeSpriteBatcher

    kept = ArcadeSpriteBatcher(window)
    for n, cmds in enumerate(_frames(textures) * 2):
        got = _frame(window, kept, cmds)
        expected = _frame(window, ArcadeSpriteBatcher(window), cmds)
        assert got.tobytes() == expected.tobytes(), f"frame {n}: a kept batcher drew differently from a fresh one"
        name = SHARED_ORDER[n % 6]
        if name:
            assert _pixel(got, *SHARED_AT)[:3] == tuple(textures[name].image.getpixel((0, 0))[:3]), (n, name)
        if n % 6 == 0:  # the first frame: later sprites cover earlier ones, alpha blends over what is below
            assert _pixel(got, 18, 20)[:3] == (255, 0, 0)
            g_over_r = _pixel(got, 23, 21)
            assert abs(g_over_r[0] - 127) <= 3 and abs(g_over_r[1] - 128) <= 3 and g_over_r[2] == 0, g_over_r
            assert _pixel(got, 53, 53)[:3] == (255, 0, 0), "the red sprite drawn after the blue one is on top"
        if n % 6 == 1:  # reordered: red now drawn after the green, so it covers it
            assert _pixel(got, 21, 21)[:3] == (255, 0, 0)
            assert _pixel(got, 26, 26)[:3] == (0, 255, 0)
        if n % 6 == 2:  # blue's first list held a grey-tinted sprite last frame; this blue is untinted
            assert _pixel(got, 17, 17)[:3] == (0, 0, 255)
        if n % 6 == 4:  # within one batch, the later sprite is on top
            assert _pixel(got, 62, 30)[:3] == (0, 0, 255)
            assert _pixel(got, 58, 30)[:3] == (255, 0, 0)


def test_keys_drawn_in_several_flushes_a_frame_draw_as_a_fresh_batcher_does(window: Any, textures: dict[str, Any]) -> None:
    from engine.render_queue_arcade import ArcadeSpriteBatcher

    r, g, b, w = textures["red"], textures["green"], textures["blue"], textures["white"]
    frames = [  # (scene flush, particle flush): the same keys in both, in runs that change length and number
        ([_cmd(r, 20, 20), _cmd(r, 26, 20), _cmd(g, 23, 23)], [_cmd(r, 40, 40), _cmd(w, 44, 44, blend="additive")]),
        ([_cmd(r, 20, 20)], [_cmd(r, 40, 40), _cmd(r, 46, 40), _cmd(g, 43, 43, alpha=128), _cmd(r, 50, 40)]),
        ([_cmd(g, 23, 23), _cmd(r, 20, 20), _cmd(g, 26, 26)], [_cmd(w, 44, 44, blend="additive"), _cmd(b, 60, 60)]),
        ([], [_cmd(r, 40, 40), _cmd(r, 46, 40), _cmd(r, 52, 40)]),
        ([_cmd(b, 60, 60), _cmd(r, 20, 20), _cmd(b, 64, 64)], [_cmd(b, 70, 70), _cmd(r, 40, 40), _cmd(b, 74, 74)]),
    ]
    kept = ArcadeSpriteBatcher(window)
    for n, (scene, particles) in enumerate(frames * 2):
        got = _frame(window, kept, scene, particles)
        expected = _frame(window, ArcadeSpriteBatcher(window), scene, particles)
        assert got.tobytes() == expected.tobytes(), f"frame {n}: a kept batcher drew differently from a fresh one"
        if n % 5 == 1:  # in the particle flush, the half-transparent green over the red drawn before it
            g_over_r = _pixel(got, 44, 41)
            assert abs(g_over_r[0] - 127) <= 3 and abs(g_over_r[1] - 128) <= 3 and g_over_r[2] == 0, g_over_r


def test_steady_state_frames_create_no_gl_buffers(window: Any, textures: dict[str, Any]) -> None:
    from engine.render_queue_arcade import ArcadeSpriteBatcher

    ctx = window.ctx
    t = list(textures.values())
    batcher = ArcadeSpriteBatcher(window)

    def scene(offset: float, phase: int = 0) -> list[Any]:  # 40 sprites, interleaved textures: one-sprite batches
        return [_cmd(t[(i * 7) % 4], 4 + (i * 13) % 88 + offset, 4 + (i * 29) % 88, key=("anim", phase, (i * 7) % 4))
                for i in range(40)]

    _frame(window, batcher, scene(0))
    ctx.gc()
    created = ctx.stats.buffer[0]
    geometry = ctx.stats.geometry[0]
    for n in range(10):  # still, then moving: the same batches, their sprites updated in place
        _frame(window, batcher, scene(0 if n < 5 else n))
    _frame(window, batcher, scene(0)[5:] + scene(0)[:5])  # rotated: each list now draws another sprite
    for phase in range(1, 8):  # every key changes each frame, as when all sprites' animations step at once
        _frame(window, batcher, scene(0, phase))
    ctx.gc()
    assert ctx.stats.buffer[0] - created == 0
    assert ctx.stats.geometry[0] - geometry == 0


def _raw_live_buffers(ctx: Any) -> int:
    created, freed = ctx.stats.buffer
    return created - freed


def _live_buffers(ctx: Any) -> int:
    """Live GL buffers once everything dropped is deleted: two ctx.gc() passes (what Window.flip() runs each frame),
    as a drawn list's vertex array holds its buffers and arcade queues them only as the pass that deleted it returns."""
    ctx.gc()
    ctx.gc()
    created, freed = ctx.stats.buffer
    return created - freed


def test_many_textures_stay_bounded_and_released_keys_free_their_buffers(window: Any) -> None:
    import gc

    from PIL import Image

    from engine.render_queue_arcade import ArcadeSpriteBatcher

    arcade = optional_arcade.arcade
    ctx = window.ctx
    gc.collect()
    baseline = _live_buffers(ctx)
    batcher = ArcadeSpriteBatcher(window)
    live = []
    for frame in range(40):  # every frame draws 12 textures no frame drew before
        fresh = [arcade.Texture(Image.new("RGBA", (4, 4), (frame, i, 77, 255)), hash=f"rp1-bounded-{frame}-{i}")
                 for i in range(12)]
        _frame(window, batcher, [_cmd(tex, 8 + 6 * i, 8 + 6 * i) for i, tex in enumerate(fresh)])
        assert len(batcher._sprite_lists) <= 12  # the new keys took the last frame's keys' lists
        assert len(batcher._spare_lists) <= 12
        assert sum(len(p) for p in batcher._sprite_pool.values()) <= 12
        live.append(_live_buffers(ctx))
    assert max(live) == min(live), f"live GL buffers changed with frames: {live}"

    _frame(window, batcher, [])  # a frame that draws nothing through the batcher...
    batcher.begin_frame()  # ...then the next frame starts: every key goes, its lists kept one frame as spares
    assert batcher._sprite_lists == {} and batcher._sprite_pool == {}
    assert 0 < len(batcher._spare_lists) <= 12
    batcher.begin_frame()  # nobody took them: freed
    assert batcher._spare_lists == []
    assert _raw_live_buffers(ctx) == baseline, "freed there and then, not a frame later (no ctx.gc() of our own)"
    assert _live_buffers(ctx) == baseline, "dropped keys' buffers are freed by ctx.gc(), without gc.collect()"

    t = arcade.Texture(Image.new("RGBA", (4, 4), (9, 9, 9, 255)), hash="rp1-bounded-clear")
    u = arcade.Texture(Image.new("RGBA", (4, 4), (8, 8, 8, 255)), hash="rp1-bounded-clear-u")
    _frame(window, batcher, [_cmd(t, 10, 10), _cmd(u, 12, 12)])
    _frame(window, batcher, [_cmd(t, 10, 10), _cmd(t, 12, 12)])
    _frame(window, batcher, [_cmd(t, 10, 10), _cmd(t, 12, 12)])  # u's list is now a spare, holding its sprite
    assert len(batcher._spare_lists) == 1 and _live_buffers(ctx) > baseline
    assert batcher.clear_sprite_cache() >= 2
    assert batcher._sprite_lists == {} and batcher._sprite_pool == {} and batcher._spare_lists == []
    assert _raw_live_buffers(ctx) == baseline, "clear_sprite_cache() frees every buffer there and then"
    assert _live_buffers(ctx) == baseline, "clear_sprite_cache() frees every buffer"


def test_a_lone_dropped_list_frees_its_buffers_there_and_then(window: Any) -> None:
    """One key's list, dropped alone, is the last object ctx.gc() deletes: its buffers must still go at once."""
    import gc

    from PIL import Image

    from engine.render_queue_arcade import ArcadeSpriteBatcher

    ctx = window.ctx
    gc.collect()
    baseline = _live_buffers(ctx)
    batcher = ArcadeSpriteBatcher(window)
    t = optional_arcade.arcade.Texture(Image.new("RGBA", (4, 4), (5, 6, 7, 255)), hash="rp1-lone")
    _frame(window, batcher, [_cmd(t, 10, 10)])
    assert _live_buffers(ctx) > baseline  # (and nothing else left queued for the pass that frees the list)
    batcher.begin_frame()  # the last frame drew it: kept
    batcher.begin_frame()  # undrawn: its one list becomes a spare
    assert len(batcher._spare_lists) == 1 and not ctx.objects
    batcher.begin_frame()  # nobody took it: freed
    assert batcher._spare_lists == []
    assert _raw_live_buffers(ctx) == baseline, "a lone dropped list frees its buffers there and then"


def test_additive_batch_brightens_and_normal_after_it_replaces(window: Any, textures: dict[str, Any]) -> None:
    """An additive batch adds dst + src*alpha (arcade's SpriteList.draw sets its own blend function, so the context
    state alone is not enough); a normal batch drawn after it blends normally again."""
    from PIL import Image

    arcade = optional_arcade.arcade
    base = arcade.Texture(Image.new("RGBA", (8, 8), (100, 0, 0, 255)), hash="add-base")
    add = arcade.Texture(Image.new("RGBA", (8, 8), (0, 100, 0, 255)), hash="add-src")
    from engine.render_queue_arcade import ArcadeSpriteBatcher

    batcher = ArcadeSpriteBatcher(window)
    reds = [_cmd(base, x, x) for x in (20, 40, 60)]
    image = _frame(window, batcher, reds + [_cmd(add, 20, 20, blend="additive"),
                                            _cmd(add, 40, 40, alpha=128, blend="additive"),
                                            _cmd(textures["blue"], 60, 60)])
    assert _pixel(image, 20, 20) == (100, 100, 0, 255)  # alpha 255: a full add to the red under it
    r, g, b, _a = _pixel(image, 40, 40)  # alpha 128: dst + src * alpha (arcade's own BLEND_ADDITIVE ignores alpha)
    assert (r, b) == (100, 0) and abs(g - 50) <= 1
    # normal again after the additive batches: blue replaces the red (still additive it would be (100, 0, 255))
    assert _pixel(image, 60, 60) == (0, 0, 255, 255)


def test_legacy_particle_draw_additive_brightens(window: Any) -> None:
    """ParticleManager.draw without a render queue: its additive group adds to what is under it (same arcade
    blend_function reset as the render queue)."""
    from types import SimpleNamespace

    from PIL import Image

    from engine.particles import ParticleManager

    arcade = optional_arcade.arcade
    red = arcade.Texture(Image.new("RGBA", (8, 8), (100, 0, 0, 255)), hash="pm-red")
    green = arcade.Texture(Image.new("RGBA", (8, 8), (0, 100, 0, 255)), hash="pm-green")
    manager = ParticleManager(window)
    manager.system.particles = [SimpleNamespace(additive=False)] * 2 + [SimpleNamespace(additive=True)] * 2
    faded = arcade.Sprite(green, center_x=40, center_y=40)
    faded.alpha = 128
    manager._sprites = [arcade.Sprite(red, center_x=20, center_y=20), arcade.Sprite(red, center_x=40, center_y=40),
                        arcade.Sprite(green, center_x=20, center_y=20), faded]
    manager.particles.extend(manager._sprites)
    window.clear(color=BACKGROUND)
    window.default_camera.use()
    manager.draw()
    image = arcade.get_image(0, 0, SIZE, SIZE).convert("RGBA")
    assert _pixel(image, 20, 20) == (100, 100, 0, 255)
    r, g, b, _a = _pixel(image, 40, 40)  # a fading particle adds less (dst + src * alpha)
    assert (r, b) == (100, 0) and abs(g - 50) <= 1
