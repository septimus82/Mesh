"""The way home of an enemy that lets its target go (PatternAttacker): straight at first; held up, a route found by an
incremental search the room shares (HD-2D: lazily over the World's own floors, for the enemy's own feet, no grid built; 2D:
the room's cached tile ``NavGrid``, for its own body); none, it stands and takes the place as its home.

Cost: a search is spread over frames. All the enemies of a room share ONE search at a time and together they may spend at most
``WORK_PER_FRAME`` evaluations (one ``World.stand`` or one tile test each, plus one expansion over) in a frame, whatever the
room's size; the enemies wait meanwhile, standing (no steps, no running on the spot). See docs/capabilities.md
(PatternAttacker)."""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from engine.hd2d.search import Node, Planner, Search
from engine.hd2d.search import planner_of as search_planner_of
from engine.hd2d.world import NAV_CELL, NAV_HALF, world_of
from engine.physics_model import entity_aabb

from .auto_attack import PX, alive
from .utils import path_grid

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

BLOCKED_S = 0.4  # (moving under a quarter of its step for this long: blocked)
STAND_S = 1.0  # (no way home: it stands this long, then home is where it is)
REACHED = 1e-4  # (m: a waypoint is reached; the step is capped at it, so the body arrives exactly: no corner cut)
TRIES = 3  # (routes in a row that got blocked again, before it counts as no way)
WORK_PER_FRAME = 80  # (evaluations its searches may spend in one update, together: a few ms at the slowest)
MARGIN = 2.0  # (m: how far outside its leash circle round home a route may go)
_EIGHT = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
_FOUR = _EIGHT[:4]


def planner_of(window: BehaviourWindow) -> Planner:
    """The room's planner (engine.hd2d.search: the World's, shared with FloorRoute), or a 2D room's on its scene controller: gone
    with the room. A 2D room's controller outlives its rooms: the planner drops what it holds when asked for another room's
    (``Planner.poll``/``submit`` see another ``_sig``)."""
    return search_planner_of(world_of(window) or window.scene_controller or window)


class WayHome:
    """One enemy's progress home: the route being followed, the search for one, how long it has been held up, whether it stands."""

    def __init__(self) -> None:
        self.home: tuple[float, float] | None = None  # (the home it was made for: another one, or None, starts afresh)
        self.route: list[tuple[float, float]] = []
        self.search: Search | None = None
        self.held = 0.0
        self.tries = 0
        self.standing: float | None = None
        self.made: tuple[float, float] | None = None  # (a chase: where its target was when the route was asked for)
        self.age = 0.0  # (a chase: seconds since then)
        self.shut: tuple[tuple[float, float], ...] = ()  # (first points that could not be walked to: the next tries leave them out)

    def clear(self) -> None:
        """Forget the walk (a new chase, a new home): nothing of it may spoil the next."""
        if self.search is not None:
            self.search.state = "cancelled"
        self.home, self.route, self.search, self.held, self.tries, self.standing = None, [], None, 0.0, 0, None
        self.made, self.age, self.shut = None, 0.0, ()

    def start(self, home: tuple[float, float]) -> None:
        self.clear()
        self.home = home


def _sig(window: BehaviourWindow) -> Any:
    """What a room's searches are made for: another one (walls, floors or grid changed) and they are thrown away."""
    world = world_of(window)
    if world is not None:
        return world.plan_sig()  # (the planner is shared with FloorRoute: another name for the same room would drop its searches)
    return ("2d", id(path_grid(window)))


