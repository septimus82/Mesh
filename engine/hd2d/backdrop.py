"""An HD-2D room's distant backdrop (E42, #806): a panorama picture drawn behind everything, in the game and in Mesh
Studio's view, where the room's ``sky`` colour showed before.

    "settings": {"hd2d": {"backdrop": {"image": "assets/backdrops/coast.png", "repeat": 1, "horizon": 0.5,
                                        "tint": "#ffffff"}}}

- No ``backdrop`` block: **off**, the ``sky`` colour behind everything as before.
- ``image`` (required): a project-relative picture (as the ground's texture). Its middle is north, where the game's
  camera looks; its left and right edges meet behind (south), so only a camera that turns all the way round (Studio's)
  needs it to wrap seamlessly.
- ``repeat`` (whole number 1-64, default 1): how many times the picture goes round a full turn of the camera. It also
  sets how big it looks: a camera seeing W degrees across (its ``fov`` x the picture's aspect: the outdoor preset's 12
  degrees tall is about 21 across at 16:9) sees about ``repeat`` x W / 360 of its width, and its pixels stay square: a
  bigger ``repeat`` shows more of it, in smaller pixels (at 21 degrees across, ``repeat`` 17 fits its whole width).
- ``horizon`` (0-1, default 0.5): which of its rows, from the top (0) to the bottom (1), sits on the horizon. The game's
  camera looks down, so what it sees past the room's edge is the picture just *below* that row: put distant sea, hills
  or treetops there; what is above it shows when the camera is lowered (a reveal shot).
- ``tint`` ("#rrggbb", default white): multiplies the picture's colours (a dusk or night version of a day picture).

How it is drawn: as if infinitely far, round the camera on a cylinder (``texel``): turning the camera (its yaw)
scrolls it, tilting the camera (its pitch) moves it up and down so its horizon row stays on the world's horizon, and
moving the camera doesn't move it at all. Its pixels are square on the cylinder (a full turn is ``repeat`` x its width
in pixels, its height in the same pixels), drawn hard (nearest). A flat (orthographic) camera sees it as the same
camera with perspective would. Where the picture is transparent, and above and below it, the ``sky`` colour shows.

It is part of the room's backdrop, not its scenery: drawn without depth (nothing can stand behind it), so the haze
leaves it as it is (it is already as far as the creator painted it) and the depth of field blurs it as the farthest
thing there is. The colour grade and vignette apply (they are the whole picture's). It isn't lit by the room's sun or
lamps (use ``tint``) and never glows (no bloom). Water reflecting the frame reflects it; ``water_reflections: "sky"``
still reflects the ``sky`` colour.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

TAU = 2.0 * math.pi
REPEAT = (1, 64)
DEFAULT_HORIZON = 0.5
FLAT = 1e-4  # the horizontal length a straight-up or straight-down view direction is given (the shader's too)
WHITE = (1.0, 1.0, 1.0)


class BackdropError(ValueError):
    """A room's ``settings.hd2d.backdrop`` can't be used."""


@dataclass(frozen=True)
class Backdrop:
    image: str  # project-relative, '/' separators
    repeat: int = 1
    horizon: float = DEFAULT_HORIZON
    tint: tuple[float, float, float] = WHITE


def texel(direction: tuple[float, float, float], size: tuple[int, int], repeat: int,
          horizon: float) -> tuple[float, float] | None:
    """Where a view direction (x east, y north, z up) meets the picture (``size`` its width and height in pixels):
    (u, t), u 0..1 across (north at its middle, turning clockwise: east three quarters of the way at ``repeat`` 1), t
    0..1 down from its top row; None above or below it (the sky colour). What the shader computes per pixel."""
    x, y, z = direction
    flat = max(math.hypot(x, y), FLAT)
    u = (math.atan2(x, y) / TAU * repeat + 0.5) % 1.0
    t = horizon - size[0] / size[1] * repeat * (z / flat) / TAU
    return (u, t) if 0.0 <= t <= 1.0 else None


def view_direction(basis: tuple[Any, Any, Any], half: tuple[float, float], ndc: tuple[float, float]
                   ) -> tuple[float, float, float]:
    """The (unnormalised) direction through a point of the picture (-1..1 across and up): the camera's forward, right
    and up (``Camera.basis``) and the half-width and half-height of its view at distance 1. The shader's."""
    f, s, u = basis
    return tuple(f[i] + s[i] * ndc[0] * half[0] + u[i] * ndc[1] * half[1] for i in range(3))


