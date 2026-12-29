"""Structures that move: a structure's ``move`` (settings.hd2d.structures[].move: where it goes, in metres from its place,
over how many seconds, while which flags hold) and the call a game makes to put one somewhere (``move_structure``).

The picture (``Hd2dRenderer.set_live``) and the collision (``World.set_pose``) follow the same pose every frame, so the way
a rising gate opens is exactly where its lower edge clears it. A character that could stand where the structure is going
to be, and could not stand there once it is, holds the structure where it is until they step out (one that could not stand
there even before is not waited for: the room puts a walker on a floor as it does, the player is unstuck as ever). It
goes on when clear, so "finished" comes late when somebody stands in the way. Two structures pass through each other.

A movement starts when a structure that is at rest gets a place to go (``structure_move_started``: ``id``, ``to``) and ends
when it is at rest again (``structure_move_finished``: ``id``, ``at``), one pair for a movement ("finished" a frame after it is there) however often the goal
changes meanwhile (a reversal, a second call, a flag that flickers: it goes on from where it is, at its own speed, to the
latest goal). ``at`` is "home" (where it is placed), "moved" (its ``to``) or "place" (a call's). A room left or a save
loaded in the middle sends nothing: the next room, or the loaded one, starts at what its flags say, with no events. Nothing
of this is kept in a save; the flags are."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from engine.events import MeshEvent
from engine.hd2d.settings import MOVE_LIMIT_M, MOVE_MAX_SECONDS, Move, show_when_passes
from engine.hd2d.world import PIXELS_PER_METRE, World, world_of

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

Offset = tuple[float, float, float]
HOME: Offset = (0.0, 0.0, 0.0)
REACH_M = 1.5  # m: how far from a structure's box a character may still be in its way


class Mover:
    def __init__(self, sid: str, move: Move | None) -> None:
        self.sid, self.move = sid, move
        self.goal, self.speed, self.moving = HOME, math.inf, False  # (m/s)

    def aim(self, goal: Offset, seconds: float, whole: float) -> None:
        """Go to ``goal``, ``whole`` metres being ``seconds`` of travel (so a reversal in the middle goes at the same speed)."""
        self.goal, self.speed = goal, (whole / seconds if seconds > 0 else math.inf)


class Movers:
    """A room's movers (``World.movers``): one for each structure that has a ``move``, and any that a call moved."""

    def __init__(self, world: World) -> None:
        self.by_id = {sid: Mover(sid, st.move) for sid, st in world._placed.items() if st.move is not None}
        self.names = tuple(sorted({n for m in self.by_id.values() if m.move and m.move.when for part in m.move.when
                                   for n in part}))
        self.first, self.seen = True, object()  # (the first frame puts each where its flags say, with no events)


def advance_structures(window: BehaviourWindow, dt: float) -> None:
    """Once a frame (engine.game_runtime.tick, after ``refresh_structures``): aim each mover by its flags, then move the
    ones that are not at their goal by ``dt``."""
    world = world_of(window)
    if world is None:
        return
    state = world.movers
    if state is None:
        state = world.movers = Movers(world)
    if not state.by_id:
        return
    from engine.hd2d.runtime import flag_reader  # noqa: PLC0415

    get = flag_reader(window)
    snap = None if get is None else tuple(bool(get(n, False)) for n in state.names)
    first = state.first
    if snap != state.seen or first:
        state.seen, state.first = snap, False
        for m in state.by_id.values():
            if m.move is None or m.move.when is None or (first and m.goal != HOME):  # (a call before the first frame stands)
                continue
            up = get is not None and show_when_passes(m.move.when, get)
            m.aim(m.move.to if up else HOME, m.move.seconds, math.dist(m.move.to, HOME))
            if first and m.goal != HOME:  # (entered or loaded with its flags set: there already, no movement, no events)
                world.set_pose(m.sid, m.goal)
                world.settle()
    for m in state.by_id.values():
        at = world.pose.get(m.sid, HOME)
        if at == m.goal and not m.moving:
            continue
        if not m.moving:
            m.moving = True
            _tell(window, "structure_move_started", m.sid, to=_where(m))
        d = math.dist(m.goal, at)
        if d == 0.0:  # (there since the last frame: ended; not when a flag flickers through its goal)
            m.moving = False
            world.settle()
            if world.on_rest is not None:
                world.on_rest(m.sid, at)
            _tell(window, "structure_move_finished", m.sid, at=_where(m))
            continue
        step = m.speed * dt
        new = m.goal if step >= d else _toward(at, m.goal, step / d)
        world.set_pose(m.sid, new, lambda box: _in_the_way(window, box))  # (somebody in the way: it waits where it is)


