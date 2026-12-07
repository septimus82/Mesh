"""R-P1 review B1: a key drawn every frame never piles up pooled sprites, nor the textures of the keys they came from.

A list taken from another key sheds that key's surplus sprites into the taker's pool. Here a 100-sprite batch changes
texture every frame while key B, drawn every frame, splits into two runs on odd frames, so B repeatedly takes the big
dropped list and sheds 99 sprites. Headless: ``SpriteList.draw`` is a no-op, so no GL context is needed.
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


class _Window:
    ctx = None  # (no context: the batcher's blend switching does nothing)


def _texture(tag: tuple) -> Texture:
    return Texture(Image.new("RGBA", (4, 4), (*tag, 255)))


def _cmd(texture: Texture, x: float) -> DrawSpriteCmd:
    return DrawSpriteCmd(texture_key=("texture_id", id(texture)), texture=texture, x=x, y=x, scale=1.0, alpha=255,
                         rotation=0.0, layer=0)


def test_a_small_key_taking_big_lists_keeps_its_pool_and_old_textures_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(arcade.SpriteList, "draw", lambda self, **_kw: None)
    batcher = ArcadeSpriteBatcher(_Window())
    queue = SpriteRenderQueue(batcher)
    b, between = _texture((1, 1, 1)), _texture((2, 2, 2))
    dropped = []
    for frame in range(60):
        big = _texture((4, frame, 0))  # a new texture each frame (an animation step, a particle burst)
        dropped.append(weakref.ref(big))
        queue.begin_frame()
        for i in range(100):
            queue.submit(_cmd(big, i))
        queue.submit(_cmd(b, 500))
        if frame % 2:  # something passes between B's sprites: B makes two batches and needs a second list
            queue.submit(_cmd(between, 501))
            queue.submit(_cmd(b, 502))
        queue.flush()
        del big
        # one frame's shedding: B's second run and the key between may each take a dropped 100-sprite list
        assert sum(len(pool) for pool in batcher._sprite_pool.values()) <= 2 * 99, f"frame {frame}: pool grew"
    queue.begin_frame()
    gc.collect()
    assert sum(len(pool) for pool in batcher._sprite_pool.values()) == 0
    assert sum(1 for ref in dropped if ref() is not None) <= 3, "dropped textures kept alive by pooled sprites"
