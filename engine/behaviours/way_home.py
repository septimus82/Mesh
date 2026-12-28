"""The way home of an enemy that lets its target go (PatternAttacker): straight at first; blocked, a route the room's own
navigation finds (HD-2D: ``World.path`` over the floors; 2D: the tile ``NavGrid`` and ``astar``); no route, it stands
and takes the place as its home. See docs/capabilities.md (PatternAttacker)."""
from __future__ import annotations

import math
from typing import Any

from engine.hd2d.world import elevation_of, world_of
from engine.pathfinding import astar

from .auto_attack import PX
from .utils import path_grid

BLOCKED_S = 0.4  # (moving under a quarter of its step for this long: blocked)
STAND_S = 1.0  # (no way home: it stands this long, then home is where it is)
REACHED = 0.15  # (m: a waypoint is reached)
TRIES = 3  # (routes in a row that got blocked again, before it counts as no way)


class WayHome:
    """One enemy's progress home: the route being followed, how long it has been held up, whether it stands."""

    def __init__(self) -> None:
        self.home: tuple[float, float] | None = None  # (the home it was made for: another one starts afresh)
        self.route: list[tuple[float, float]] = []
        self.held = 0.0
        self.tries = 0
        self.standing: float | None = None

    def start(self, home: tuple[float, float]) -> None:
        self.home, self.route, self.held, self.tries, self.standing = home, [], 0.0, 0, None

    def idle(self) -> bool:
        return self.home is None


def route_home(entity: Any, window: Any, here: tuple[float, float], home: tuple[float, float]) -> list[tuple[float, float]]:
    """Waypoints (m) from ``here`` to ``home``, ending on it, or [] when the room's navigation knows no way."""
    world = world_of(window)
    if world is not None:
        z = elevation_of(entity)
        heights = [h for h, _surface in world.heights_at(home[0], home[1])]
        if not heights:
            return []
        goal_z = min(heights, key=lambda h: abs(h - z))
        return [(x, y) for x, y, _z in world.path((here[0], here[1], z), (home[0], home[1], goal_z))]
    grid = path_grid(window)
    if grid is None:
        return []
    tiles = astar(grid.world_to_tile(here[0] * PX, here[1] * PX), grid.world_to_tile(home[0] * PX, home[1] * PX), grid)
    waypoints = [(grid.tile_center_world(t)[0] / PX, grid.tile_center_world(t)[1] / PX) for t in tiles[1:]]
    return waypoints[:-1] + [home] if waypoints else []


def apart(me: tuple[float, float], new: tuple[float, float], mates: list[tuple[tuple[float, float], float]]) -> tuple[float, float]:
    """``new`` (the place a chasing enemy's step would reach) with the part of the step that brings it nearer to a mate
    than their two half widths taken off (``mates``: centre m, half width m): it slides past or stands, so nobody is pushed.
    A mate it already overlaps may still be moved away from."""
    vx, vy = new[0] - me[0], new[1] - me[1]
    cut = False
    for (cx, cy), gap in mates:
        ox, oy = me[0] - cx, me[1] - cy
        d = math.hypot(ox, oy)
        if d < 1e-9 or d >= gap + math.hypot(vx, vy):
            continue
        s = (vx * ox + vy * oy) / d  # (negative: the step goes towards the mate)
        if s < 0 and math.hypot(ox + vx, oy + vy) < gap:
            vx, vy = vx - s * ox / d, vy - s * oy / d
            cut = True
    return (me[0] + vx, me[1] + vy) if cut else new
