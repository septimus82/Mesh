"""RF-2: the 2D render-queue batcher keeps lists and pooled sprites only for what the last frame drew.

Headless: ``SpriteList.draw`` is replaced by a recorder, so no GL context is needed.
"""

from __future__ import annotations

import gc
import weakref
from types import SimpleNamespace

import arcade
import PIL.Image as Image
import pytest
from arcade import Texture

from engine.render_queue import DrawSpriteCmd, SpriteRenderQueue
from engine.render_queue_arcade import ArcadeSpriteBatcher

pytestmark = [pytest.mark.integration]  # imports arcade, so it may not sit in the fast tier


class _Ctx:
    BLEND = "BLEND"

    def __init__(self, events: list) -> None:
        self._events = events
        self._blend = None

    def enable(self, _flag) -> None:  # noqa: ANN001
        pass

    @property
    def blend_func(self):  # noqa: ANN201
        return self._blend

    @blend_func.setter
    def blend_func(self, value) -> None:  # noqa: ANN001
        self._blend = value
        self._events.append(("blend", "additive" if value == (arcade.gl.SRC_ALPHA, arcade.gl.ONE) else "normal"))


class _Window:
    def __init__(self, events: list) -> None:
        self.ctx = _Ctx(events)


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list:
    recorded: list = []

    def _draw(self, **kw) -> None:  # noqa: ANN001
        # the blend a draw uses is the blend_function it is given (arcade sets its own; the context's is ignored)
        blend = "additive" if kw.get("blend_function") == (arcade.gl.SRC_ALPHA, arcade.gl.ONE) else "normal"
        recorded.append(("draw", blend, [(s.texture, s.center_x, s.center_y, s.alpha) for s in self.sprite_list]))

    monkeypatch.setattr(arcade.SpriteList, "draw", _draw)
    return recorded


def _texture(tag: tuple) -> Texture:
    return Texture(Image.new("RGBA", (4, 4), (*tag, 255)))


def _cmd(texture: Texture, x: float, *, layer: int = 0, blend: str = "normal", alpha: float = 255) -> DrawSpriteCmd:
    return DrawSpriteCmd(texture_key=("texture_id", id(texture)), texture=texture, x=x, y=x + 1, scale=1.0,
                         alpha=alpha, rotation=0.0, layer=layer, blend_mode=blend)


def test_lists_pools_and_old_textures_stay_bounded_across_rooms(events: list) -> None:
    batcher = ArcadeSpriteBatcher(_Window(events))
    queue = SpriteRenderQueue(batcher)
    old_refs = []
    for room in range(20):  # each "room" draws 30 textures nobody else holds
        textures = [_texture((room, i, 7)) for i in range(30)]
        if room < 19:
            old_refs.extend(weakref.ref(t) for t in textures)
        for _frame in range(3):
            queue.begin_frame()
            for i, t in enumerate(textures):
                queue.submit(_cmd(t, i))
            queue.flush()
            events.clear()  # the recorder must not be what keeps textures alive
        del textures
    queue.begin_frame()  # first frame of the last room's successor
    gc.collect()

    assert len(batcher._sprite_lists) <= 30
    assert sum(len(p) for p in batcher._sprite_pool.values()) <= 30
    assert sum(1 for r in old_refs if r() is not None) == 0

    queue.begin_frame()  # a frame that draws nothing through the queue (HD-2D room, main menu)
    assert batcher._sprite_lists == {}
    assert batcher._sprite_pool == {}


def test_frame_draw_order_and_contents_unchanged_and_steady_state_reuses_lists(events: list) -> None:
    batcher = ArcadeSpriteBatcher(_Window(events))
    queue = SpriteRenderQueue(batcher)
    a, b, c, spark = (_texture((n, 0, 0)) for n in range(4))

    def frame(include_c: bool) -> list:
        events.clear()
        queue.begin_frame()
        # scene flush: interleaved textures; only neighbours merge, so a, b, a stay three batches
        for cmd in (_cmd(a, 1), _cmd(a, 2), _cmd(b, 3), _cmd(a, 4, alpha=100)):
            queue.submit(cmd)
        if include_c:
            queue.submit(_cmd(c, 5))
        queue.flush()
        # particle flush in the same frame: normal, additive, normal at layer 1000
        for cmd in (_cmd(spark, 6, layer=1000), _cmd(spark, 7, layer=1000, blend="additive"),
                    _cmd(spark, 8, layer=1000)):
            queue.submit(cmd)
        queue.flush()
        return list(events)

    expected_scene = [
        ("draw", "normal", [(a, 1.0, 2.0, 255), (a, 2.0, 3.0, 255)]),
        ("draw", "normal", [(b, 3.0, 4.0, 255)]),
        ("draw", "normal", [(a, 4.0, 5.0, 100)]),
    ]
    expected_particles = [
        ("draw", "normal", [(spark, 6.0, 7.0, 255)]),
        ("draw", "additive", [(spark, 7.0, 8.0, 255)]),
        ("draw", "normal", [(spark, 8.0, 9.0, 255)]),
    ]
    with_c = expected_scene + [("draw", "normal", [(c, 5.0, 6.0, 255)])] + expected_particles

    assert frame(include_c=True) == with_c
    lists_before = dict(batcher._sprite_lists)
    sprites_before = {id(s) for pool in batcher._sprite_pool.values() for s in pool}

    assert frame(include_c=True) == with_c
    # steady state: both flushes' keys survive the frame boundary; same SpriteLists, same pooled sprites
    assert batcher._sprite_lists == lists_before
    assert all(batcher._sprite_lists[k] is v for k, v in lists_before.items())
    assert {id(s) for pool in batcher._sprite_pool.values() for s in pool} == sprites_before

    assert frame(include_c=False) == expected_scene + expected_particles
    queue.begin_frame()
    assert ("texture_id", id(c)) not in {k.texture_key for k in batcher._sprite_lists}
    assert ("texture_id", id(c)) not in {k.texture_key for k in batcher._sprite_pool}
    assert frame(include_c=True) == with_c  # a texture coming back is drawn exactly as before


