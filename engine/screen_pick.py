"""Where a sprite shows on screen, in 2D rooms (through the camera) and HD-2D rooms (through the picture last drawn)."""

from __future__ import annotations

from typing import Any


def screen_rect(window: Any, sprite: Any) -> tuple[float, float, float, float] | None:
    """``sprite``'s picture on screen (window px, y up): left, bottom, right, top; None when it isn't in front of the camera."""
    renderer = getattr(window, "hd2d_renderer", None)
    vp = getattr(renderer, "last_vp", None)
    if renderer is None or vp is None:
        project = getattr(getattr(window, "camera", None), "project", None)
        if not callable(project):
            return None
        pts = [project((x, y)) for x in (sprite.left, sprite.right) for y in (sprite.bottom, sprite.top)]
        xs, ys = [float(p[0]) for p in pts], [float(p[1]) for p in pts]
        return min(xs), min(ys), max(xs), max(ys)
    from engine.hd2d.renderer import body_corners  # noqa: PLC0415  # (only HD-2D rooms load the 3D code)
    from engine.hd2d.settings import PIXELS_PER_METRE  # noqa: PLC0415
    from engine.hd2d.world import elevation_of  # noqa: PLC0415

    corners = body_corners(sprite.center_x / PIXELS_PER_METRE, sprite.bottom / PIXELS_PER_METRE, elevation_of(sprite),
                           abs(sprite.width) / PIXELS_PER_METRE, abs(sprite.height) / PIXELS_PER_METRE, renderer.camera)
    pts = []
    for c in corners:
        x, y, _z, w = (vp[i][0] * c[0] + vp[i][1] * c[1] + vp[i][2] * c[2] + vp[i][3] for i in range(4))
        if w <= 1e-6:  # (behind the camera)
            return None
        pts.append(((x / w * 0.5 + 0.5) * window.width, (y / w * 0.5 + 0.5) * window.height))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)
