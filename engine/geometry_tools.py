from __future__ import annotations

import math
from typing import Iterable, Sequence


MAX_POLY_PX = 32_768.0  # a shape wider or taller (four times the longest HD-2D room, 1 km) is a mistake: no shape. (As
# a solid it froze the game: the walls' grid lists every cell of 32 px under it.)


def _is_close(a: float, b: float, eps: float) -> bool:
    return abs(a - b) <= eps


def _points_close(p1: tuple[float, float], p2: tuple[float, float], eps: float) -> bool:
    return _is_close(p1[0], p2[0], eps) and _is_close(p1[1], p2[1], eps)


def sanitize_poly(
    points: Iterable[Iterable[float]],
    *,
    eps: float = 1e-6,
) -> list[tuple[float, float]]:
    cleaned: list[tuple[float, float]] = []
    prev: tuple[float, float] | None = None
    for entry in points:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            continue
        try:
            pt = (float(entry[0]), float(entry[1]))
        except Exception:  # noqa: BLE001  # REASON: malformed point entries should be skipped during geometry point normalization
            continue
        if not (math.isfinite(pt[0]) and math.isfinite(pt[1])):
            continue
        if prev is not None and _points_close(prev, pt, eps):
            continue
        cleaned.append(pt)
        prev = pt

    if len(cleaned) >= 2 and _points_close(cleaned[0], cleaned[-1], eps):
        cleaned.pop()

    unique: list[tuple[float, float]] = []
    for pt in cleaned:
        if any(_points_close(pt, other, eps) for other in unique):
            continue
        unique.append(pt)

    if len(unique) < 3 or any(max(axis) - min(axis) > MAX_POLY_PX for axis in zip(*unique)):
        return []
    return unique


def polygon_signed_area(points: Sequence[tuple[float, float]]) -> float:
    """The polygon's area (shoelace), above 0 when its corners go anticlockwise and below 0 clockwise."""
    area = 0.0
    for i, (x0, y0) in enumerate(points):
        x1, y1 = points[(i + 1) % len(points)]
        area += (x0 * y1) - (x1 * y0)
    return area * 0.5
