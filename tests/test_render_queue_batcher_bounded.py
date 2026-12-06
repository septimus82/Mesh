"""RF-2: the 2D render-queue batcher keeps lists and pooled sprites only for what the last frame drew.

Headless: ``SpriteList.draw`` is replaced by a recorder, so no GL context is needed.
"""

from __future__ import annotations

import gc
import weakref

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
        self._events.append(("blend", "additive" if value == arcade.gl.BLEND_ADDITIVE else "normal"))


class _Window:
    def __init__(self, events: list) -> None:
        self.ctx = _Ctx(events)


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> list:
    recorded: list = []

    def _draw(self, **_kw) -> None:  # noqa: ANN001
        recorded.append(("draw", [(s.texture, s.center_x, s.center_y, s.alpha) for s in self.sprite_list]))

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
        ("draw", [(a, 1.0, 2.0, 255), (a, 2.0, 3.0, 255)]),
        ("draw", [(b, 3.0, 4.0, 255)]),
        ("draw", [(a, 4.0, 5.0, 100)]),
    ]
    expected_particles = [
        ("draw", [(spark, 6.0, 7.0, 255)]),
        ("blend", "additive"),
        ("draw", [(spark, 7.0, 8.0, 255)]),
        ("blend", "normal"),
        ("draw", [(spark, 8.0, 9.0, 255)]),
    ]
    with_c = expected_scene + [("draw", [(c, 5.0, 6.0, 255)])] + expected_particles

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