def plan(owner: Any, window: BehaviourWindow, here: tuple[float, float], z: float, home: tuple[float, float],
         home_z: float, *, tol: float | None = None, around: tuple[float, float] | None = None,
         solids: Any = None, skip: tuple[Any, ...] = (), shut: tuple[tuple[float, float], ...] = ()) -> Search | None:
    """Ask for a route from ``here`` (at elevation ``z``) to ``home`` (at ``home_z``), for ``owner``'s own body; None when the
    room has nothing to plan on (no World and no tile grid). Nothing is searched until the planner is polled. ``tol``: a
    chase's goal, the way to anywhere within that many metres of ``home`` (the route ends there, not on ``home``); ``around``
    (with it): the place the owner's leash is round, which the route never leaves. ``solids`` (HD-2D; with ``skip``): the room's
    solid things, which the route goes round (engine.hd2d.world.World.solid_blocker)."""
    near = 1.5 * math.dist(here, home) + 3.0
    hub, radius = (home, min(float(owner.leash_range) + MARGIN, near)) if around is None else (around, float(owner.leash_range))

    def inside(p: tuple[float, float]) -> bool:
        return math.dist(p, hub) <= radius and (around is None or math.dist(p, home) <= near)

    box = entity_aabb(owner.entity)
    world = world_of(window)
    if world is not None:
        hw, hh = max(NAV_HALF[0], box.w / 2 / PX), max(NAV_HALF[1], box.h / 2 / PX)  # (its own feet, at least the grid's)

        def pos(n: Node) -> tuple[float, float]:
            return here[0] + n[0] * NAV_CELL, here[1] + n[1] * NAV_CELL

        def stand(x: float, y: float, h: float) -> tuple[float, str] | None:
            return world.stand(x, y, h, hw, hh, walls=world.walls_near(x - hw, y - hh, x + hw, y + hh))

        blocked = world.solid_blocker(solids, skip, (hw, hh)) if solids is not None else None

        def neighbours(n: Node) -> tuple[list[tuple[Node, float]], int]:
            x, y = pos(n)
            out: list[tuple[Node, float]] = []
            work = 0
            for di, dj in _EIGHT:
                nx, ny = pos((n[0] + di, n[1] + dj))
                if not inside((nx, ny)) or (shut and n[:2] == (0, 0) and any(math.dist((nx, ny), s) < 0.1 for s in shut)):
                    continue
                work += 1
                where = stand(nx, ny, n[2])
                if where is None:
                    continue
                if blocked is not None and blocked(x, y, nx, ny, n[2], here if n[:2] == (0, 0) else None):
                    continue  # (a crate, a pipe: the floors don't know them)
                if di and dj:  # (no cutting a corner past a wall or a ledge)
                    work += 1
                    if stand((x + nx) / 2, (y + ny) / 2, n[2]) is None:
                        continue
                out.append(((n[0] + di, n[1] + dj, round(where[0], 3)), math.hypot(nx - x, ny - y)))
            return out, max(work, 1)

        def is_goal(n: Node) -> bool:
            return math.dist(pos(n), home) <= (NAV_CELL if tol is None else tol) and abs(n[2] - home_z) <= world.step

        search = Search(owner, _sig(window), (0, 0, round(z, 3)), neighbours, lambda n: math.dist(pos(n), home), is_goal,
                        lambda path: [pos(n) for n in path[1:]] + ([home] if tol is None else []), lambda: alive(owner.entity))
    else:
        grid = path_grid(window)
        if grid is None:
            return None
        hw2, hh2 = box.w / 2, box.h / 2  # (px)

        def fits(t: tuple[int, int]) -> bool:  # (the whole body, centred on the tile, on walkable tiles)
            cx, cy = grid.tile_center_world(t)
            x0, x1 = int((cx - hw2 + 1e-6) // grid.tile_w), int((cx + hw2 - 1e-6) // grid.tile_w)
            y0, y1 = int((cy - hh2 + 1e-6) // grid.tile_h), int((cy + hh2 - 1e-6) // grid.tile_h)
            return all(grid.is_walkable((x, y)) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1))

        def centre(t: Node) -> tuple[float, float]:
            c = grid.tile_center_world((t[0], t[1]))
            return c[0] / PX, c[1] / PX

        goal = grid.world_to_tile(home[0] * PX, home[1] * PX)

        def neighbours2(n: Node) -> tuple[list[tuple[Node, float]], int]:
            out: list[tuple[Node, float]] = []
            for di, dj in _FOUR:
                t = (n[0] + di, n[1] + dj)
                if inside(centre(t)) and (t == goal and grid.is_walkable(t) or fits(t)):
                    out.append((t, 1.0))
            return out, 4

        def waypoints2(path: list[Node]) -> list[tuple[float, float]]:
            return [centre(t) for t in path[1:-1]] + [home] if tol is None else [centre(t) for t in path[1:]]

        search = Search(owner, _sig(window), grid.world_to_tile(here[0] * PX, here[1] * PX), neighbours2,
                        lambda n: abs(n[0] - goal[0]) + abs(n[1] - goal[1]),
                        lambda n: (n[0], n[1]) == goal if tol is None else math.dist(centre(n), home) <= tol, waypoints2,
                        lambda: alive(owner.entity))
    return planner_of(window).submit(search)


def poll(window: BehaviourWindow, search: Search, dt: float = 1 / 60, limit: float | None = WORK_PER_FRAME) -> str:
    """The state of ``search`` after this update's share of work (see Planner.poll): at most WORK_PER_FRAME (the way home; a chase's
    way round: none, it takes its turn of the room's store), from the room's store."""
    planner = planner_of(window)
    planner.tick(search.owner, dt)
    return planner.poll(search, _sig(window), limit)