BACKDROP_FS = """
#version 330
uniform sampler2D u_tex; uniform vec3 u_f; uniform vec3 u_s; uniform vec3 u_u; uniform vec2 u_half;
uniform float u_repeat; uniform float u_horizon; uniform float u_ratio; uniform vec3 u_tint; uniform vec3 u_sky;
in vec2 v_uv;
layout(location = 0) out vec4 f_color; layout(location = 1) out vec4 f_emit;
void main() {
    vec2 n = v_uv * 2.0 - 1.0;
    vec3 d = u_f + u_s * n.x * u_half.x + u_u * n.y * u_half.y;
    float across = max(length(d.xy), 1e-4);  // (FLAT)
    float t = u_horizon - u_ratio * u_repeat * (d.z / across) / 6.28318530718;
    if (t < 0.0 || t > 1.0) discard;  // above or below the picture: the sky colour the frame was cleared to
    vec4 c = texture(u_tex, vec2(fract(atan(d.x, d.y) / 6.28318530718 * u_repeat + 0.5), t));
    f_color = vec4(mix(u_sky, c.rgb * u_tint, c.a), 1.0);
    f_emit = vec4(0.0, 0.0, 0.0, 1.0);
}
"""


def _number(raw: dict[str, Any], key: str, lo: float, hi: float, where: str) -> float:
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not lo <= value <= hi:
        raise BackdropError(f"{where}.{key} must be a number from {lo:g} to {hi:g} (got {value!r})")
    return float(value)


def parse_backdrop(raw: Any) -> Backdrop | None:
    """``settings.hd2d.backdrop`` as Backdrop (None: no block, off). Raises BackdropError naming the bad key."""
    if raw is None:
        return None
    where = "settings.hd2d.backdrop"
    if not isinstance(raw, dict):
        raise BackdropError(f"{where} must be an object (got {type(raw).__name__})")
    unknown = set(raw) - {"image", "repeat", "horizon", "tint"}
    if unknown:
        raise BackdropError(f"{where} has unknown keys: {', '.join(sorted(map(str, unknown)))}")
    from engine.hd2d.settings import Hd2dSettingsError, asset_path, rgb  # noqa: PLC0415

    try:
        image = asset_path(raw.get("image"), f"{where}.image")
    except Hd2dSettingsError as exc:
        raise BackdropError(str(exc)) from exc
    repeat = raw.get("repeat", 1)
    if isinstance(repeat, bool) or not isinstance(repeat, int) or not REPEAT[0] <= repeat <= REPEAT[1]:
        raise BackdropError(f"{where}.repeat must be a whole number from {REPEAT[0]} to {REPEAT[1]} (got {repeat!r})")
    horizon = _number(raw, "horizon", 0.0, 1.0, where) if "horizon" in raw else DEFAULT_HORIZON
    tint = WHITE
    if "tint" in raw:
        read = rgb(raw["tint"]) if isinstance(raw["tint"], (str, list, tuple)) else None
        if read is None:
            raise BackdropError(f"{where}.tint must be a colour like #ffd0a0 (got {raw['tint']!r})")
        tint = read
    return Backdrop(image, repeat, horizon, tint)


def stored(backdrop: Backdrop | None) -> dict[str, Any] | None:
    """What the scene keeps: None (no key: off), else the image and only the values that differ from the defaults."""
    if backdrop is None:
        return None
    from engine.hd2d.haze import hex_color  # noqa: PLC0415

    out: dict[str, Any] = {"image": backdrop.image}
    if backdrop.repeat != 1:
        out["repeat"] = backdrop.repeat
    if backdrop.horizon != DEFAULT_HORIZON:
        out["horizon"] = backdrop.horizon
    if hex_color(backdrop.tint) != "#ffffff":
        out["tint"] = hex_color(backdrop.tint)
    return out


__all__ = ["BACKDROP_FS", "Backdrop", "BackdropError", "parse_backdrop", "stored", "texel", "view_direction"]