def _studio_frame_self(window: object, mode: str) -> SimpleNamespace:
    """Just what Studio.on_draw touches besides the window; every panel/overlay draw is a no-op."""
    noop = lambda *a, **k: None  # noqa: E731
    return SimpleNamespace(
        mode=mode, window=window, hd2d=SimpleNamespace(active=False), ui=SimpleNamespace(draw=noop),
        play_ui=SimpleNamespace(draw=noop), _apply_camera=noop, _draw_canvas=noop, _draw_world_overlay=noop,
        _draw_panels=noop, _draw_scrollbars=noop, _draw_sheet=noop, _draw_import_preview=noop, _draw_previews=noop,
        _draw_tooltip=noop, _dump_layout=noop,
    )


class _StudioWindow:
    """A window whose scene draw flushes through the render queue, as scene_controller_parts/rendering.py does."""

    def __init__(self, events: list) -> None:
        noop = lambda *a, **k: None  # noqa: E731
        self.batcher = ArcadeSpriteBatcher(_Window(events))
        self.render_queue = SpriteRenderQueue(self.batcher)
        self.begin_frames = 0
        forward = self.render_queue.begin_frame

        def _counted_begin() -> None:
            self.begin_frames += 1
            forward()

        self.render_queue.begin_frame = _counted_begin
        self.camera_controller = SimpleNamespace(sync_gui_camera_to_window=noop, use_gui_camera=noop)
        self.camera = SimpleNamespace(use=noop)
        self.clear = noop
        self.lighting = None
        self.textures: list = []
        self.scene_controller = SimpleNamespace(draw=self._draw_scene)

    def _draw_scene(self) -> None:
        for i, t in enumerate(self.textures):
            self.render_queue.submit(_cmd(t, i))
        self.render_queue.flush()

    def on_draw(self) -> None:  # the game's draw (tick.on_draw) starts its own frame
        self.render_queue.begin_frame()
        self._draw_scene()


def test_studio_edit_mode_starts_one_render_frame_per_draw_and_stays_bounded(events: list) -> None:
    from engine.studio import Studio

    window = _StudioWindow(events)
    studio = _studio_frame_self(window, "edit")
    old_refs = []
    for room in range(20):  # a creator switching rooms in edit mode; the game's own draw never runs
        window.textures = [_texture((room, i, 9)) for i in range(30)]
        if room < 19:
            old_refs.extend(weakref.ref(t) for t in window.textures)
        for _frame in range(3):
            assert Studio.on_draw(studio) is True
            events.clear()
    window.textures = []
    assert Studio.on_draw(studio) is True
    gc.collect()

    assert len(window.batcher._sprite_lists) <= 30
    assert sum(len(p) for p in window.batcher._sprite_pool.values()) <= 30
    assert sum(1 for r in old_refs if r() is not None) == 0
    assert window.begin_frames == 20 * 3 + 1


def test_studio_play_mode_does_not_start_a_second_render_frame(events: list) -> None:
    from engine.studio import Studio

    window = _StudioWindow(events)
    window.textures = [_texture((1, 2, 3))]
    studio = _studio_frame_self(window, "play")
    for _ in range(3):
        assert Studio.on_draw(studio) is True  # play mode draws through type(window).on_draw, which begins the frame
    assert window.begin_frames == 3


@pytest.mark.parametrize("window", [SimpleNamespace(ctx=SimpleNamespace()), SimpleNamespace()], ids=["no-blend_func", "no-ctx"])
def test_additive_unavailable_draws_normal_and_warns_once(window: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture[str]) -> None:
    from engine.particles import ParticleManager

    blends: list = []
    monkeypatch.setattr(arcade.SpriteList, "draw", lambda self, **kw: blends.append(kw.get("blend_function", "missing")))
    tex = _texture((1, 2, 3))
    queue = SpriteRenderQueue(ArcadeSpriteBatcher(window))
    manager = ParticleManager(window)
    manager.system.particles = [SimpleNamespace(additive=True)]
    manager._sprites = [arcade.Sprite(tex)]
    manager.particles.extend(manager._sprites)
    for _ in range(3):
        queue.begin_frame()
        queue.submit(_cmd(tex, 1, blend="additive"))
        queue.flush()
        manager.draw()
    assert blends == [None] * 6  # three frames: the queue's additive batch, then the particles' additive group
    out = capsys.readouterr().out
    assert out.count("[Mesh][RenderQueue] WARNING: additive blend unavailable") == 1
    assert out.count("[Mesh][Particles] WARNING: additive blend unavailable") == 1
