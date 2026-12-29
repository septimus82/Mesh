"""The way home of an enemy that lets its target go (PatternAttacker): straight at first; held up, a route found by an
incremental search the room shares (HD-2D: lazily over the World's own floors, for the enemy's own feet, no grid built; 2D:
the room's cached tile ``NavGrid``, for its own body); none, it stands and takes the place as its home.

Cost: a search is spread over frames. All the enemies of a room share ONE search at a time and together they may spend at most
``WORK_PER_FRAME`` evaluations (one ``World.stand`` or one tile test each, plus one expansion over) in a frame, whatever the
room's size; the enemies wait meanwhile, standing (no steps, no running on the spot). See docs/capabilities.md
(PatternAttacker)."""
from __future__ import annotations

import heapq
import itertools
import math
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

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
WORK_PER_FRAME = 80  # (evaluations a room's searches may spend in one frame, together: a few ms at the slowest)
MAX_NODES = 1500  # (cells one search expands before it counts as no way)
MARGIN = 2.0  # (m: how far outside its leash circle round home a route may go)
_EIGHT = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))
_FOUR = _EIGHT[:4]
Node = tuple[Any, ...]
_SERIAL = itertools.count()  # (each search's own number: an id() of a finished one may be handed to the next)


class Search:
    """An incremental A*: ``step(budget)`` expands nodes until about ``budget`` evaluations are spent. ``state``: "searching",
    "found" (``route``: waypoints in m, ending on home), "none" or "cancelled"."""

    def __init__(self, owner: Any, sig: Any, start: Node, neighbours: Callable[[Node], tuple[list[tuple[Node, float]], int]],
                 heuristic: Callable[[Node], float], is_goal: Callable[[Node], bool],
                 waypoints: Callable[[list[Node]], list[tuple[float, float]]]) -> None:
        self.owner, self.sig, self.serial = owner, sig, next(_SERIAL)
        self._neighbours, self._heuristic, self._is_goal, self._waypoints = neighbours, heuristic, is_goal, waypoints
        self._open: list[tuple[float, int, Node]] = [(heuristic(start), 0, start)]
        self._cost: dict[Node, float] = {start: 0.0}
        self._came: dict[Node, Node | None] = {start: None}
        self._count = 0
        self.expanded = 0
        self.state = "searching"
        self.route: list[tuple[float, float]] = []

    def step(self, budget: int) -> int:
        """Expand nodes until about ``budget`` evaluations are spent; how many were (an expansion may go over by its own)."""
        spent = 0
        while self._open and spent < budget and self.expanded < MAX_NODES and self.state == "searching":
            _f, _n, node = heapq.heappop(self._open)
            if self._is_goal(node):
                path: list[Node] = []
                at: Node | None = node
                while at is not None:
                    path.append(at)
                    at = self._came[at]
                path.reverse()
                self.route, self.state = self._waypoints(path), "found"
                return spent
            self.expanded += 1
            found, work = self._neighbours(node)
            spent += work
            for nxt, cost in found:
                total = self._cost[node] + cost
                if total < self._cost.get(nxt, math.inf):
                    self._cost[nxt], self._came[nxt] = total, node
                    self._count += 1
                    heapq.heappush(self._open, (total + self._heuristic(nxt), self._count, nxt))
        if self.state == "searching" and (not self._open or self.expanded >= MAX_NODES):
            self.state = "none"
        return spent


class Planner:
    """One room's queue of searches: only the first is advanced, and only when its owner asks for it, with what is left of the
    frame's share of work (``WORK_PER_FRAME``, for all of them together). A change to the room (its walls, its grid) throws
    every search away."""

    def __init__(self) -> None:
        self.queue: list[Search] = []
        self.sig: Any = None
        self.seen: set[int] = set()  # (who has asked this frame: the same asking again is the next frame)
        self.left = WORK_PER_FRAME  # (what this frame's searches may still spend, together)

    def submit(self, search: Search) -> Search:
        if search.sig != self.sig:
            self.queue, self.sig = [], search.sig
        self.queue.append(search)
        return search

    def poll(self, search: Search, sig: Any) -> str:
        """Advance ``search`` if it is first in line; its state ("stale": the room changed, ask again)."""
        if sig != self.sig:
            self.queue, self.sig = [], sig
        while self.queue and (self.queue[0].state == "cancelled" or not alive(self.queue[0].owner.entity)):
            self.queue.pop(0)
        if search.serial in self.seen:  # (a new frame)
            if self.queue and self.queue[0].serial not in self.seen:  # (the first asked for nothing all frame: frozen, paused)
                self.queue.append(self.queue.pop(0))  # (to the back: it holds nobody up)
            self.seen, self.left = set(), WORK_PER_FRAME
        self.seen.add(search.serial)
        if search not in self.queue:
            return "stale" if search.state == "searching" else search.state
        if self.queue[0] is search and self.left > 0:
            self.left -= search.step(self.left)
            if search.state != "searching":
                self.queue.pop(0)
        return search.state


