"""An HD-2D room's distant backdrop (E42, #806): a panorama picture drawn behind everything, in the game and in Mesh
Studio's view, where the room's ``sky`` colour showed before.

    "settings": {"hd2d": {"backdrop": {"image": "assets/backdrops/coast.png", "span": 24.3, "horizon": 0.4,
                                        "tint": "#ffffff"}}}

- No ``backdrop`` block: **off**, the ``sky`` colour behind everything as before.
- ``image`` (required): a project-relative picture (as the ground's texture). Its middle faces north, where the game's
  camera looks.
- ``span`` (degrees, more than 0, at most 360; default: the game's view): how far round the camera the picture's width
  reaches. By default it is the turn the room's game camera (``settings.hd2d.camera``: its ``pitch`` and ``fov``)
  covers across the middle of a 16:9 screen (``default_span``), so the picture's width exactly fills the game's
  screen. It repeats every ``span`` degrees round, so a camera that turns far enough (Studio's) sees it again, with a
  seam where its edges meet unless it is drawn to wrap.
- ``horizon`` (a row of the picture: 0 its top, 1 its bottom, and beyond either; default: none): the row that sits on
  the world's horizon, for a picture that has a horizon of its own (a reveal shot lowering the camera to it). Without
  it the picture's middle row sits at the middle of the game camera's view (its ``pitch`` below the horizon), so a
  16:9 picture fills the game's screen with no tuning: its width exactly, its height all but slivers at the top
  corners and the bottom edge (a perspective screen is not a Mercator one: 1.4% of the screen at the outdoor preset,
  3.6% at the indoor one). A 3:2 picture (a little taller) covers the whole screen at every preset.
- ``tint`` ("#rrggbb", default white): multiplies the picture's colours (a dusk or night version of a day picture).

How it is drawn: as if infinitely far (``texel``). Turning the camera (its yaw) scrolls it; it is fixed to the world,
not to the screen, so moving the camera doesn't move it and tilting the camera moves it up and down. It is placed by
the room's game camera as authored, never by the camera as it is now: a game that tilts its camera up at run time (a
reveal from the authored 30 degrees to 26) sees the picture lower on screen and the sky colour above it, as the world
itself moves. For that, draw it taller than 16:9 (it grows up and down from its middle row: more sky at the top), or
set ``horizon``. Its rows go down as Mercator's do (the asinh of the view direction's slope), so its pixels are square
on screen in the middle of any view, at any pitch. Drawn hard (nearest): a picture as many pixels wide as the game's
screen draws about one picture pixel per screen pixel at the default span. A flat (orthographic) camera sees it as
the same camera with perspective would. Where the picture is transparent, and above and below it, the ``sky`` colour
shows.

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

GAME_ASPECT = 16 / 9  # the screen the default span fills
HORIZON = (-10.0, 10.0)  # how far outside the picture its horizon row may be named
FLAT = 1e-4  # the horizontal length a straight-up or straight-down view direction is given (the shader's too)
WHITE = (1.0, 1.0, 1.0)


class BackdropError(ValueError):
    """A room's ``settings.hd2d.backdrop`` can't be used."""


@dataclass(frozen=True)
class Backdrop:
    image: str  # project-relative, '/' separators
    span: float | None = None  # degrees; None: the game camera's view (default_span)
    horizon: float | None = None  # the picture's row on the world's horizon; None: its middle at the view's centre
    tint: tuple[float, float, float] = WHITE


def default_span(pitch: float, fov: float, aspect: float = GAME_ASPECT) -> float:
    """The turn (degrees) a camera ``pitch`` degrees down with a vertical ``fov`` covers across the middle row of an
    ``aspect`` screen: the picture's width at the default span, end to end across the game's screen."""
    half_w = math.tan(math.radians(fov) / 2) * aspect
    return 2.0 * math.degrees(math.atan2(half_w, math.cos(math.radians(pitch))))


def layout(backdrop: Backdrop, size: tuple[int, int], pitch: float, fov: float) -> tuple[float, float]:
    """(span in degrees, the picture's row on the world's horizon) for a picture ``size`` (width, height) pixels in a
    room whose game camera is ``pitch`` degrees down with a vertical ``fov``: the room's own, else the defaults (the
    game's view across; the middle row at the view's centre, ``pitch`` below the horizon)."""
    span = backdrop.span if backdrop.span is not None else default_span(pitch, fov)
    if backdrop.horizon is not None:
        return span, backdrop.horizon
    # (the view's centre is asinh(tan(pitch)) Mercator units below the horizon; the picture's rows per unit: its
    # height in spans, as its pixels are square)
    return span, 0.5 - math.asinh(math.tan(math.radians(pitch))) * size[0] / size[1] / math.radians(span)


def texel(direction: tuple[float, float, float], size: tuple[int, int], span: float,
          horizon: float) -> tuple[float, float] | None:
    """Where a view direction (x east, y north, z up) meets the picture (``size`` its width and height in pixels; it
    covers ``span`` degrees across, row ``horizon`` on the world's horizon): (u, t), u 0..1 across (north at its middle,
    turning clockwise, wrapping every ``span``), t 0..1 down from its top row (Mercator: the asinh of the direction's
    slope, so its pixels are square on screen); None above or below it (the sky colour). The shader's, per pixel."""
    x, y, z = direction
    across = max(math.hypot(x, y), FLAT)
    width = math.radians(span)
    u = (math.atan2(x, y) / width + 0.5) % 1.0
    t = horizon - size[0] / size[1] * math.asinh(z / across) / width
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
uniform float u_span; uniform float u_horizon; uniform float u_ratio; uniform vec3 u_tint; uniform vec3 u_sky;
in vec2 v_uv;
layout(location = 0) out vec4 f_color; layout(location = 1) out vec4 f_emit;
void main() {
    vec2 n = v_uv * 2.0 - 1.0;
    vec3 d = u_f + u_s * n.x * u_half.x + u_u * n.y * u_half.y;
    float across = max(length(d.xy), 1e-4);  // (FLAT)
    float t = u_horizon - u_ratio * asinh(d.z / across) / u_span;  // (u_span in radians)
    if (t < 0.0 || t > 1.0) discard;  // above or below the picture: the sky colour the frame was cleared to
    vec4 c = texture(u_tex, vec2(fract(atan(d.x, d.y) / u_span + 0.5), t));
    f_color = vec4(mix(u_sky, c.rgb * u_tint, c.a), 1.0);
    f_emit = vec4(0.0, 0.0, 0.0, 1.0);
}
"""


def _number(raw: dict[str, Any], key: str, where: str) -> float:
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise BackdropError(f"{where}.{key} must be a number (got {value!r})")
    return float(value)


def parse_backdrop(raw: Any) -> Backdrop | None:
    """``settings.hd2d.backdrop`` as Backdrop (None: no block, off). Raises BackdropError naming the bad key."""
    if raw is None:
        return None
    where = "settings.hd2d.backdrop"
    if not isinstance(raw, dict):
        raise BackdropError(f"{where} must be an object (got {type(raw).__name__})")
    unknown = set(raw) - {"image", "span", "horizon", "tint"}
    if unknown:
        raise BackdropError(f"{where} has unknown keys: {', '.join(sorted(map(str, unknown)))}")
    from engine.hd2d.settings import Hd2dSettingsError, asset_path, rgb  # noqa: PLC0415

    try:
        image = asset_path(raw.get("image"), f"{where}.image")
    except Hd2dSettingsError as exc:
        raise BackdropError(str(exc)) from exc
    span = horizon = None
    if "span" in raw:
        span = _number(raw, "span", where)
        if not 0.0 < span <= 360.0:
            raise BackdropError(f"{where}.span must be more than 0 and at most 360 degrees (got {raw['span']!r})")
    if "horizon" in raw:
        horizon = _number(raw, "horizon", where)
        if not HORIZON[0] <= horizon <= HORIZON[1]:
            raise BackdropError(f"{where}.horizon must be a row from {HORIZON[0]:g} to {HORIZON[1]:g} (0 the top, 1 "
                                f"the bottom; got {raw['horizon']!r})")
    tint = WHITE
    if "tint" in raw:
        read = rgb(raw["tint"]) if isinstance(raw["tint"], (str, list, tuple)) else None
        if read is None:
            raise BackdropError(f"{where}.tint must be a colour like #ffd0a0 (got {raw['tint']!r})")
        tint = read
    return Backdrop(image, span, horizon, tint)


def stored(backdrop: Backdrop | None) -> dict[str, Any] | None:
    """What the scene keeps: None (no key: off), else the image and only the values the room sets itself."""
    if backdrop is None:
        return None
    from engine.hd2d.haze import hex_color  # noqa: PLC0415

    out: dict[str, Any] = {"image": backdrop.image}
    if backdrop.span is not None:
        out["span"] = backdrop.span
    if backdrop.horizon is not None:
        out["horizon"] = backdrop.horizon
    if hex_color(backdrop.tint) != "#ffffff":
        out["tint"] = hex_color(backdrop.tint)
    return out


__all__ = ["BACKDROP_FS", "Backdrop", "BackdropError", "default_span", "layout", "parse_backdrop", "stored", "texel",
           "view_direction"]
