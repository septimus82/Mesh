"""Structures that move: a structure's ``move`` (settings.hd2d.structures[].move: where it goes, in metres from its place,
over how many seconds, while which flags hold) and the call a game makes to put one somewhere (``move_structure``).

The picture (``Hd2dRenderer.set_live``) and the collision (``World.set_pose``) follow the same pose every frame, so the way
a rising gate opens is exactly where its lower edge clears it. A character that could stand where the structure is going
to be, and could not stand there once it is, holds the structure where it is until they step out (one that could not stand
there even before is not waited for: the room puts a walker on a floor as it does, the player is unstuck as ever). It
goes on when clear, so "finished" comes late when somebody stands in the way, and for good if they never do (nobody is crushed:
``structure_move_held`` is sent once for each wait, with who stands there, so a story's gate can listen for it, or lead people
away first). When a movement has ended (or a room is entered with it moved) whoever cannot stand there is put on a free spot as
``show_when`` does, the player too. Only what walks holds a gate (a coin, a drop or a chest under a closed gate is there when it
opens again). Two structures pass through each other.

A movement starts when a structure that is at rest gets a place to go (``structure_move_started``: ``id``, ``to``) and ends
when it is at rest again (``structure_move_finished``: ``id``, ``at``), one pair for a movement ("finished" a frame after it is there) however often the goal
changes meanwhile (a reversal, a second call, a flag that flickers: it goes on from where it is, at its own speed, to the
latest goal). ``at`` is "home" (where it is placed), "moved" (its ``to``) or "place" (a call's). A room left or a save
loaded in the middle sends nothing: the next room, or the loaded one, starts at what its flags say, with no events. Nothing
of this is kept in a save; the flags are."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, Callable

from engine.events import MeshEvent
from engine.hd2d.settings import MOVE_LIMIT_M, MOVE_MAX_SECONDS, Move, show_when_passes
from engine.hd2d.walkers import walks
from engine.hd2d.world import PIXELS_PER_METRE, World, world_of
from engine.logging_tools import get_logger

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

logger = get_logger(__name__)
Offset = tuple[float, float, float]
HOME: Offset = (0.0, 0.0, 0.0)
REACH_M = 1.5  # m: how far from a structure's box a character may still be in its way


class Mover:
    def __init__(self, sid: str, move: Move | None) -> None:
        self.sid, self.move = sid, move
        self.goal, self.speed, self.moving = HOME, math.inf, False  # (m/s)
        self.up: bool | None = None  # what its own flags said last (None: not looked at yet)
        self.called, self.held = False, False  # a call set its goal; somebody holds it now

    def aim(self, goal: Offset, seconds: float, whole: float) -> None:
        """Go to ``goal``, ``whole`` metres being ``seconds`` of travel (so a reversal in the middle goes at the same speed)."""
        self.goal, self.speed = goal, (whole / seconds if seconds > 0 else math.inf)


class Movers:
    """A room's movers (``World.movers``): one for each structure that has a ``move``, and any that a call moved."""

    def __init__(self, world: World) -> None:
        self.by_id = {sid: Mover(sid, st.move) for sid, st in world._placed.items() if st.move is not None}
        self.names = tuple(sorted({n for m in self.by_id.values() if m.move and m.move.when for part in m.move.when
                                   for n in part}))
        self.owed: set[str] = set()  # structures that arrived while a cutscene ran: whoever is in them is still to be freed
        self.first, self.seen = True, object()  # (the first frame puts each where its flags say, with no events)


def advance_structures(window: BehaviourWindow, dt: float, get_flag: Callable[..., bool] | None = None) -> None:
    """Once a frame (engine.game_runtime.tick, after ``refresh_structures``): aim each mover whose own flags changed, then
    move the ones that are not at their goal by ``dt``. ``get_flag``: the flags (None: as authored, Mesh Studio's edit mode).
    A frame of no length does nothing."""
    world = world_of(window)
    state = None if world is None else world.movers
    if world is None or dt <= 0.0:
        return
    if state is None:
        state = world.movers = Movers(world)
    if not state.by_id:
        return
    snap = None if get_flag is None else tuple(bool(get_flag(n, False)) for n in state.names)
    first = state.first
    if snap != state.seen or first:
        state.seen, state.first = snap, False
        for m in list(state.by_id.values()):
            if m.move is None or m.move.when is None:
                continue
            up = get_flag is not None and show_when_passes(m.move.when, get_flag)
            if up == m.up:
                continue  # (its own flags did not change: a call keeps what it set)
            was, m.up = m.up, up
            if was is None and m.called:
                continue  # (a call before the first frame stands)
            m.called = False
            m.aim(m.move.to if up else HOME, m.move.seconds, math.dist(m.move.to, HOME))
            if first and m.goal != HOME:  # (entered or loaded with its flags set: there already, no movement, no events)
                world.set_pose(m.sid, m.goal)
                world.settle()
    if first:  # (whoever a gate shuts on in a room entered or loaded: on the side they were on, whichever gate it is)
        for m in list(state.by_id.values()):
            _free(window, world, m.sid)
    if state.owed and getattr(window.cutscene_controller, "is_running", False) is not True:
        owed, state.owed = state.owed, set()
        for sid in owed:
            _free(window, world, sid)
    for m in list(state.by_id.values()):  # (a list: a handler may move a structure that has no move of its own)
        if world_of(window) is not world:
            return  # (a handler left the room: this loop is the old room's)
        at = world.pose.get(m.sid, HOME)
        if at == m.goal and not m.moving:
            continue
        if not m.moving:
            m.moving, m.held = True, False
            _tell(window, "structure_move_started", m.sid, to=_where(m))
        d = math.dist(m.goal, at)
        if d == 0.0:  # (there since the last frame: ended; not when a flag flickers through its goal)
            m.moving = False
            world.settle()
            _free(window, world, m.sid)
            if world.on_rest is not None:
                world.on_rest(m.sid, at)
            _tell(window, "structure_move_finished", m.sid, at=_where(m))
            continue
        step = math.inf if m.speed == math.inf else m.speed * dt
        new = m.goal if step >= d else _toward(at, m.goal, step / d)
        held = world.set_pose(m.sid, new, lambda box: _in_the_way(window, box))  # (somebody in the way: it waits)
        if held and not m.held:
            who = [str(getattr(s, "mesh_name", None) or getattr(s, "mesh_id", None) or "a character") for s in held]
            logger.info("[Mesh][HD-2D] structure '%s' waits for %s to step out of its way", m.sid, ", ".join(who))
            _tell(window, "structure_move_held", m.sid, who=who)
        m.held = bool(held)


