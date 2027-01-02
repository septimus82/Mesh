"""A room's incremental searches and the store of work they share: World.path (FloorRoute, on the server too) and the way home
of PatternAttacker (engine.behaviours.way_home) are the same kind of search and use the same planner, one for the room.

A search is spread over updates. The room has a STORE of checks (one ``World.stand`` or one tile test each, plus one expansion
over), filled STORE_RATE a second of game time (500 every 1/60 s: about 3 ms) and holding at most STORE_MAX. An update may
spend what is there: a way found after a quiet moment is done in the update that asked, as a search that was not spread
would (at most about 50 ms, once); a very long or hopeless one goes on at what the store is filled with, the walker standing
meanwhile, and no update costs more than the store (over by one expansion at most, paid back from the next fill). Searches
that wait take turns of TURN checks, so a hopeless one holds nobody up for long. Filled by game time, so 60 Hz and 20 Hz agree."""
from __future__ import annotations

import heapq
import itertools
import math
from collections.abc import Callable
from typing import Any

MAX_NODES = 1500  # (cells one search expands before it counts as no way, unless it is given another number)
STORE_RATE = 30000.0  # checks a second of game time
STORE_MAX = 4400.0  # checks the store holds (the recorded ways in the floors demo need 4,400, its cells counted)
TURN = 500  # checks a search spends in its turn while others wait
STALE_FRAMES = 120  # updates a search is not asked about (its walker gone, frozen) before the room drops it
Node = tuple[Any, ...]
_SERIAL = itertools.count()  # (each search's own number: an id() of a finished one may be handed to the next)


class Search:
    """An incremental A*: ``step(budget)`` expands nodes until about ``budget`` evaluations are spent. ``state``: "searching",
    "found" (``route``: waypoints, ending on the goal), "none" or "cancelled". ``live()``: whether its owner still wants it."""

    def __init__(self, owner: Any, sig: Any, start: Node, neighbours: Callable[[Node], tuple[list[tuple[Node, float]], int]],
                 heuristic: Callable[[Node], float], is_goal: Callable[[Node], bool],
                 waypoints: Callable[[list[Node]], list[Any]], live: Callable[[], bool] | None = None,
                 max_nodes: float = MAX_NODES) -> None:
        self.owner, self.sig, self.serial, self.live, self.max_nodes = owner, sig, next(_SERIAL), live or (lambda: True), max_nodes
        self._neighbours, self._heuristic, self._is_goal, self._waypoints = neighbours, heuristic, is_goal, waypoints
        self._open: list[tuple[float, int, Node]] = [(heuristic(start), 0, start)]
        self._cost: dict[Node, float] = {start: 0.0}
        self._came: dict[Node, Node | None] = {start: None}
        self._count = 0
        self.expanded = 0
        self.limited = False  # (polled with a limit: the way home's line, beside that of the others)
        self.polled = 0  # (the planner's frame it was last asked about)
        self.state = "searching"
        self.route: list[Any] = []

    def step(self, budget: float) -> int:
        """Expand nodes until about ``budget`` evaluations are spent; how many were (an expansion may go over by its own)."""
        spent = 0
        while self._open and spent < budget and self.expanded < self.max_nodes and self.state == "searching":
            f, _n, node = heapq.heappop(self._open)
            if f - self._heuristic(node) > self._cost[node] + 1e-9:
                continue  # (a worse way to a node that has a better one: popped before it, it has nothing to add)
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
        if self.state == "searching" and (not self._open or self.expanded >= self.max_nodes):
            self.state = "none"
        return spent


class Planner:
    """One room's queue of searches and its store of work. Every walker that searches ticks it once an update (``tick``: a new
    frame when the same owner ticks again: the store is filled by that update's ``dt``) and polls its search (``poll``): only
    the first in the queue is advanced, with what the store holds (at most TURN of it while others wait, and then it goes to
    the back). A change to the room (its walls, its grid) throws every search away."""

    def __init__(self) -> None:
        self.queue: list[Search] = []
        self.sig: Any = None
        self.store = STORE_MAX
        self.frame = 0
        self.turn = 0  # (checks the first has spent of its turn)
        self.limited = 0.0  # (checks searches with a limit have spent this update, together)
        self._ticked: set[int] = set()

    def tick(self, owner: Any, dt: float) -> None:
        """``owner`` is updated, by ``dt`` s of game time."""
        if id(owner) in self._ticked:  # a new frame
            self._ticked, previous, self.frame, self.limited = set(), self.frame, self.frame + 1, 0.0
            self.store = min(STORE_MAX, self.store + STORE_RATE * dt)
            self.queue = [s for s in self.queue if self.frame - s.polled <= STALE_FRAMES]  # (its walker is gone or frozen)
            for limited in (False, True):
                line = self._line(limited)
                if len(line) > 1 and line[0].polled != previous:  # (the first asked for nothing all frame: to the back)
                    self._to_the_back(line[0])
        self._ticked.add(id(owner))

    def _line(self, limited: bool) -> list[Search]:
        return [s for s in self.queue if s.limited is limited]

    def _to_the_back(self, search: Search) -> None:
        self.queue.remove(search)
        self.queue.append(search)
        self.turn = 0 if not search.limited else self.turn

    def submit(self, search: Search) -> Search:
        if search.sig != self.sig:
            self.queue, self.sig = [], search.sig
        search.polled = self.frame
        self.queue.append(search)
        return search

    def poll(self, search: Search, sig: Any, limit: float | None = None) -> str:
        """Advance ``search`` if it is first in line; its state ("stale": the room changed, or it was dropped: ask again).
        ``limit``: the most all searches given one may spend this update, together (the way home's own share)."""
        if sig != self.sig:
            self.queue, self.sig = [], sig
        search.limited = limit is not None
        self.queue = [s for s in self.queue if s.state == "searching" and s.live()]
        line = self._line(search.limited)
        if search not in self.queue:
            return "stale" if search.state == "searching" else search.state
        search.polled = self.frame
        if line[0] is search and (self.store > 0 or limit is not None):  # (one with a limit goes on, on credit: the others may have spent all)
            grant = TURN if limit is not None else self.store if len(line) == 1 else min(self.store, TURN)
            spent = search.step(grant if limit is None else max(0.0, min(grant, limit - self.limited)))
            self.limited += spent if limit is not None else 0
            self.store -= spent
            self.turn += spent if limit is None else 0
            if search.state != "searching":
                self.queue.remove(search)
                self.turn = 0 if limit is None else self.turn
            elif limit is None and len(line) > 1 and self.turn >= TURN:  # (one with a limit, the way home's 80 a frame, is served one after the other)
                self._to_the_back(search)
        return search.state


def planner_of(holder: Any) -> Planner:
    """The room's planner, kept on the room itself (the HD-2D World, or the scene controller of a 2D room) and so gone with
    it: no module-level cache."""
    planner = vars(holder).get("_way_home_planner")
    if not isinstance(planner, Planner):
        planner = vars(holder)["_way_home_planner"] = Planner()
    return planner
