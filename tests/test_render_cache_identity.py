"""RF-1: two render caches that keyed on id() hand a dead object's entry to a new object at the same address.

- HD-2D sprite textures (Hd2dRenderer._sprite_texture): a Texture that dies mid-room (a blended animation frame)
  and a new Texture given its address got the dead one's GL picture, in the billboard and sun-shadow passes.
- Lamp character-shadow heights (light_compositor.character_shadows): a new character at a reused address took the
  old one's shadow height (LightManager lives per window; the cache survived room changes).

Both now key on the object itself, held weakly. ``id`` is forced to one value for every object, so the tests don't
depend on CPython reusing an address. No GPU: the GL context is a stub."""

from __future__ import annotations

import gc
import weakref
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from arcade import Sprite, Texture
from PIL import Image

from engine.hd2d import renderer as R
from engine.lighting import LightManager
from engine.lighting import light_compositor as LC
from engine.lighting.static_light_builder import rebuild_static_and_dynamic_lights

# (it imports arcade, which the fast tier blocks: tests/conftest.py MESH_TEST_BLOCK_ARCADE)
pytestmark = pytest.mark.integration


class _GlTexture:
    """A stub GL texture: the pixels it was given."""

    def __init__(self, data: bytes) -> None:
        self.data = data


class _Ctx:
    NEAREST = 0

    def __init__(self) -> None:
        self.made: list[weakref.ref[_GlTexture]] = []

    def texture(self, size: Any, components: int, data: bytes, filter: Any) -> _GlTexture:  # noqa: A002
        gl = _GlTexture(bytes(data))
        self.made.append(weakref.ref(gl))
        return gl


def _texture(colour: tuple[int, int, int, int], size: tuple[int, int] = (8, 8)) -> Texture:
    return Texture(Image.new("RGBA", size, colour))


def _picture(stub: Any, texture: Texture) -> bytes:
    return cast(_GlTexture, R.Hd2dRenderer._sprite_texture(stub, texture)).data


RED, BLUE = (255, 0, 0, 255), (0, 0, 255, 255)


def test_textures_sharing_an_id_each_get_their_own_gl_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(R, "id", lambda _obj: 1, raising=False)  # every object at "one address"
    stub = SimpleNamespace(ctx=_Ctx(), _sprite_textures={})
    red, blue = _texture(RED), _texture(BLUE)
    assert _picture(stub, red) == red.image.tobytes()
    assert _picture(stub, blue) == blue.image.tobytes()  # (was red's picture)
    assert _picture(stub, red) == red.image.tobytes()
    assert len(stub.ctx.made) == 2  # one upload per Texture, reused after


def test_short_lived_textures_do_not_pile_up_gl_pictures() -> None:
    stub = SimpleNamespace(ctx=_Ctx(), _sprite_textures=weakref.WeakKeyDictionary())
    keep = _texture(RED)
    kept = R.Hd2dRenderer._sprite_texture(stub, keep)
    for i in range(300):  # a new Texture each frame (a blend), dropped the next
        frame = _texture((i % 256, 0, 255 - i % 256, 255))
        assert _picture(stub, frame) == frame.image.tobytes()
        del frame
    gc.collect()
    assert list(stub._sprite_textures.keys()) == [keep]
    assert R.Hd2dRenderer._sprite_texture(stub, keep) is kept  # a long-lived Texture keeps its one upload
    alive = [ref for ref in stub.ctx.made if ref() is not None]
    assert alive == [stub.ctx.made[0]]  # the dropped pictures are left to arcade's context_gc queue


def _character(colour_rows: int) -> Sprite:
    """A character whose picture is opaque for its top ``colour_rows`` rows of 32 (its shadow height)."""
    image = Image.new("RGBA", (16, 32), (0, 0, 0, 0))
    image.paste((200, 100, 50, 255), (0, 0, 16, colour_rows))
    sprite = Sprite(Texture(image))
    sprite.mesh_entity_data = {"tag": "npc"}  # type: ignore[attr-defined]
    return sprite


def _heights(manager: LightManager, sprite: Sprite) -> list[float]:
    atlas = SimpleNamespace(get_texture_region_info=lambda _name: SimpleNamespace(texture_coordinates=(0, 0, 1, 0, 0, 1, 1, 1)))
    window = SimpleNamespace(scene_controller=SimpleNamespace(all_sprites=[sprite]))
    return [shadow.height for shadow in LC.character_shadows(manager, window, atlas)]


def test_a_new_character_after_a_lights_rebuild_takes_its_own_shadow_height(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(LC, "id", lambda _obj: 1, raising=False)  # every sprite at "one address"
    manager = LightManager(MagicMock(), enabled=False)
    old = _character(30)
    assert _heights(manager, old) == [30.0]
    rebuild_static_and_dynamic_lights(manager)  # the next room's lights
    new = _character(10)
    assert _heights(manager, new) == [10.0]  # (was the old character's 30)
    assert _heights(manager, old) == [30.0]  # each keeps its own, once measured
    del old
    gc.collect()
    assert list(manager._character_heights.keys()) == [new]  # a gone character's height goes with it