NUDGES = tuple(sorted(((i, j) for i in range(-10, 11) for j in range(-10, 11) if (i or j) and i * i + j * j <= 100),
                      key=lambda ij: (ij[0] ** 2 + ij[1] ** 2, abs(ij[0]) < abs(ij[1]), ij)))  # (0.1 m steps, nearest first)


def _free(window: BehaviourWindow, world: World, sid: str) -> None:
    """Whoever cannot stand where the structure is (a movement ended or it was put there, nobody saw them) is put on a free
    spot, as ``refresh_structures`` does for a ``show_when``: the player too. First on the nearest spot a tenth of a metre
    at a time (the side they were on: the room's own search takes half a metre and the south one), and nobody while a
    cutscene runs (it may hold them in the air: the room puts them down when it is over)."""
    if getattr(window.cutscene_controller, "is_running", False) is True:
        world.movers.owed.add(sid)  # (when it is over)
        return
    for sprite in _in_the_way(window, world.box_of(sid)):
        if not world.stands(sprite):
            x, y = sprite.center_x, sprite.center_y
            for i, j in NUDGES:
                sprite.center_x, sprite.center_y = x + i * PIXELS_PER_METRE / 10, y + j * PIXELS_PER_METRE / 10
                if world.stands(sprite):
                    break
            else:
                sprite.center_x, sprite.center_y = x, y
        world.reseat(sprite)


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
    """Whoever walks (the player, and whatever carries a walking behaviour: a guard that has not taken a step too) that is
    alive and shown, with its feet (its body, whatever its height) near ``box`` (m). A coin, a drop or a chest does not walk."""
    from engine.behaviours.auto_attack import alive, centre_m  # noqa: PLC0415
    from engine.player_identity import find_player_sprite  # noqa: PLC0415

    controller = window.scene_controller
    player = find_player_sprite(controller)
    x0, y0, x1, y1 = box[0] - REACH_M, box[1] - REACH_M, box[2] + REACH_M, box[3] + REACH_M
    return [s for s in list(controller.all_sprites) if (s is player or walks(s)) and alive(s)
            and x0 <= centre_m(s)[0] <= x1 and y0 <= centre_m(s)[1] <= y1]


def _number(v: Any, limit: float) -> bool:
    """A real number (not True) within ``limit``: 10**400 is no number to compare."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v) and abs(v) <= limit
    except OverflowError:
        return False


def move_structure(window: BehaviourWindow, structure_id: str, x: float | None = None, y: float | None = None,
                   up: float | None = None, seconds: float = 0.0) -> None:
    """Put a structure of this room ``x``, ``y`` and ``up`` METRES from where it is placed (a part left out is 0), getting
    there in ``seconds`` (0: at the next frame, if nobody is in the way). All three left out (None): back to what its flags
    say, over its own ``move.seconds``. It works for a structure with no ``move`` of its own too, and from inside a handler
    of the events it sends. Forgotten when the room is left or a save is loaded: only flags are saved; only the structure's
    OWN flags, when they change, take it back from a call. ValueError for a structure this room has not, a number that is
    not finite (or a bool), offsets beyond 1000 m, or seconds outside 0 to 60; a room without HD-2D floors does nothing."""
    world = world_of(window)
    if world is None:
        return
    if structure_id not in world._placed:
        raise ValueError(f"move_structure: this room has no structure '{structure_id}'")
    parts = (x, y, up)
    for name, v in zip(("x", "y", "up"), parts):
        if v is not None and not _number(v, MOVE_LIMIT_M):
            raise ValueError(f"move_structure: {name} is in metres, finite and within {MOVE_LIMIT_M:g} (got {v!r})")
    if not _number(seconds, MOVE_MAX_SECONDS) or seconds < 0.0:
        raise ValueError(f"move_structure: seconds must be between 0 and {MOVE_MAX_SECONDS:g} (got {seconds!r})")
    state = world.movers
    if state is None:
        state = world.movers = Movers(world)
    m = state.by_id.setdefault(structure_id, Mover(structure_id, None))
    at = world.pose.get(structure_id, HOME)
    if all(v is None for v in parts):  # (back to what its flags say)
        m.called, m.up = False, None
        state.seen = object()  # (the flags are read again next frame)
        m.aim(HOME, m.move.seconds if m.move is not None else 0.0, math.dist(at, HOME))
        return
    goal = (float(x or 0.0), float(y or 0.0), float(up or 0.0))
    m.called = True
    m.aim(goal, float(seconds), math.dist(goal, at))