def planner_of(window: BehaviourWindow) -> Planner:
    """The room's planner, kept on the room itself (the HD-2D World, or the scene controller of a 2D room) and so gone with
    it: no module-level cache. A 2D room's controller outlives its rooms: the planner drops what it holds when asked for
    another room's (``Planner.poll``/``submit`` see another ``_sig``)."""
    holder = world_of(window) or window.scene_controller or window
    planner = vars(holder).get("_way_home_planner")
    if not isinstance(planner, Planner):
        planner = vars(holder)["_way_home_planner"] = Planner()
    return planner


class WayHome:
    """One enemy's progress home: the route being followed, the search for one, how long it has been held up, whether it stands."""

    def __init__(self) -> None:
        self.home: tuple[float, float] | None = None  # (the home it was made for: another one, or None, starts afresh)
        self.route: list[tuple[float, float]] = []
        self.search: Search | None = None
        self.held = 0.0
        self.tries = 0
        self.standing: float | None = None

    def clear(self) -> None:
        """Forget the walk (a new chase, a new home): nothing of it may spoil the next."""
        if self.search is not None:
            self.search.state = "cancelled"
        self.home, self.route, self.search, self.held, self.tries, self.standing = None, [], None, 0.0, 0, None

    def start(self, home: tuple[float, float]) -> None:
        self.clear()
        self.home = home


def _sig(window: BehaviourWindow) -> Any:
    """What a room's searches are made for: another one (walls, floors or grid changed) and they are thrown away."""
    world = world_of(window)
    if world is not None:
        return ("3d", id(world), len(world.walls), id(world.terrain), len(world.surfaces), world.hidden)
    return ("2d", id(path_grid(window)))


def plan(owner: Any, window: BehaviourWindow, here: tuple[float, float], z: float, home: tuple[float, float],
         home_z: float) -> Search | None:
    """Ask for a route from ``here`` (at elevation ``z``) to ``home`` (at ``home_z``), for ``owner``'s own body; None when the
    room has nothing to plan on (no World and no tile grid). Nothing is searched until the planner is polled."""
    radius = min(float(owner.leash_range) + MARGIN, 1.5 * math.dist(here, home) + 3.0)
    box = entity_aabb(owner.entity)
    world = world_of(window)
    if world is not None:
        hw, hh = max(NAV_HALF[0], box.w / 2 / PX), max(NAV_HALF[1], box.h / 2 / PX)  # (its own feet, at least the grid's)

        def pos(n: Node) -> tuple[float, float]:
            return here[0] + n[0] * NAV_CELL, here[1] + n[1] * NAV_CELL

        def stand(x: float, y: float, h: float) -> tuple[float, str] | None:
            return world.stand(x, y, h, hw, hh, walls=world.walls_near(x - hw, y - hh, x + hw, y + hh))

        def neighbours(n: Node) -> tuple[list[tuple[Node, float]], int]:
            x, y = pos(n)
            out: list[tuple[Node, float]] = []
            work = 0
            for di, dj in _EIGHT:
                nx, ny = pos((n[0] + di, n[1] + dj))
                if math.dist((nx, ny), home) > radius:
                    continue
                work += 1
                where = stand(nx, ny, n[2])
                if where is None:
                    continue
                if di and dj:  # (no cutting a corner past a wall or a ledge)
                    work += 1
                    if stand((x + nx) / 2, (y + ny) / 2, n[2]) is None:
                        continue
                out.append(((n[0] + di, n[1] + dj, round(where[0], 3)), math.hypot(nx - x, ny - y)))
            return out, max(work, 1)

        def is_goal(n: Node) -> bool:
            return math.dist(pos(n), home) <= NAV_CELL and abs(n[2] - home_z) <= world.step

        search = Search(owner, _sig(window), (0, 0, round(z, 3)), neighbours, lambda n: math.dist(pos(n), home), is_goal,
                        lambda path: [pos(n) for n in path[1:]] + [home])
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
                if math.dist(centre(t), home) <= radius and (t == goal and grid.is_walkable(t) or fits(t)):
                    out.append((t, 1.0))
            return out, 4

        def waypoints2(path: list[Node]) -> list[tuple[float, float]]:
            return [centre(t) for t in path[1:-1]] + [home]

        search = Search(owner, _sig(window), grid.world_to_tile(here[0] * PX, here[1] * PX), neighbours2,
                        lambda n: abs(n[0] - goal[0]) + abs(n[1] - goal[1]), lambda n: (n[0], n[1]) == goal, waypoints2)
    return planner_of(window).submit(search)


def poll(window: BehaviourWindow, search: Search) -> str:
    """The state of ``search`` after this frame's share of work (see Planner.poll)."""
    return planner_of(window).poll(search, _sig(window))