def _toward(a: Offset, b: Offset, share: float) -> Offset:
    return (a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share, a[2] + (b[2] - a[2]) * share)


def show_pose(renderer: Any, sid: str, to: Offset) -> None:
    """The picture follows a structure's floors (``World.on_pose``): drawn on its own from the first step away from its place
    (batched again by ``release_pose``), its lamp shadows following."""
    if sid not in renderer.live:
        renderer.movers = renderer.movers | {sid}
        renderer.set_live_ids({*renderer.live, sid})
    st = next(s for s in renderer.settings.structures if s.id == sid)
    renderer.set_live(sid, st.x + to[0] * PIXELS_PER_METRE, st.y + to[1] * PIXELS_PER_METRE,
                      st.elevation + to[2] * PIXELS_PER_METRE, st.rotation, st.scale)


def release_pose(renderer: Any, sid: str, to: Offset) -> None:
    """It has ended (``World.on_rest``): back at its place it is batched with the rest again (a rebatch, about 4 ms in a room
    of 20 structures, and each live one costs a few draw calls a frame); away from it, it stays live."""
    if to == HOME and sid in renderer.movers:
        renderer.movers = renderer.movers - {sid}
        renderer.set_live_ids(set(renderer.live) - {sid})


def _where(m: Mover) -> str:
    return "home" if m.goal == HOME else "moved" if m.move is not None and m.goal == m.move.to else "place"


def _tell(window: BehaviourWindow, kind: str, sid: str, **payload: Any) -> None:
    window.emit_event(MeshEvent(type=kind, payload={"id": sid, **payload}))


def _in_the_way(window: BehaviourWindow, box: tuple[float, float, float, float]) -> list[Any]:
    """The characters the room puts on floors (the player, and whoever has moved on them) that are alive, shown and near
    ``box`` (m)."""
    from engine.behaviours.auto_attack import alive  # noqa: PLC0415
    from engine.player_identity import find_player_sprite  # noqa: PLC0415

    controller = window.scene_controller
    player = find_player_sprite(controller)
    x0, y0, x1, y1 = box[0] - REACH_M, box[1] - REACH_M, box[2] + REACH_M, box[3] + REACH_M
    return [s for s in controller.all_sprites if (s is player or hasattr(s, "mesh_hd2d_floor")) and alive(s)
            and x0 <= s.center_x / PIXELS_PER_METRE <= x1 and y0 <= s.center_y / PIXELS_PER_METRE <= y1]


def move_structure(window: BehaviourWindow, structure_id: str, x: float | None = None, y: float | None = None,
                   up: float | None = None, seconds: float = 0.0) -> None:
    """Put a structure of this room ``x``, ``y`` and ``up`` METRES from where it is placed (a part left out is 0), getting
    there in ``seconds`` (0: at the next frame, if nobody is in the way). All three left out (None): back to what its flags
    say, over its own ``move.seconds``. Forgotten when the room is left or a save is loaded: only flags are saved.
    ValueError for a structure this room has not, a number that is not finite, offsets beyond 1000 m, or seconds
    outside 0 to 60; a room without HD-2D floors does nothing."""
    world = world_of(window)
    if world is None:
        return
    if structure_id not in world._placed:
        raise ValueError(f"move_structure: this room has no structure '{structure_id}'")
    parts = (x, y, up)
    for name, v in zip(("x", "y", "up"), parts):
        if v is not None and not (isinstance(v, (int, float)) and math.isfinite(v) and abs(v) <= MOVE_LIMIT_M):
            raise ValueError(f"move_structure: {name} is in metres, finite and within {MOVE_LIMIT_M:g} (got {v!r})")
    if not (isinstance(seconds, (int, float)) and math.isfinite(seconds) and 0.0 <= seconds <= MOVE_MAX_SECONDS):
        raise ValueError(f"move_structure: seconds must be between 0 and {MOVE_MAX_SECONDS:g} (got {seconds!r})")
    state = world.movers
    if state is None:
        state = world.movers = Movers(world)
    m = state.by_id.setdefault(structure_id, Mover(structure_id, None))
    at = world.pose.get(structure_id, HOME)
    if all(v is None for v in parts):  # (back to what its flags say)
        state.seen = object()  # (the flags are read again next frame)
        m.aim(HOME, m.move.seconds if m.move is not None else 0.0, math.dist(at, HOME))
        return
    goal = (float(x or 0.0), float(y or 0.0), float(up or 0.0))
    m.aim(goal, float(seconds), math.dist(goal, at))
