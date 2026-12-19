"""C-12 / #422 F12: an HD-2D room's shadow maps are made together or not at all. A framebuffer the GPU refuses, for the
sun's map or for the lamps' after the sun's was made, left its textures unrecorded (never deleted), or the sun's map
set and the lamps' None for good (only a missing sun map was retried): the lamps' shadows were silently off. Now what
the failed attempt made is deleted, both maps stay None so the next frame tries again, and the renderer's stats say
why. A stand-in GL context, no window."""

from __future__ import annotations

from typing import Any

import pytest

from engine.hd2d.lighting import Lighting
from engine.hd2d.settings import Hd2dSettings, PointLight

pytestmark = pytest.mark.fast


class _Obj:
    def __init__(self, kind: str, size: tuple[int, int] = (1, 1)) -> None:
        self.kind, self.size, self.deleted = kind, size, False

    def delete(self) -> None:
        self.deleted = True


class _Ctx:
    NEAREST = 0

    def __init__(self, refuse: set[int]) -> None:
        self.refuse, self.made, self.framebuffers = refuse, [], 0

    def _new(self, kind: str, size: tuple[int, int] = (1, 1)) -> _Obj:
        obj = _Obj(kind, size)
        self.made.append(obj)
        return obj

    def program(self, **_kw: Any) -> _Obj:
        return _Obj("program")

    def depth_texture(self, size: tuple[int, int]) -> _Obj:
        return self._new("depth", size)

    def texture(self, size: tuple[int, int], **_kw: Any) -> _Obj:
        return self._new("colour", size)

    def framebuffer(self, **_kw: Any) -> _Obj:
        self.framebuffers += 1
        if self.framebuffers in self.refuse:
            raise RuntimeError("injected: framebuffer refused")
        return self._new("fbo")


def _lighting(ctx: _Ctx) -> Lighting:
    lamp = PointLight(x=64.0, y=64.0, elevation=48.0, radius=160.0, color=(1.0, 1.0, 1.0))
    return Lighting(ctx, None, Hd2dSettings(lights=(lamp,), shadow_resolution=256), (0.0, 0.0, 0.0), (4.0, 4.0, 2.0))


@pytest.mark.parametrize("refused", [1, 2], ids=["the sun's map", "the lamps' map, after the sun's"])
def test_a_refused_framebuffer_leaves_no_map_and_nothing_undeleted(refused: int) -> None:
    ctx = _Ctx({refused})
    lighting = _lighting(ctx)
    assert lighting.point_rows == 1
    with pytest.raises(RuntimeError, match="injected"):
        lighting._maps()
    assert (lighting.sun_map, lighting.sun_fbo, lighting.point_map, lighting.point_fbo) == (None, None, None, None)
    assert ctx.made and all(obj.deleted for obj in ctx.made), "every texture and framebuffer it made is deleted"
    assert lighting._targets == [] and lighting.maps_error == "the GPU couldn't make the shadow maps"

    ctx.refuse = set()  # the next frame tries both again
    lighting._maps()
    assert lighting.sun_map is not None and lighting.point_map is not None and lighting.maps_error is None
    assert len(lighting._targets) == 6 and not any(obj.deleted for obj in lighting._targets)
    lighting.release()
    assert all(obj.deleted for obj in ctx.made)
