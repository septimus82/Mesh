"""Between the game's picture and its characters: where a place shows on screen, and whose picture is under the mouse.

For games that are played with the mouse (click a character to target it) or draw something over a character (a name,
a health bar, a damage number). Works in 2D rooms (through the camera) and in HD-2D rooms (through the picture last
drawn: the game camera's view, the characters' upright billboards as the renderer stands them up). Screen points are
window px, y up, as the mouse's are.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.world import elevation_of
from engine.physics_model import feet_line, feet_y

PICK_PAD = 6.0  # px of grace round a picture: small characters are easy to click


def _hd2d(window: Any) -> Any | None:
    renderer = getattr(window, "hd2d_renderer", None)
    return renderer if renderer is not None and getattr(renderer, "last_vp", None) is not None else None


def _project(window: Any, vp: Any, p: tuple[float, float, float]) -> tuple[float, float, float] | None:
    x, y, _z, w = (vp[i][0] * p[0] + vp[i][1] * p[1] + vp[i][2] * p[2] + vp[i][3] for i in range(4))
    if w <= 1e-6:  # (behind the camera)
        return None
    return (x / w * 0.5 + 0.5) * window.width, (y / w * 0.5 + 0.5) * window.height, w


def screen_rect(window: Any, sprite: Any) -> tuple[float, float, float, float] | None:
    """``sprite``'s picture on screen: left, bottom, right, top; None when it isn't in front of the camera."""
    renderer = _hd2d(window)
    if renderer is None:
        corners = [_to_screen_2d(window, x, y) for x in (sprite.left, sprite.right) for y in (sprite.bottom, sprite.top)]
        pts = [c for c in corners if c is not None]
    else:
        from engine.hd2d.camera import billboard_cos, body_corners  # noqa: PLC0415  # (only HD-2D rooms need it)

        line = feet_line(sprite)
        below = line.below / PIXELS_PER_METRE / billboard_cos(renderer.camera.pitch) if line is not None else 0.0
        shown = body_corners(sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE, elevation_of(sprite) - below,
                             abs(sprite.width) / PIXELS_PER_METRE, abs(sprite.height) / PIXELS_PER_METRE, renderer.camera)
        pts = [(p[0], p[1]) for c in shown if (p := _project(window, renderer.last_vp, c)) is not None]
    if len(pts) < 4:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _to_screen_2d(window: Any, x: float, y: float) -> tuple[float, float] | None:
    project = getattr(getattr(window, "camera", None), "project", None)
    if not callable(project):
        return None
    p = project((x, y))
    return float(p[0]), float(p[1])


def _nearness(window: Any, sprite: Any) -> float:
    """Smaller is nearer the viewer: along the view in HD-2D, the lower feet in 2D."""
    renderer = _hd2d(window)
    if renderer is None:
        return float(sprite.bottom)
    p = _project(window, renderer.last_vp, (sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE,
                                            elevation_of(sprite)))
    return p[2] if p is not None else float("inf")


def sprite_at(window: Any, x: float, y: float, sprites: Iterable[Any], pad: float = PICK_PAD) -> Any | None:
    """The nearest of ``sprites`` whose picture (grown by ``pad`` px) is under the screen point (x, y): one directly
    under it before one only within the pad."""
    best: tuple[tuple[bool, float], Any] | None = None
    for s in sprites:
        rect = screen_rect(window, s)
        if rect is None:
            continue
        left, bottom, right, top = rect
        if not (left - pad <= x <= right + pad and bottom - pad <= y <= top + pad):
            continue
        key = (not (left <= x <= right and bottom <= y <= top), _nearness(window, s))
        if best is None or key < best[0]:
            best = (key, s)
    return best[1] if best else None
