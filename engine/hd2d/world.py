"""Height-aware movement for HD-2D scenes: floors, stairs and bridges (Milestone 16 Stage 3).

The collision world is built from the colliders authored in the structures' GLB files (``engine.hd2d.glb``:
``solid``, ``floor`` and ``wall`` nodes), placed like the structures, plus the scene's ground (solid). Positions are
metres (Mesh px / 32): x east, y north, z height. A character is its 2D footprint (the movement collider) and a body
``BODY`` m tall standing at an elevation. STEP, BODY and DEEP below are the base: a room's ``settings.hd2d.body_scale``
makes the World's own ``step``, ``body`` and ``deep`` (``body_sizes``), and everything here and in its readers (the
minimap, surface effects, melee line of sight, sound occlusion, the net authority's checks) asks those, so a game drawn
bigger than the base has characters that climb, wade and fit under decks in proportion. Scale 1 is the base.

One rule decides where a character may stand (``World.stand``), and movement, the NPC navigation grid and loading
all use it:

- it needs a walkable surface under its feet within ``STEP`` m of its current elevation, and stands on it. Floors
  connect only where their surfaces meet within a step: stairs and ramps do; a platform's edge does not (no
  falling, no jumping up);
- nothing may be inside its body: no solid's surface above its feet (it would be inside the solid), no floor lower
  than its head above it (a bridge deck is fine overhead only with headroom), no wall box overlapping it.

Movement is axis-separated like the 2D sweep, so characters slide along walls. The scene's 2D solids (wall tiles,
solid objects) still apply, to characters on their level. 2D scenes never build a world.

Rivers (#461 R3, ``settings.hd2d.rivers``): where a river's water stands more than ``DEEP`` m over a character's
feet, it can't stand there (deep water, like a ledge: walked up to, not into); shallower water is waded through,
its steps rippling the surface (``on_wade``). The water's surface is the river's own level where its ribbon lies
(``engine.hd2d.river.RiverIndex``: what is drawn), the feet the ground or floor under them: a bridge's deck above the
water is dry, the river's carved bed under it is as deep as the water over it. A waterfall's stretch (M17-W1,
``RiverIndex.falling_at``) is blocking water whatever its river's ``passable``: nobody wades into a fall.

One collision world (HD-2D online M1-A-1): ``build_world`` reads the models it needs itself (``engine.hd2d.glb``: PIL
only) and builds it; single-player (``engine.hd2d.runtime``), Mesh Studio and the graphics-free net authority all build
it there, and moving through it needs no Arcade (``World.move``'s ``sweep``: the 2D part). ``World.collision_digest`` is
a fingerprint of what it collides with, the same in every process.

Sculpted ground (Milestone 20A, ``engine.hd2d.terrain``) is the ground (solid, floor "ground"), read straight from
its heights where asked (``Terrain.surface_at``: the drawn triangle under the point), not stored as triangles; faces
too steep to stand on (``MAX_SLOPE``) are left out, so they stop characters like a ledge does. Walking up a gentle slope
is the rule above, frame by frame. ``update_terrain`` takes the edited heights (nothing to rebuild).
"""

from __future__ import annotations

import collections
import copy
import hashlib
import itertools
import json
import math
from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Callable, Generator, Iterable, Protocol, TypeVar

from engine.hd2d.placement import PIXELS_PER_METRE, elevation_px, place_point
from engine.hd2d.search import Planner, Search, planner_of
from engine.hd2d.settings import BODY, DEEP, STEP, Hd2dSettings
from engine.hd2d.walkers import WALKERS
from engine.physics_model import entity_aabb, feet_y

if TYPE_CHECKING:  # the reader is only needed where models are loaded (engine.hd2d.runtime)
    from engine.behaviour_window import BehaviourWindow
    from engine.hd2d.glb import Model
    from engine.hd2d.terrain import Terrain

Answer = TypeVar("Answer")

# STEP, BODY, DEEP (m) are the engine's base character, defined in engine.hd2d.settings (the room edits read them there)
SIZE_ROUNDING = 1e-4  # m: a room's character size other than 1: body this much less, step this much more (below)
DEEP_SLACK = 0.01  # m: ... give or take the ground's stored rounding (a quarter pixel), so 0.5 m stays wadeable
BLOCK_EXCESS = 0.02  # m: water that blocks (passable "block") is over its limit by its depth and this, wherever it is
POND_DRY = 0.05  # m: a pond drawn whatever the ground (not the sculpted ground's shore) is dry this far over its level
BLOCK_OUT = 0.25  # in blocking water, a step must take it out by at least this share of its length (``blocked``)
ESCAPE_SLACK = 0.05  # m: one found in deeper water may wade out through water this much deeper than around it (the
# carved bed's triangles between the samples taken; set once, so it never adds up)
WADE_STEP = 14.0 / PIXELS_PER_METRE  # m: a wading step every this far (as engine.behaviours.water_surface)
NAV_CELL = 0.5  # m: the navigation grid's cell
class Sweep(Protocol):
    """World.move's 2D move through its level's solids: engine.physics_runtime.move_entity_with_physics, or
    mesh_net.scene_room.move. ``push_out=False``: without its push out of wall tiles (physics_model.depenetrate)."""

    def __call__(self, sprite: Any, delta: tuple[float, float], solids: list[Any], /, *, push_out: bool = True) -> Any: ...


RESEAT_REACH = 24.0  # m: how far World.reseat looks for a spot
TOUCH = 1e-6  # m: the rescue's walk counts a hit only when it really enters a wall or solid (bare contact is none)
RESCUE_REACH = 10.0  # m: how far World.unstick looks (a deck or roof is rarely over 20 m across: the nearest edge is
# within half of it; a farther "nearest" is a guess, and the player is left where they are, with a warning)
OPEN_CELLS = 12  # cells (NAV_CELL apart) a character reaches from a spot it can "walk away from" (World.unstick)
KERB_CELLS = 40  # ... for a loaded player at a size under 1, who can't step off a kerb: fewer (10 m2) may be one
REACH_SPOTS = 20  # how many spots a look round (``_reach``) is as dear as, for who spreads a search over frames
NAV_HALF = (0.3, 0.19)  # m: half the footprint the navigation grid plans for (a character's feet box)
_RESEAT_OFFSETS = tuple((i, j) for _d, i, j in sorted(
    (math.hypot(i, j), i, j) for i in range(-int(RESEAT_REACH / NAV_CELL), int(RESEAT_REACH / NAV_CELL) + 1)
    for j in range(-int(RESEAT_REACH / NAV_CELL), int(RESEAT_REACH / NAV_CELL) + 1)
    if math.hypot(i, j) * NAV_CELL <= RESEAT_REACH))  # (cell offsets, nearest first, ties by cell)
_BUCKET = 2.0  # m: the spatial index's cell


def body_sizes(scale: float) -> tuple[float, float, float]:
    """(step, body, deep) m for a room's character size ``scale`` (``settings.hd2d.body_scale``): STEP, BODY and DEEP
    times it. Scale 1 is the constants exactly, so nothing changes (nor the collision digest). Any other scale rounds
    the two limits that decide by "exactly": the body 0.1 mm less and the step 0.1 mm more, because a model file
    stores 2.475 m as 2.4749999 (a float32), and a deck exactly a body's height up, or a stair exactly a step high,
    would be refused by a hair. The same 0.1 mm keeps terraces exactly a body apart two levels (``same_level``: a
    difference of the body or more is another level): a pair 2.475 m apart, however the two heights round, differs by
    at least 2.4749. 0.1 mm is far over what a model file (about 0.0001 mm) or a saved elevation (px to 0.001: 0.016
    mm) is off by, and far under anything a creator can see or place."""
    if scale == 1.0:
        return STEP, BODY, DEEP
    return STEP * scale + SIZE_ROUNDING, BODY * scale - SIZE_ROUNDING, DEEP * scale


DIGEST_VERSION = 1  # World.collision_digest's solver version: bump on any change to how support, collision or water
# are decided, here or in what it asks (engine.hd2d.river's RiverIndex, engine.water's outlines, engine.hd2d.terrain's
# surface_at). The constants above are in the digest itself, but for _BUCKET (which changes no outcome) and those that
# only a rescue reads, never a step (RESEAT_REACH, TOUCH, RESCUE_REACH, OPEN_CELLS, KERB_CELLS, REACH_SPOTS)


@dataclass(frozen=True)
class Surface:
    """One walkable triangle: z = a x + b y + c inside it."""

    floor: str  # "<structure id>/<collider node>" or "ground"
    solid: bool  # solid underneath (a platform) or open (a bridge deck)
    corners: tuple[tuple[float, float, float], ...]
    plane: tuple[float, float, float]
    box: tuple[float, float, float, float]  # x0, y0, x1, y1

    def height(self, x: float, y: float) -> float | None:
        (ax, ay, _), (bx, by, _), (cx, cy, _) = self.corners
        x0, y0, x1, y1 = self.box
        if x < x0 - 1e-6 or x > x1 + 1e-6 or y < y0 - 1e-6 or y > y1 + 1e-6:
            return None
        d1 = (x - bx) * (ay - by) - (ax - bx) * (y - by)
        d2 = (x - cx) * (by - cy) - (bx - cx) * (y - cy)
        d3 = (x - ax) * (cy - ay) - (cx - ax) * (y - ay)
        if (d1 < -1e-9 or d2 < -1e-9 or d3 < -1e-9) and (d1 > 1e-9 or d2 > 1e-9 or d3 > 1e-9):
            return None
        a, b, c = self.plane
        return a * x + b * y + c


@dataclass(frozen=True)
class Wall:
    name: str
    lo: tuple[float, float, float]
    hi: tuple[float, float, float]
    turned: tuple[float, float, float, float, float, float] | None = None  # centre x, y, half extents, cos, sin

    def overlaps(self, x: float, y: float, half_w: float, half_h: float) -> bool:
        """Whether a feet box centred at (x, y) overlaps the wall's footprint: its box, or, turned off the axes,
        the turned box itself (a separating-axis test on the wall's own two axes)."""
        if not (self.lo[0] < x + half_w and self.hi[0] > x - half_w and self.lo[1] < y + half_h
                and self.hi[1] > y - half_h):
            return False
        if self.turned is None:
            return True
        cx, cy, ex, ey, c, s = self.turned
        dx, dy = x - cx, y - cy
        return (abs(dx * c + dy * s) < ex + half_w * abs(c) + half_h * abs(s)
                and abs(-dx * s + dy * c) < ey + half_w * abs(s) + half_h * abs(c))


def _segment_crosses(wall: Wall, x0: float, y0: float, x1: float, y1: float) -> bool:
    """Whether the segment (x0, y0)-(x1, y1) (m) touches the wall's footprint: its box, or its turned box in the
    wall's own frame (Liang-Barsky clipping)."""
    from engine.combat_phases import segment_hits_box  # noqa: PLC0415  (pure; combat_phases imports nothing here)

    if wall.turned is None:
        return segment_hits_box((x0, y0), (x1, y1), (wall.lo[0], wall.lo[1]), (wall.hi[0], wall.hi[1]))
    cx, cy, ex, ey, c, s = wall.turned
    u0, v0 = (x0 - cx) * c + (y0 - cy) * s, -(x0 - cx) * s + (y0 - cy) * c
    u1, v1 = (x1 - cx) * c + (y1 - cy) * s, -(x1 - cx) * s + (y1 - cy) * c
    return segment_hits_box((u0, v0), (u1, v1), (-ex, -ey), (ex, ey))


def _swept_hits(wall: Wall, x0: float, y0: float, x1: float, y1: float, hw: float, hh: float) -> bool:
    """Whether a feet box (half sides ``hw``, ``hh`` m) moved along the segment (x0, y0)-(x1, y1) touches the wall's
    footprint, exactly: the segment against the footprint grown by the box (in the wall's own frame where it is turned).
    However thin the wall or the box, nothing slips between two samples. Bare contact is no hit (the grown footprint is
    ``TOUCH`` m smaller): a character standing against a wall can walk straight away from it or along it, but the segment
    must really enter the wall's footprint to cross it."""
    from engine.combat_phases import segment_hits_box  # noqa: PLC0415  (pure; combat_phases imports nothing here)

    if wall.turned is None:
        return segment_hits_box((x0, y0), (x1, y1), (wall.lo[0] - hw + TOUCH, wall.lo[1] - hh + TOUCH),
                                (wall.hi[0] + hw - TOUCH, wall.hi[1] + hh - TOUCH))
    cx, cy, ex, ey, c, s = wall.turned
    ex, ey = ex + hw * abs(c) + hh * abs(s) - TOUCH, ey + hw * abs(s) + hh * abs(c) - TOUCH
    u0, v0 = (x0 - cx) * c + (y0 - cy) * s, -(x0 - cx) * s + (y0 - cy) * c
    u1, v1 = (x1 - cx) * c + (y1 - cy) * s, -(x1 - cx) * s + (y1 - cy) * c
    return segment_hits_box((u0, v0), (u1, v1), (-ex, -ey), (ex, ey))


def _surface(floor: str, solid: bool, corners: tuple[tuple[float, float, float], ...]) -> Surface | None:
    (x1, y1, z1), (x2, y2, z2), (x3, y3, z3) = corners
    det = (x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1)
    if abs(det) < 1e-12:
        return None  # seen edge-on from above: nothing to stand on
    a = ((z2 - z1) * (y3 - y1) - (z3 - z1) * (y2 - y1)) / det
    b = ((x2 - x1) * (z3 - z1) - (x3 - x1) * (z2 - z1)) / det
    xs, ys = (x1, x2, x3), (y1, y2, y3)
    return Surface(floor, solid, corners, (a, b, z1 - a * x1 - b * y1), (min(xs), min(ys), max(xs), max(ys)))


# the sculpted ground as heights_at reports it (its height comes from Terrain.surface_at; this says what it is)
_GROUND = Surface("ground", True, ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)), (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 0.0))
_MAX_SLOPE = 0.7  # engine.hd2d.terrain.MAX_SLOPE (not imported here: 2D rooms never load the terrain module)


_place = place_point  # (its old name here: a collider point placed as the structure is drawn)


def _box_of(parts: tuple[list[Surface], list[Wall]]) -> tuple[float, float, float, float]:
    """One box (x0, y0, x1, y1; m) round these floors and walls."""
    boxes = [s.box for s in parts[0]] + [(w.lo[0], w.lo[1], w.hi[0], w.hi[1]) for w in parts[1]]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
            max(b[3] for b in boxes)) if boxes else (0.0, 0.0, 0.0, 0.0)


def _wall(name: str, lo: tuple[float, float, float], hi: tuple[float, float, float], at: tuple[float, float, float],
          turn: float, scale: float) -> Wall:
    """A wall collider placed in the room. Turned by a right angle (or not at all) it is one exact box. At any other
    turn it keeps the turned box itself: the box round its turned corners covers far more than the wall (a bridge
    turned 74 degrees: its railings' boxes covered the deck between them). One collider however big the wall."""
    corners = [_place((x, y, z), at, turn, scale) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    xs, ys, zs = [p[0] for p in corners], [p[1] for p in corners], [p[2] for p in corners]
    box_lo, box_hi = (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))
    if math.isclose(turn % 90.0, 0.0, abs_tol=1e-6) or math.isclose(turn % 90.0, 90.0, abs_tol=1e-6):
        return Wall(name, box_lo, box_hi)
    cx, cy, _ = _place(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, 0.0), at, turn, scale)
    a = math.radians(turn)
    turned = (cx, cy, (hi[0] - lo[0]) * scale / 2, (hi[1] - lo[1]) * scale / 2, math.cos(a), math.sin(a))
    return Wall(name, box_lo, box_hi, turned)


def _all_at_once(search: Generator[None, None, Answer]) -> Answer:
    """What a search finds, in one go."""
    while True:
        try:
            next(search)
        except StopIteration as done:
            answer: Answer = done.value
            return answer


def scale_of(world: Any) -> float:
    """A room's character size (``World.scale``), 1 where there is no World (a 2D room) or what stands in for one."""
    return world.scale if isinstance(world, World) else 1.0


def body_of(world: Any) -> float:
    """The body (m) a room's characters stand under decks by (``World.body``): BODY without a World."""
    return world.body if isinstance(world, World) else BODY


def step_of(world: Any) -> float:
    """The step (m) a room's characters climb (``World.step``): STEP without a World."""
    return world.step if isinstance(world, World) else STEP


def _character(solid: Any) -> bool:
    """Whether a scene solid is someone who moves, not a thing: the player (``engine.player_identity``'s rule on its entity: the
    tag, or a PlayerController) or one carrying a walking behaviour (``engine.hd2d.walkers.WALKERS``). Not somebody who only
    stands (a villager who talks, a vendor), not a crate a cutscene once moved: a route goes round those. The net authority's
    Body has no behaviour list: its entity's own is read."""
    from engine.player_identity import is_player_payload  # noqa: PLC0415

    data = getattr(solid, "mesh_entity_data", None)
    if is_player_payload(data):
        return True
    names = getattr(solid, "mesh_behaviours", None)
    if names is None:
        names = [e if isinstance(e, str) else e.get("type") for e in (data or {}).get("behaviours") or () if isinstance(e, (str, dict))]
    return not WALKERS.isdisjoint(names)


def _on_level(solid: Any, z: float, body: float = BODY, step: float = STEP) -> bool:
    """Whether a scene 2D solid stands in the way of a character whose feet are at ``z`` m: within a body's height of
    it (``body``, ``step``: the room's, World.body and World.step). A water surface that blocks (Walk through it: Off)
    is its level only: a character on a bridge deck a step or more above it walks over it (Lakeside Village: a
    non-walkable inlet's box blocked its own footbridge)."""
    e = elevation_of(solid)
    if "WaterSurface" in (getattr(solid, "mesh_behaviours", None) or ()):
        return e - body < z < e + step
    return abs(e - z) < body


def same_level(world: World | None, a: Any, b: Any) -> bool:
    """Whether ``a`` and ``b`` (sprites or bodies: an entity ``elevation`` and a collider or picture box) are on one
    level, so one may use, attack or pick up the other (M3-4, owner decision D8). The one rule interaction, combat and
    pickups ask, in single-player (engine.interaction, the Hitbox, Projectile, DamageOnTouch and Collectible
    behaviours) and in the net authority (mesh_net.scene_room). Always true without an HD-2D World (a 2D room, or
    ``world`` None): nothing changes there.

    In an HD-2D room both must hold:

    - **vertical reach**: their elevations are less than the body (BODY, 1.5 m, a character's height, times the room's
      ``body_scale``; ``World.body``) apart. BODY because
      World.stand keeps that much clear over a character's feet: two floors characters stand on, one over the other,
      are never closer, so anything nearer is no stacked floor. A 2 m bridge deck and the ground under it are out of
      reach; two on one staircase or slope within reach are in it (72 px across, the interaction reach, is about
      1.1 m up the floors demo's stairs), as are one at the top of the stairs and one on the landing beside it;
    - **no floor between them**: at the lower one's place (its box's centre: where World.move stands a character)
      no structure's floor (World.heights_at) lies above a step over its feet and below a step over the higher one's:
      the higher one's supporting floor, or any other, over the lower one. This refuses a lever, item or enemy set
      under a deck lower than BODY, from the deck. A standing character never has a floor within BODY over it
      (World.stand), so between characters the reach decides. The ground (flat or sculpted, floor "ground") is never
      counted: a heightfield can't lie between two things above it, and counting it would refuse an object on a slope
      whose collider is off its centre (Studio stands one at its centre), or one a later terrain raise left buried.

    What it doesn't see: a floor that, over the lower one, is more than a step above the higher one. An open ramp or
    arched bridge climbing on overhead is one: a character on it at 1.25 m and one on the ground below where it is
    1.65 m up are judged one level. Directly under a character on it, nothing is (BODY's clearance), and no model
    Mesh ships makes such a place; checking higher would refuse stair and slope neighbours far more often.

    Elevation is what each entity records: a character's as World.move sets it, anything never moved as saved. No
    recorded floor (``mesh_hd2d_floor``) is read, so objects never moved need none, and both runtimes, sharing the
    World, decide alike. An attack asks about the attacker, not its hitbox or shot (``mesh_attacker``, set by Combat
    and Shooter; the authority asks about the player): out ahead on a stair, a hitbox at the attacker's feet height
    would be under the stair."""
    if not isinstance(world, World):
        return True
    za, zb = elevation_of(a), elevation_of(b)
    if abs(za - zb) >= world.body:
        return False
    low, (z0, z1) = (a, (za, zb)) if za <= zb else (b, (zb, za))
    box = entity_aabb(low)
    return not any(z0 + world.step < h < z1 + world.step and s.floor != _GROUND.floor
                   for h, s in world.heights_at(box.x / PIXELS_PER_METRE, box.y / PIXELS_PER_METRE))


def door_level(world: World | None, area: Any) -> Any:
    """What same_level asks about for a walk-in door (M3-3): its doorway ``area`` (center_x, center_y, width, height
    px: the box a player walks into; ``mesh_entity_data``: the door's entity) at the floor a character stands on there
    (World.stand, at the area's centre) nearest the door's saved elevation, or at its saved elevation where none is (and
    always without an HD-2D World). A door added in Studio on a floor saves that floor's height; one made by an older Mesh, or on
    ground sculpted up afterwards, is saved at 0: it is on that floor, the only one to stand on there; one under an open
    deck, where the ground and the deck both stand, stays on the floor nearest what it saved (midway: the lower).
    Single-player's SceneTransition and the net authority's doors both ask this, so they decide alike.

    One point decides it: the doorway's centre. An area across a floor's edge is on whatever floor is under its
    centre, and one whose centre is on a railing or other collider gets whatever stands there (its saved elevation if
    nothing does)."""
    z = floor_near(world, area.center_x, area.center_y, elevation_of(area))
    return SimpleNamespace(center_x=area.center_x, center_y=area.center_y, width=area.width, height=area.height,
                           mesh_entity_data={"elevation": round(z * PIXELS_PER_METRE, 3)})


def floor_near(world: World | None, x: float, y: float, z: float) -> float:
    """The floor (m) a character stands on at (x, y) px (World.stand, at that point) nearest ``z`` m (midway: the
    lower), or ``z`` where none is (and always without an HD-2D World). door_level's doorway and a door's arrival spot
    (engine.scene_runtime.spawn.arrive) both stand by it."""
    if isinstance(world, World):
        found = floor_at(world, x / PIXELS_PER_METRE, y / PIXELS_PER_METRE, z)
        if found is not None:
            return found
    return z


def floor_at(world: World, x: float, y: float, z: float) -> float | None:
    """The floor (m) a character could stand on at (x, y) m (World.stand, at that point) nearest ``z`` m (midway: the
    lower), or None where there is none (deep water, past the world's edge). floor_near stands by it; a footprint's
    corners lie on it (engine.surface_fx)."""
    found = {where[0] for h, _s in world.heights_at(x, y) if (where := world.stand(x, y, h, 0.0, 0.0)) is not None}
    return min(found, key=lambda h: (abs(h - z), h)) if found else None


def elevation_of(sprite: Any) -> float:
    """A sprite's elevation in metres (its entity's ``elevation`` px)."""
    return elevation_px(sprite) / PIXELS_PER_METRE


def world_of(window: BehaviourWindow) -> World | None:
    """The room's World (``window.hd2d_world``), or None: a 2D room, or a stand-in window without one."""
    world = getattr(window, "hd2d_world", None)
    return world if isinstance(world, World) else None


def awaits_floor(sprite: Any) -> bool:
    """Whether the room still has to put this body on a floor (engine.hd2d.runtime.put_down_the_moved): it is marked as waiting
    for the place where it is NOW, and does not stand there. The mark alone is not enough: every walker is marked when the room
    starts, and one that stands keeps it."""
    wait = getattr(sprite, "mesh_hd2d_wait", None)
    return wait is not None and wait[0][0] == place_of(sprite) and getattr(sprite, "mesh_hd2d_stood", None) != wait[0]


def place_of(sprite: Any) -> tuple[float, float, float]:
    """Where a character is: x, y (px) and its elevation (m)."""
    return sprite.center_x, sprite.center_y, elevation_of(sprite)


def put_down(world: World | None, sprite: Any) -> None:
    """A character set down where it is without walking there (a schedule's next place): it stands on the floor there
    nearest its elevation (``floor_near``, an arrival spot's rule). Nothing in a room without one."""
    data = getattr(sprite, "mesh_entity_data", None)
    if world is not None and isinstance(data, dict):
        feet = entity_aabb(sprite)
        data["elevation"] = round(floor_near(world, feet.x, feet.y, elevation_of(sprite)) * PIXELS_PER_METRE, 3)


def walk(window: Any, sprite: Any, dx: float, dy: float) -> bool:
    """Move a character by (dx, dy) px over its room's HD-2D floors (``window.hd2d_world``): World.move, the player's
    own movement, blocked by the walls and by the scene's 2D solids on its level, its elevation following the floor up
    and down steps and slopes. False, and nothing moved, in a room without a World (a 2D room): the caller's 2D move
    then. The Patrol and PatrolPath behaviours walk by it (#806 E17), and so does everything that moves through the
    scene's mover (SceneController.move_entity_with_collision: EnemyAI, Wander, FollowTarget...). What a sequence
    carries as it is (``World.floats``: a boat) moves in 2D.

    One off any floor (World.move would never move it) is put on one by engine.hd2d.runtime.put_down_the_moved, once a
    frame, after everybody's update. Where no game loop does that (``World.tended``), its first walk does, once per
    sprite (World.reseat)."""
    world = world_of(window)
    if world is None or getattr(sprite, "mesh_hd2d_floats", False):
        return False
    if not world.tended and not getattr(sprite, "mesh_hd2d_seated", False):
        sprite.mesh_hd2d_seated = True
        world.reseat(sprite)
    if dx or dy:
        world.move(sprite, (dx, dy), getattr(getattr(window, "scene_controller", None), "solid_sprites", None))
    return True


class World:
    def __init__(self, settings: Hd2dSettings, models: dict[str, Model], ponds: tuple[Any, ...] = ()) -> None:
        # the room's character size (settings.hd2d.body_scale): what every limit below is, not the constants
        self.scale = float(getattr(settings, "body_scale", 1.0))
        self.step, self.body, self.deep = body_sizes(self.scale)
        self.over = self.step  # m: the wall it steps over (``unstick`` alone tells it from the step)
        self.at_once, self.frame, self.since = False, 0, 0.0  # (its own: a cutscene is just over; looks; when play went on)
        self.tended = False  # a running game puts those off any floor on one (engine.hd2d.runtime.put_down_the_moved)
        self._walls_index: tuple[list[Wall], int, dict[tuple[int, int], list[Wall]]] | None = None
        self.surfaces: list[Surface] = []
        self.walls: list[Wall] = []
        self._models = models
        self._placed = {st.id: st for st in settings.structures}
        self.pose: dict[str, tuple[float, float, float]] = {}  # structure id -> (x, y, up) m it is moved off its place
        self.layout = 0  # counts what changed the floors and walls for good (a structure hidden, shown, or arrived)
        self.movers: Any = None  # engine.hd2d.movers.Movers: made on its first frame
        self._baked: dict[str, tuple[list[Surface], list[Wall]]] = {}
        for st in settings.structures:
            self._baked[st.id] = self._bake(st.id, (0.0, 0.0, 0.0))
            self.surfaces += self._baked[st.id][0]
            self.walls += self._baked[st.id][1]
        g = settings.ground
        self.terrain: Terrain | None = None
        if g is not None and g.terrain is not None:  # sculpted ground (Milestone 20A): read from its heights
            from engine.hd2d.terrain import Terrain  # noqa: PLC0415

            self.terrain = Terrain.from_ground(g)
        elif g is not None:  # the ground: solid, the whole of it walkable
            z = g.elevation / PIXELS_PER_METRE
            (x0, y0), (x1, y1) = [(v[0] / PIXELS_PER_METRE, v[1] / PIXELS_PER_METRE) for v in (g.lo, g.hi)]
            for tri in (((x0, y0, z), (x1, y0, z), (x1, y1, z)), ((x0, y0, z), (x1, y1, z), (x0, y1, z))):
                surface = _surface("ground", True, tri)
                if surface is not None:
                    self.surfaces.append(surface)
        self.hidden: frozenset[str] = frozenset()  # structures whose show_when the flags don't meet: collide with nothing
        self._index: dict[tuple[int, int], list[Surface]] = {}
        for surface in self.surfaces:
            self._add_to_index(surface)
        self._flat_z = g.elevation / PIXELS_PER_METRE if g is not None else 0.0
        from engine.hd2d.river import RiverIndex  # noqa: PLC0415

        # (none: nothing to ask; ``ponds``, engine.hd2d.river.Pond: a river flowing into one has no water in it, R4)
        self.rivers = RiverIndex(settings.rivers, ponds)
        self._river_specs, self._pond_specs = tuple(settings.rivers), tuple(ponds)  # (collision_digest)
        # R4B: how far into each river's water characters may go (engine.water.PASSABLE), and the ponds that limit it
        # (blocking or waded to a depth; not one shown only when flags say: its own 2D box, which its flags hide, as
        # before), by their outline: where their water is drawn. Their 2D boxes are then not met here (``_step``)
        self._river_rules = {r.id: (r.passable, r.wade_depth) for r in settings.rivers}
        from engine.water import blocks, extent  # noqa: PLC0415

        self.ponds = []
        for pond in ponds:
            if pond.gated or not (blocks(pond.water) or pond.water.passable == "wade"):
                continue
            w, h = extent(pond.water)
            cx, cy = pond.centre[0] / PIXELS_PER_METRE, pond.centre[1] / PIXELS_PER_METRE
            box = (cx - w / 2 / PIXELS_PER_METRE, cy - h / 2 / PIXELS_PER_METRE,
                   cx + w / 2 / PIXELS_PER_METRE, cy + h / 2 / PIXELS_PER_METRE)
            self.ponds.append((pond, box))
        self._pond_ids = {pond.id for pond, _box in self.ponds}
        self._wet = bool(self.rivers) or bool(self.ponds)  # (any water with a limit: else nothing to ask)
        self.camera_bounds = getattr(getattr(settings, "camera", None), "bounds", None)  # px: what engine.minimap frames
        self.on_pose: Any = None  # called (structure id, (x, y, up) m) when a structure has moved: the picture follows
        self.on_rest: Any = None  # called (structure id, (x, y, up) m) when its movement has ended
        self.on_wade: Any = None  # called (sprite, (x, y) px, river id) for each wading step (engine.hd2d.runtime)
        self._models = models
        self.set_scatter(settings.scatter)
        self._measure()

    def _bake(self, sid: str, off: tuple[float, float, float]) -> tuple[list[Surface], list[Wall]]:
        """One structure's floors and walls where it is now: its place and ``off`` (m) from it."""
        st, surfaces, walls = self._placed[sid], [], []
        at = (st.x / PIXELS_PER_METRE + off[0], st.y / PIXELS_PER_METRE + off[1], st.elevation / PIXELS_PER_METRE + off[2])
        for col in self._models[st.model].colliders:
            floor = f"{st.id}/{col.node}"
            if col.kind == "wall":
                walls.append(_wall(floor, col.lo, col.hi, at, st.rotation, st.scale))
                continue
            for a, b, c in col.triangles:
                placed = (_place(a, at, st.rotation, st.scale), _place(b, at, st.rotation, st.scale),
                          _place(c, at, st.rotation, st.scale))
                surface = _surface(floor, col.kind == "solid", placed)
                if surface is not None:
                    surfaces.append(surface)
        return surfaces, walls

    def box_of(self, sid: str) -> tuple[float, float, float, float]:
        """Where a structure's floors and walls are now, as one box (x0, y0, x1, y1; m)."""
        return _box_of(self._baked[sid])

    def set_pose(self, sid: str, off: tuple[float, float, float],
                 near: Callable[[tuple[float, float, float, float]], Iterable[Any]] = lambda _box: ()) -> list[Any]:
        """Move a structure's floors and walls to ``off`` (m) from its place: only its own are made again, and only they
        leave and join the index. ``near(box)`` (x0, y0, x1, y1; m: where it was and is) names who may be in the way: if one
        of them could stand before and could not after, nothing moves and this is False (it holds). ``settle`` after the last
        step: what keeps a picture of the floors (routes' grid, maps, who stands) is told only then. Returns who holds it (none:
        it moved)."""
        was, old, new = self.pose.get(sid, (0.0, 0.0, 0.0)), self._baked[sid], self._bake(sid, off)
        box = _box_of((old[0] + new[0], old[1] + new[1]))
        before = [c for c in near(box) if self.stands(c)]
        self._swap(sid, old, new, off)
        if held := [c for c in before if not self.stands(c)]:
            self._swap(sid, new, old, was)
            return held
        if self.on_pose is not None:
            self.on_pose(sid, off)
        return []

    def _swap(self, sid: str, old: tuple[list[Surface], list[Wall]], new: tuple[list[Surface], list[Wall]],
              off: tuple[float, float, float]) -> None:
        self._baked[sid], self.pose[sid] = new, off
        if sid in self.hidden:
            return
        gone = {id(s) for s in old[0]}
        for key in {(i, j) for s in old[0] for i in range(math.floor(s.box[0] / _BUCKET), math.floor(s.box[2] / _BUCKET) + 1)
                    for j in range(math.floor(s.box[1] / _BUCKET), math.floor(s.box[3] / _BUCKET) + 1)}:
            self._index[key] = [t for t in self._index.get(key, ()) if id(t) not in gone]
        self.surfaces = [s for s in self.surfaces if id(s) not in gone] + new[0]
        for s in new[0]:
            self._add_to_index(s)
        gone_walls = {id(w) for w in old[1]}
        self.walls = [w for w in self.walls if id(w) not in gone_walls] + new[1]

    def settle(self) -> None:
        """The floors and walls are as they are for now: what keeps a picture of them (routes' grid, maps, who stands)
        takes the new one."""
        self.layout += 1
        self._measure()

    def _add_to_index(self, surface: Surface) -> None:
        x0, y0, x1, y1 = surface.box
        for i in range(math.floor(x0 / _BUCKET), math.floor(x1 / _BUCKET) + 1):
            for j in range(math.floor(y0 / _BUCKET), math.floor(y1 / _BUCKET) + 1):
                self._index.setdefault((i, j), []).append(surface)

    def _measure(self) -> None:
        boxes = [s.box for s in self.surfaces]
        if self.terrain is not None:
            t = self.terrain
            boxes.append((t.origin[0] / PIXELS_PER_METRE, t.origin[1] / PIXELS_PER_METRE,
                          (t.origin[0] + t.size[0]) / PIXELS_PER_METRE, (t.origin[1] + t.size[1]) / PIXELS_PER_METRE))
        self.bounds = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes),
                       max(b[3] for b in boxes)) if boxes else (0.0, 0.0, 0.0, 0.0)
        self._nav: dict[tuple[int, int], list[float]] | None = None  # (the walkable cells worked out so far)
        self._nav_none: set[tuple[int, int]] = set()  # (the unwalkable ones)
        self._nav_all = False  # (every cell of the room is worked out)

    def set_hidden(self, ids: frozenset[str]) -> None:
        """Structures the flags hide (``show_when``) have no floors and no walls until shown again; the ground, the
        scatter's walls and the rest stay. A structure's floor is named ``<id>/<node>`` (ids have no '/')."""
        if ids == self.hidden:
            return
        self.hidden = ids
        ground = [s for s in self.surfaces if "/" not in s.floor]
        self.surfaces = [s for sid, (ss, _w) in self._baked.items() if sid not in ids for s in ss] + ground
        scatter = [w for w in self.walls if w.name.startswith("scatter:")]
        self.walls = [w for sid, (_s, ws) in self._baked.items() if sid not in ids for w in ws] + scatter
        self._index = {}
        for surface in self.surfaces:
            self._add_to_index(surface)
        self.settle()

    def reseat(self, sprite: Any) -> bool:
        """Put a character that can't stand where it is (a structure appeared over it, or the floor under it went) on
        a spot it can, True if it moved. A character that can still stand is only settled on the floor now under it
        (its recorded floor may have been the hidden structure's). One whose floor went DROPS first, to the highest
        floor under it at that spot. Failing that, the nearest spot within ``RESEAT_REACH`` m (``stand``, no
        whole-room grid is built, and only the walls near are checked) at its own height (the same height: floors
        within a step of it, never up on the roof of what has just appeared; not necessarily the same connected floor),
        then at any height. Where nothing is found it stays: nothing is guessed. The nearest spot may be across a
        wall."""
        return _all_at_once(self._reseat(sprite))

    def _reseat(self, sprite: Any) -> Generator[None, None, bool]:
        """``reseat``, a step for each spot it looks at."""
        box = entity_aabb(sprite)
        hw, hh = box.w / 2 / PIXELS_PER_METRE, box.h / 2 / PIXELS_PER_METRE
        x, y, z = box.x / PIXELS_PER_METRE, box.y / PIXELS_PER_METRE, elevation_of(sprite)
        if self._settle(sprite, x, y, z, hw, hh):
            return False
        under = self.heights_at(x, y)
        if not any(abs(h - z) <= self.step for h, _s in under):  # (its floor went: it falls to the next one down)
            for h in sorted({h for h, _s in under if h <= z}, reverse=True):
                if self._settle(sprite, x, y, h, hw, hh):
                    return True
        for own_height in (True, False):
            for n, (i, j) in enumerate(_RESEAT_OFFSETS):
                cx, cy = x + i * NAV_CELL, y + j * NAV_CELL
                levels = sorted({h for h, _s in self.heights_at(cx, cy)}, key=lambda h: abs(h - z))
                if own_height:
                    levels = [z] if levels and abs(levels[0] - z) <= self.step else []
                if levels or n % 8 == 0:  # (no floor there: eight are as dear as one with)
                    yield
                for h in levels:
                    if self.stand(cx, cy, h, hw, hh, walls=self._walls_in(cx - hw, cy - hh, cx + hw, cy + hh)) is not None:
                        sprite.center_x += (cx - x) * PIXELS_PER_METRE
                        sprite.center_y += (cy - y) * PIXELS_PER_METRE
                        self._settle(sprite, cx, cy, h, hw, hh)
                        return True
        return False

    def settle_here(self, sprite: Any) -> bool:
        """Stand a character on a floor at its very spot, the nearest one that isn't above it, else the nearest above (set
        down on a terrace it stands on it, not inside). Where the bare spot has a floor at its own height, only that one
        counts: one set down a hand into a bridge's side is under the bridge, not on it. False, and nothing changed, where
        it fits on none."""
        box, z = entity_aabb(sprite), elevation_of(sprite)
        x, y, hw, hh = (v / PIXELS_PER_METRE for v in (box.x, box.y, box.w / 2, box.h / 2))
        if self.stand(x, y, z, 0.0, 0.0, allow=1e9, block=1e9) is not None:
            return self._settle(sprite, x, y, z, hw, hh)
        return any(self._settle(sprite, x, y, h, hw, hh)
                   for h in sorted({h for h, _s in self.heights_at(x, y)}, key=lambda h: (h > z + self.step, abs(h - z))))

    def stands(self, sprite: Any) -> bool:
        """Whether a character can stand where it is: neither hanging, nor in the ground or a wall, nor under a floor too
        low for it. Water is left out: from water too deep for it ``move`` lets it wade out by itself."""
        box = entity_aabb(sprite)
        return self.stand(box.x / PIXELS_PER_METRE, box.y / PIXELS_PER_METRE, elevation_of(sprite), box.w / 2 / PIXELS_PER_METRE,
                          box.h / 2 / PIXELS_PER_METRE, allow=1e9, block=1e9) is not None

    def floats(self, sprite: Any) -> bool:
        """Whether something is no walker: it hangs in the air, or lies on a river's or pond's water: its height is the
        water's, not the bed's (one wading stands on the bed, however deep). A sequence's ``move_to`` carries it at the
        height it has, as a cutscene's ``move_entity`` does."""
        from engine.water import inside  # noqa: PLC0415

        if not self.stands(sprite):
            return True
        box, z = entity_aabb(sprite), elevation_of(sprite)
        x, y = box.x / PIXELS_PER_METRE, box.y / PIXELS_PER_METRE
        floor = max(h for h, _s in self.heights_at(x, y) if abs(h - z) <= self.step)
        levels = [pond.level / PIXELS_PER_METRE for pond in self._pond_specs if inside(pond.water, pond.centre, (box.x, box.y))]
        river = self.rivers.level_at(x, y) if self.rivers else None
        return any(level > floor and abs(z - level) < abs(z - floor) for level in [*levels, *([river[0]] if river else [])])

    def search(self, sprite: Any, solids: Iterable[Any]) -> Generator[None, None, None]:
        """Put a character that can't stand where it is on a floor, a step for each spot looked at. In a room whose
        character size isn't 1 first as a loaded save's player (``unstick``: a spot it could have walked to); else, or
        where there is none, ``reseat``: the floor under it, or the nearest spot."""
        if self.scale == 1.0 or (yield from self._unstick(sprite, solids)) == "none":
            yield from self._reseat(sprite)

    def unstick(self, sprite: Any, solids: Iterable[Any] = ()) -> str:
        """A save loaded into a room whose character size is not the one it was made in (``body_scale``): where the
        character no longer fits (a deck now too low over it, a wall box now taller than a step), it is put on the
        nearest spot it can stand on and walk away from (``OPEN_CELLS`` cells of room round it, so never a pocket it
        would sit in again) that it could have WALKED to when the save was made: at the saved height, along a straight
        line that crosses no wall, no 2D solid of ``solids`` (locked doors, bars, people) on its level, no water it
        couldn't wade and no ledge, judged with the smaller of size 1 and the room's own size (what it could do then),
        within ``RESCUE_REACH`` m. At a size under 1 one who stands but can't walk away (``KERB_CELLS``: on a kerb) is
        put off it the same way, with size 1's step down but its own over walls (a rail it can't step over keeps it in).
        Returns "fits" (it stands where it is: nothing is touched, not even its elevation), "moved", or "none" (no such
        spot: it stays where it is, nothing guessed)."""
        return _all_at_once(self._unstick(sprite, solids))

    def _unstick(self, sprite: Any, solids: Iterable[Any]) -> Generator[None, None, str]:
        """``unstick``, a step for each spot it looks at."""
        box = entity_aabb(sprite)
        hw, hh = box.w / 2 / PIXELS_PER_METRE, box.h / 2 / PIXELS_PER_METRE
        x, y, z = box.x / PIXELS_PER_METRE, box.y / PIXELS_PER_METRE, elevation_of(sprite)
        stands = self.stand(x, y, z, hw, hh) is not None
        walker = copy.copy(self)  # (the same floors and walls, the sizes it had when it was saved: shallow, read only)
        walker.step, walker.body, walker.deep = body_sizes(min(1.0, self.scale))
        walker.over = walker.step
        own: set[tuple[int, int]] = set()  # (on a kerb: where it can walk as it is)
        if stands:
            if self.scale >= 1.0 or len(own := self._reach(x, y, z, hw, hh, KERB_CELLS)) >= KERB_CELLS:
                return "fits"
            walker.step = STEP  # (size 1 stepped off a kerb; over walls its own step, so a rail keeps it in)
            if len(walker._reach(x, y, z, hw, hh, KERB_CELLS)) <= len(own):
                return "fits"  # (a small place, but no kerb: size 1 got no farther)
        cells = KERB_CELLS if stands else OPEN_CELLS
        barriers = [(s, entity_aabb(s)) for s in solids if s is not sprite
                    and (getattr(s, "mesh_entity_data", None) or {}).get("id") not in self._pond_ids]
        for i, j in _RESEAT_OFFSETS:
            if math.hypot(i, j) * NAV_CELL > RESCUE_REACH:
                break
            yield
            if (i, j) in own:
                continue
            cx, cy = x + i * NAV_CELL, y + j * NAV_CELL
            near = self._walls_in(cx - hw, cy - hh, cx + hw, cy + hh)
            down = walker.stand(cx, cy, z, hw, hh, walls=near) if stands else None  # (more than its own step down)
            where = self.stand(cx, cy, z if down is None else down[0], hw, hh, walls=near)
            if where is None or not walker._walk_clear((x, y, z), (cx, cy, where[0]), hw, hh, barriers):
                continue
            yield from itertools.repeat(None, REACH_SPOTS)
            if len(self._reach(cx, cy, where[0], hw, hh, cells)) < cells:
                continue
            sprite.center_x += (cx - x) * PIXELS_PER_METRE
            sprite.center_y += (cy - y) * PIXELS_PER_METRE
            self._settle(sprite, cx, cy, where[0], hw, hh)
            return "moved"
        return "fits" if stands else "none"

    def _walk_clear(self, start: tuple[float, float, float], end: tuple[float, float, float], hw: float, hh: float,
                    barriers: list[tuple[Any, Any]]) -> bool:
        """Whether a character with this World's sizes and a feet box of half sides ``hw``, ``hh`` could walk from
        ``start`` (x, y, floor m) to ``end`` along the straight line: its feet box can stand (``stand``: floors within
        a step of the last, walls, water) at every point 0.25 m apart, sweeps through no wall (``_swept_hits``: exact,
        so a thin railing between two points, or a small feet box, never slips through) and touches no 2D solid in
        ``barriers`` (sprite, its box in px) on its level; one it already overlaps at ``start`` is not a barrier."""
        x0, y0, z = start
        dx, dy = end[0] - x0, end[1] - y0
        n = max(1, math.ceil(math.hypot(dx, dy) / 0.25))
        lo_x, hi_x, lo_y, hi_y = min(x0, end[0]), max(x0, end[0]), min(y0, end[1]), max(y0, end[1])
        if self.stand(x0 + dx / n, y0 + dy / n, z, hw, hh,  # (the first step alone refuses most ways: asked first)
                      walls=self._walls_in(x0 + dx / n - hw, y0 + dy / n - hh, x0 + dx / n + hw, y0 + dy / n + hh)) is None:
            return False
        walls = [w for w in self._walls_in(lo_x - hw, lo_y - hh, hi_x + hw, hi_y + hh)
                 if w.lo[0] <= hi_x + hw and w.hi[0] >= lo_x - hw
                 and w.lo[1] <= hi_y + hh and w.hi[1] >= lo_y - hh]
        boxes = []
        for sprite, b in barriers:  # (m: the solid's box grown by the feet box's half sides)
            lo = ((b.x - b.w / 2) / PIXELS_PER_METRE - hw + TOUCH, (b.y - b.h / 2) / PIXELS_PER_METRE - hh + TOUCH)
            hi = ((b.x + b.w / 2) / PIXELS_PER_METRE + hw - TOUCH, (b.y + b.h / 2) / PIXELS_PER_METRE + hh - TOUCH)
            if not (lo[0] < x0 < hi[0] and lo[1] < y0 < hi[1]):
                boxes.append((sprite, lo, hi))
        from engine.combat_phases import segment_hits_box  # noqa: PLC0415  (pure)

        for k in range(1, n + 1):
            ax, ay, bx, by = x0 + dx * (k - 1) / n, y0 + dy * (k - 1) / n, x0 + dx * k / n, y0 + dy * k / n
            where = self.stand(bx, by, z, hw, hh, walls=walls)
            if where is None:
                return False
            z0, z = z, where[0]
            if any(w.lo[2] < min(z0, z) + self.body and w.hi[2] > max(z0, z) + self.over
                   and _swept_hits(w, ax, ay, bx, by, hw, hh) for w in walls):
                return False
            if any(_on_level(s, z, self.body, self.step) and segment_hits_box((ax, ay), (bx, by), lo, hi)
                   for s, lo, hi in boxes):
                return False
        return True

    def _reach(self, x: float, y: float, h: float, hw: float, hh: float, cells: int) -> set[tuple[int, int]]:
        """The cells (NAV_CELL m apart, eight ways, each standable within a step of the last) a character standing at
        (x, y) on a floor at ``h`` can walk to, itself (0, 0); no more are looked for once there are ``cells``."""
        seen = {(0, 0)}
        frontier = collections.deque([(0, 0, h)])
        while frontier and len(seen) < cells:
            i, j, z = frontier.popleft()
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                if (i + di, j + dj) in seen:
                    continue
                cx, cy = x + (i + di) * NAV_CELL, y + (j + dj) * NAV_CELL
                where = self.stand(cx, cy, z, hw, hh, walls=self._walls_in(cx - hw, cy - hh, cx + hw, cy + hh))
                if where is not None:
                    seen.add((i + di, j + dj))
                    frontier.append((i + di, j + dj, where[0]))
        return seen

    def walls_near(self, x0: float, y0: float, x1: float, y1: float) -> list[Wall]:
        """The walls whose box may touch the box (m) given: what ``stand(..., walls=)`` is asked with over many spots."""
        return self._walls_in(x0, y0, x1, y1)

    def _walls_in(self, x0: float, y0: float, x1: float, y1: float) -> list[Wall]:
        """The walls whose box may touch this one (m), from an index made when first asked (for the searches, which ask
        about many spots)."""
        if not self.walls:
            return []
        found = self._walls_index
        if found is None or found[0] is not self.walls or found[1] != len(self.walls):
            index: dict[tuple[int, int], list[Wall]] = {}
            for w in self.walls:
                for a in range(math.floor(w.lo[0] / 4.0), math.floor(w.hi[0] / 4.0) + 1):
                    for b in range(math.floor(w.lo[1] / 4.0), math.floor(w.hi[1] / 4.0) + 1):
                        index.setdefault((a, b), []).append(w)
            found = self._walls_index = (self.walls, len(self.walls), index)
        return list({id(w): w for a in range(math.floor(x0 / 4.0), math.floor(x1 / 4.0) + 1)
                     for b in range(math.floor(y0 / 4.0), math.floor(y1 / 4.0) + 1) for w in found[2].get((a, b), ())}.values())

    def update_terrain(self, terrain: Terrain, chunks: Iterable[tuple[int, int]] = ()) -> None:
        """The ground was sculpted: its heights are read as they are now (``chunks``: what changed; nothing is
        stored per chunk, so nothing to rebuild but the navigation grid, made again when next needed)."""
        if self.terrain is None:  # the room loaded flat: its plain ground gives way to the sculpted one
            self.surfaces = [s for s in self.surfaces if s.floor != "ground"]
            self._index = {k: [s for s in v if s.floor != "ground"] for k, v in self._index.items()}
        self.terrain = terrain
        self.set_scatter(self._scatter)  # (blocking scatter stands on the ground as it is now)
        self._measure()

    def set_scatter(self, scatter: dict[str, Any]) -> None:
        """The room's scattered decoration (engine.hd2d.scatter): what of it blocks (the boulder) gets its model's
        walls, standing on the ground under it; the rest is walked through. Mesh Studio calls this after a stroke."""
        from engine.hd2d.scatter import ASSETS  # noqa: PLC0415  # (2D rooms never load it: they have no scatter)

        self._scatter = scatter
        self.walls = [w for w in self.walls if not w.name.startswith("scatter:")]
        for name, rows in (scatter or {}).items():
            asset = ASSETS.get(name)
            model = self._models.get(asset.model) if asset is not None and asset.blocks and asset.model else None
            if model is None:
                continue
            for x, y, turn, size in rows:
                h = self.terrain.height(x, y) if self.terrain is not None else None
                at = (x / PIXELS_PER_METRE, y / PIXELS_PER_METRE, h / PIXELS_PER_METRE if h is not None else self._flat_z)
                for col in model.colliders:
                    if col.kind != "wall":
                        continue
                    corners = [_place((cx, cy, cz), at, turn, size / 100) for cx in (col.lo[0], col.hi[0])
                               for cy in (col.lo[1], col.hi[1]) for cz in (col.lo[2], col.hi[2])]
                    xs, ys, zs = [c[0] for c in corners], [c[1] for c in corners], [c[2] for c in corners]
                    self.walls.append(Wall(f"scatter:{name}", (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))))
        self._nav, self._nav_none, self._nav_all = None, set(), False

    def heights_at(self, x: float, y: float) -> list[tuple[float, Surface]]:
        out = []
        for surface in self._index.get((math.floor(x / _BUCKET), math.floor(y / _BUCKET)), ()):
            h = surface.height(x, y)
            if h is not None:
                out.append((h, surface))
        if self.terrain is not None:
            here = self.terrain.surface_at(x * PIXELS_PER_METRE, y * PIXELS_PER_METRE)
            if here is not None and here[1] >= _MAX_SLOPE:
                out.append((here[0] / PIXELS_PER_METRE, _GROUND))
        return out

    def stand(self, x: float, y: float, z: float, half_w: float, half_h: float,
              allow: float = DEEP_SLACK, block: float | None = None,
              walls: Iterable[Wall] | None = None) -> tuple[float, str] | None:
        """Where a character whose feet box is centred at (x, y) and who stands at ``z`` stands: (elevation,
        floor), or None if it can't be there. ``allow``: how far over its limit the water under its feet may be
        (``excess``; ``_step``: more for a character already in deeper water, so it can walk out of it). ``block``
        (``_step``, for one in or at the edge of blocking water): the blocking water is held to this instead, and
        ``allow`` is for the water it may wade only."""
        best: tuple[float, Surface] | None = None
        here = self.heights_at(x, y)
        for h, surface in here:
            if abs(h - z) <= self.step and (best is None or h > best[0]):
                best = (h, surface)
        if best is None:
            return None  # nothing to stand on within a step: a ledge, or the edge of the world
        h = best[0]
        tops = [here]  # (what is under each of its five points: the water asks again below)
        for i, (px, py) in enumerate(((x, y), (x - half_w, y - half_h), (x + half_w, y - half_h), (x - half_w, y + half_h),
                                      (x + half_w, y + half_h))):
            if i:
                tops.append(self.heights_at(px, py))
            for top, surface in tops[i]:
                if top > h + self.step and (surface.solid or top < h + self.body):
                    return None  # inside a solid, or a floor too low to fit under
        for wall in self.walls if walls is None else walls:  # (``walls``: the ones near, for a search over many spots)
            if wall.lo[2] < h + self.body and wall.hi[2] > h + self.over and wall.overlaps(x, y, half_w, half_h):
                return None
        asks_water = self._wet and (allow < 1e9 or (block is not None and block < 1e9))  # (``line_clear``: 1e9, no water is that deep)
        if asks_water and (self.excess(x, y, h, half_w, half_h, "all", tops) > allow if block is None else
                           self.excess(x, y, h, half_w, half_h, "wading", tops) > allow
                           or self.excess(x, y, h, half_w, half_h, "blocking", tops) > block):
            return None  # water too deep for it (or blocking) somewhere under its feet: it can't stand there
        return h, best[1].floor

    def line_clear(self, start: tuple[float, float, float], end: tuple[float, float, float], spacing: float = 0.25) -> bool:
        """Whether a character could reach from ``start`` to ``end`` (m: x, y and the floor it stands on) along the
        straight line between them: every point on it, ``spacing`` m apart, can be stood on (``stand``, with a tiny
        footprint and water ignored) within a step of the last, so no wall, solid, ledge or floor change lies between.
        What a melee attack asks before it lands (engine.behaviours.auto_attack): no hitting through walls, and none
        across a terrace's edge. ``end`` itself counts when it stands within a step of the line's last floor."""
        x0, y0, z = start
        dx, dy = end[0] - x0, end[1] - y0
        length = math.hypot(dx, dy)
        lo_x, hi_x, lo_y, hi_y = min(x0, end[0]), max(x0, end[0]), min(y0, end[1]), max(y0, end[1])
        walls = [w for w in self.walls if w.lo[0] <= hi_x and w.hi[0] >= lo_x and w.lo[1] <= hi_y and w.hi[1] >= lo_y]
        n = max(1, math.ceil(length / max(0.05, spacing)))
        for i in range(1, n + 1):
            z0 = z
            ax, ay, bx, by = x0 + dx * (i - 1) / n, y0 + dy * (i - 1) / n, x0 + dx * i / n, y0 + dy * i / n
            where = self.stand(bx, by, z, 0.02, 0.02, allow=1e9, block=1e9)
            if where is None:
                return False
            z = where[0]
            # walls: the stretch itself against each footprint, exactly (a railing thinner than the floor samples)
            if any(w.lo[2] < min(z0, z) + self.body and w.hi[2] > max(z0, z) + self.step
                   and _segment_crosses(w, ax, ay, bx, by) for w in walls):
                return False
        return abs(z - end[2]) <= self.step

    def ahead(self, x: float, y: float, z: float, dx: float, dy: float, reach: float) -> tuple[float, float]:
        """What a picture's part below the feet meets, laid from (x, y) at ``z`` m along (dx, dy) (unit) as far as ``reach``
        (engine.hd2d.below_feet): how steeply it must rise to clear the floors there (0: level), and how far the first wall or
        solid is (``reach``: none), both found as ``line_clear`` finds them: step by step, a stair at a time. Unlike a blow it
        goes out over a drop, level."""
        ex, ey = x + dx * reach, y + dy * reach
        walls = self.walls_near(min(x, ex), min(y, ey), max(x, ex), max(y, ey))

        def stopped(near: float, far: float, floor: float, tops: list[tuple[float, Surface]]) -> bool:
            return any(h > floor + self.step and s.solid for h, s in tops) or any(
                w.lo[2] < floor + self.body and w.hi[2] > floor + self.step
                and _segment_crosses(w, x + dx * near, y + dy * near, x + dx * far, y + dy * far) for w in walls)

        rise, floor, near, n = 0.0, z, 0.0, max(4, math.ceil(reach / 0.25))
        for i in range(1, n + 1):
            far = reach * i / n
            tops = self.heights_at(x + dx * far, y + dy * far)
            if stopped(near, far, floor, tops):
                clear = near
                for _ in range(8):  # (halved to about a millimetre)
                    middle = (clear + far) / 2
                    if stopped(near, middle, floor, self.heights_at(x + dx * middle, y + dy * middle)):
                        far = middle
                    else:
                        clear = middle
                return rise, far
            floor = max([floor, *(h for h, _s in tops if h <= floor + self.step)])
            rise, near = max(rise, (floor - z) / far), far
        return rise, reach

    def excess(self, x: float, y: float, h: float, half_w: float, half_h: float, part: str = "all",
               tops: list[list[tuple[float, Surface]]] | None = None) -> float:
        """How far the water under a feet box centred at (x, y) on a floor at ``h`` m is over the depth it may be
        waded to (m; at its middle and corners, the most; negative within it, -1e9 where no water with a limit is).
        A river's by its ``passable``: "auto" DEEP (as R3), "wade" its ``wade_depth``, "block" any (its depth,
        BLOCK_EXCESS, and how far in from its bank it is: so one put in it can only walk out, never across). A pond
        that blocks or is waded to a depth (``self.ponds``): within its outline, where its water stands over the floor
        (its shore the sculpted ground: water over it; else a floor from POND_DRY over its level, so a deck above it
        is dry, to a character's height under it, so a floor under a raised pond isn't its bed), the same way (a
        blocking pond's by how far in from its edge too). Depth is measured to the floor under each point. ``part``:
        "all", "blocking" (the blocking water's alone) or "wading" (the rest's). ``tops``: ``heights_at`` of those five points
        in that order, when the caller has them."""
        most = -1e9
        for i, (px, py) in enumerate(((x, y), (x - half_w, y - half_h), (x + half_w, y - half_h), (x - half_w, y + half_h),
                                      (x + half_w, y + half_h))):
            most = max(most, self._point_excess(px, py, h, part, None if tops is None else tops[i]))
        return most

    def blocked(self, x: float, y: float, h: float) -> float:
        """How far over its limit the blocking water (passable "block", or a pond that blocks) at (x, y) on a floor
        at ``h`` m is (``excess``, at that point only; -1e9 where none is): it falls towards its edge, and only steps
        that make it fall take a character in it out (``_step``)."""
        return self._point_excess(x, y, h, "blocking")

    def _point_excess(self, px: float, py: float, h: float, part: str, tops: list[tuple[float, Surface]] | None = None) -> float:
        most = -1e9
        floor: float | None = None
        rivers = self.rivers or None
        water = rivers.level_at(px, py) if rivers else None
        falling = rivers.falling_at(px, py) if rivers else None
        if falling is not None and (water is None or falling[0] >= water[0]):
            water = falling  # (M17-W1: under a curtain, in the pond it falls into too: its falling water governs)
        if water is not None:
            floors = [top for top, _s in (self.heights_at(px, py) if tops is None else tops) if abs(top - h) <= self.step]
            floor = max(floors) if floors else h
            depth = water[0] - floor
            if depth > 0.0:
                kind, wade = self._river_rules.get(water[1], ("auto", self.deep))
                if falling is not None:
                    kind = "block"  # (M17-W1: a waterfall: nobody wades into it, whatever its river's passable says)
                if kind == "block":
                    if part != "wading":
                        most = max(most, depth + BLOCK_EXCESS + self.rivers.inset_at(px, py))
                elif part != "blocking":
                    most = max(most, depth - (self.deep if kind == "auto" else wade))
        for pond, box in self.ponds:
            if not (box[0] <= px <= box[2] and box[1] <= py <= box[3]):
                continue
            from engine.water import inset, inside  # noqa: PLC0415

            if not inside(pond.water, pond.centre, (px * PIXELS_PER_METRE, py * PIXELS_PER_METRE)):
                continue
            if floor is None:
                floors = [top for top, _s in (self.heights_at(px, py) if tops is None else tops) if abs(top - h) <= self.step]
                floor = max(floors) if floors else h
            depth = pond.level / PIXELS_PER_METRE - floor
            # (the sculpted ground its shore: water wherever its level is over that ground, as drawn, however deep;
            # without sculpted ground it is drawn as a sheet at its level, as any pond is: water.py, shore 4)
            if depth > 0.0 if pond.water.shore == "terrain" and self.terrain is not None else -POND_DRY < depth < self.body:
                if pond.water.passable == "wade":
                    if part != "blocking":
                        most = max(most, max(depth, 0.0) - pond.water.wade_depth)
                elif part != "wading":
                    within = inset(pond.water, pond.centre, (px * PIXELS_PER_METRE, py * PIXELS_PER_METRE))
                    most = max(most, max(depth, 0.0) + BLOCK_EXCESS + within / PIXELS_PER_METRE)
        return most

    def deepest(self, x: float, y: float, h: float, half_w: float, half_h: float) -> float:
        """The deepest a river's water stands over the floor under a feet box centred at (x, y) on a floor at
        ``h`` m (at its middle and corners; 0 where no water is)."""
        most = 0.0
        for px, py in ((x, y), (x - half_w, y - half_h), (x + half_w, y - half_h), (x - half_w, y + half_h),
                       (x + half_w, y + half_h)):
            water = self.rivers.level_at(px, py)
            if water is not None:
                floors = [top for top, _s in self.heights_at(px, py) if abs(top - h) <= self.step]
                most = max(most, water[0] - (max(floors) if floors else h))
        return most

    def water_at(self, x: float, y: float, z: float) -> tuple[float, str] | None:
        """How deep a river's water stands over feet at (x, y, z) m, and which river: (depth m, id), or None on
        dry ground (no river there, or feet at or above its surface: a bridge's deck)."""
        water = self.rivers.level_at(x, y) if self.rivers else None
        if water is None or water[0] <= z:
            return None
        return water[0] - z, water[1]

    def collision_digest(self) -> str:
        """A fingerprint (sha256 hex) of everything this world collides with: its surfaces (floor, solid or not,
        corners), walls (scatter's included), the sculpted ground's heights, the rivers' and ponds' rules and the
        solver's constants. Every number is quantised to 1e-4 (m, or px for the rivers', ponds' and ground's own
        values) and dumped as integers, so it is the same in every process and on every platform (no float repr);
        a collider moved 1 cm changes it, a texture never does (nothing drawn is in it). M1-A-2/3 compare it.

        ``"v"`` (DIGEST_VERSION) is the solver's version: bump it on any change to how this module decides support,
        collision or water (a rule, a tolerance written in the code), so builds that would move characters differently
        never match. Rivers and ponds are in the room's own order (the order can matter to the rivers' mouths): the
        same ponds listed in another order give another digest (a refusal, never a false match)."""

        def q(v: float) -> int:
            return round(v * 10000)

        t = self.terrain
        dump = {
            "v": DIGEST_VERSION,
            "constants": [q(v) for v in (self.step, self.body, self.deep, DEEP_SLACK, BLOCK_EXCESS, POND_DRY, BLOCK_OUT, ESCAPE_SLACK,
                                         WADE_STEP, NAV_CELL, *NAV_HALF, _MAX_SLOPE)],
            "surfaces": sorted([s.floor, s.solid, [q(c) for p in s.corners for c in p]] for s in self.surfaces),
            "walls": sorted([w.name, [q(v) for v in (*w.lo, *w.hi)], [q(v) for v in w.turned or ()]]
                            for w in self.walls),
            "terrain": None if t is None else [[q(v) for v in (*t.origin, *t.size, t.base)], t.cell, t.edges,
                                               [q(h) for h in t.heights]],
            "rivers": [[r.id, [q(v) for p in r.points for v in p], r.mouth, r.ends, r.passable, q(r.wade_depth),
                        [f.start for f in r.falls]] for r in self._river_specs],
            "ponds": [[p.id, q(p.centre[0]), q(p.centre[1]), q(p.level), p.gated, q(p.water.width),
                       q(p.water.height), p.water.shape, q(p.water.rotation), p.water.seed, p.water.walkable,
                       p.water.passable, q(p.water.wade_depth), p.water.shore] for p in self._pond_specs],
        }
        return hashlib.sha256(json.dumps(dump, separators=(",", ":")).encode()).hexdigest()

    # ------------------------------------------------------------------ moving a sprite
    def move(self, sprite: Any, delta: tuple[float, float], solids: Iterable[Any] | None,
             sweep: Sweep | None = None) -> None:
        """Move ``sprite`` by ``delta`` (px) as far as the floors, walls and its level's 2D solids allow, and set its
        elevation to the floor it ends on (``mesh_entity_data["elevation"]``, px; saved with the game).

        Long moves (a slow frame) go in steps no longer than half the footprint's smaller side, so every wall,
        railing and gap on the way is met by some step: nothing is tunnelled through. A normal frame is one step.

        ``sweep(sprite, delta, solids)``: the 2D move through its level's solids; by default the game's
        (engine.physics_runtime.move_entity_with_physics, Arcade), the net authority passing its Arcade-free twin
        (mesh_net.scene_room.move)."""
        box = entity_aabb(sprite)
        longest = max(abs(delta[0]), abs(delta[1]))
        steps = max(1, math.ceil(longest / max(1.0, min(box.w, box.h) / 2)))
        solids = list(solids or ())
        if sweep is None:
            from engine.physics_runtime import move_entity_with_physics  # noqa: PLC0415

            sweep = move_entity_with_physics
        for _ in range(steps):
            self._step(sprite, (delta[0] / steps, delta[1] / steps), solids, sweep)
        if self.rivers:
            self._wade(sprite)

    def _wade(self, sprite: Any) -> None:
        """A character in a river's shallow water: a step every WADE_STEP m it moves through it (``on_wade``)."""
        x, y = sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE
        water = self.water_at(x, y, elevation_of(sprite))
        sprite.mesh_hd2d_wading = water  # (depth m, river id), or None on dry ground
        if water is None:
            sprite.mesh_hd2d_waded = None
            return
        last = getattr(sprite, "mesh_hd2d_waded", None)  # where its last wading step was (m)
        if last is not None and (x - last[0]) ** 2 + (y - last[1]) ** 2 < WADE_STEP ** 2:
            return
        sprite.mesh_hd2d_waded = (x, y)
        if self.on_wade is not None:
            self.on_wade(sprite, (sprite.center_x, feet_y(sprite)), water[1])

    def _step(self, sprite: Any, delta: tuple[float, float], solids: list[Any],
              sweep: Sweep) -> None:
        box = entity_aabb(sprite)
        hw, hh = box.w / 2 / PIXELS_PER_METRE, box.h / 2 / PIXELS_PER_METRE
        x, y, z = box.x / PIXELS_PER_METRE, box.y / PIXELS_PER_METRE, elevation_of(sprite)
        dx, dy = delta
        deep, block, held = DEEP_SLACK, DEEP_SLACK, -1e9
        if self._wet:  # already in deeper water (put there, a river carved under it, a teleport): it wades out
            held = self.blocked(x, y, z)
            inb = self.excess(x, y, z, hw, hh, "blocking")
            if held > 0.0:  # in blocking water the rule below governs it alone (its footprint's corners over the
                block = 1e9  # water's ridge don't hold it)
            elif inb > DEEP_SLACK:  # out of it but for its feet's edge: each step takes that further out (never
                block = inb - 1e-6  # along a shore, nor through a gap narrower than its feet)
            here = self.excess(x, y, z, hw, hh, "wading")  # (the water it may wade: blocking water never lends
            # one leaving it a deeper allowance through the water beyond it)
            cap = getattr(sprite, "mesh_hd2d_deep_cap", None)
            if here <= deep:
                sprite.mesh_hd2d_deep_cap = None
            else:
                if cap is None or here > cap:  # (found there: no further over its limit than the water within a
                    # footprint all round, which its corners cross on the way out; set once, held until it is within
                    # its limit again, so however small its steps it never edges deeper)
                    cap = max(self.excess(x + i * hw, y + j * hh, z, hw, hh, "wading") for i in (-1, 0, 1)
                              for j in (-1, 0, 1)) + ESCAPE_SLACK
                    sprite.mesh_hd2d_deep_cap = cap
                deep = cap
        wanted = (dx, dy)
        if dx and self.stand(x + dx / PIXELS_PER_METRE, y, z, hw, hh, deep, block) is None:
            dx = 0.0
        if dy and self.stand(x + dx / PIXELS_PER_METRE, y + dy / PIXELS_PER_METRE, z, hw, hh, deep, block) is None:
            dy = 0.0
        if held > 0.0 and any(wanted):  # in blocking water: only steps that take it out (not along it, nor round it)
            # (a step must take it out by BLOCK_OUT of its length, or half the steepest fall there is here where
            # that is gentler, or at all where that is gentler than BLOCK_OUT: where two blocking waters meet, the
            # way out of both may fall slowly, and small steps more slowly still, so it is never held there)
            probe = max(0.1, math.hypot(dx, dy) / PIXELS_PER_METRE)
            fall, best = max(((held - self.blocked(x + math.cos(a) * probe, y + math.sin(a) * probe, z)) / probe, a)
                             for a in (i * math.tau / 16 for i in range(16)))
            need = min(BLOCK_OUT, 0.5 * fall) if fall >= BLOCK_OUT else 0.0

            def outwards(nx: float, ny: float, moved: float) -> bool:
                there = self.blocked(nx, ny, z)
                return there <= 0.0 or there < held - max(need * moved, 1e-6)

            # (the whole step first: a diagonal way out, along a crease, may take it out where neither axis alone
            # does; else as much of it, one axis, as does)
            if not outwards(x + dx / PIXELS_PER_METRE, y + dy / PIXELS_PER_METRE,
                            math.hypot(dx, dy) / PIXELS_PER_METRE):
                if dx and outwards(x + dx / PIXELS_PER_METRE, y, abs(dx) / PIXELS_PER_METRE):
                    dy = 0.0
                elif dy and outwards(x, y + dy / PIXELS_PER_METRE, abs(dy) / PIXELS_PER_METRE):
                    dx = 0.0
                else:  # (pushed within 60 degrees of its steepest way out, along a crease: slid down that)
                    along = wanted[0] * math.cos(best) + wanted[1] * math.sin(best)
                    sx, sy = math.cos(best) * along, math.sin(best) * along
                    dx = dy = 0.0
                    if (fall > 0.0 and along > 0.5 * math.hypot(*wanted)
                            and outwards(x + sx / PIXELS_PER_METRE, y + sy / PIXELS_PER_METRE, along / PIXELS_PER_METRE)
                            and self.stand(x + sx / PIXELS_PER_METRE, y + sy / PIXELS_PER_METRE, z, hw, hh, deep,
                                           block) is not None):
                        dx, dy = sx, sy
        if not dx and not dy:
            self._settle(sprite, x, y, z, hw, hh, deep, block)
            return
        start = (sprite.center_x, sprite.center_y)
        level = [s for s in solids if s is not sprite and _on_level(s, z, self.body, self.step)
                 and (getattr(s, "mesh_entity_data", None) or {}).get("id") not in self._pond_ids]  # (R4B: by outline)
        sweep(sprite, (dx, dy), level)  # the scene's 2D solids on this level
        if self._settle_moved(sprite, start, x, y, z, hw, hh, deep, block):
            return
        # The 2D sweep's push out of a wall tile (#764) knows no floors: where it ends in a World wall or off a floor,
        # the step goes again without it (as before #764), rather than being refused every frame.
        sprite.center_x, sprite.center_y = start
        sweep(sprite, (dx, dy), level, push_out=False)
        if not self._settle_moved(sprite, start, x, y, z, hw, hh, deep, block):
            sprite.center_x, sprite.center_y = start  # (never expected: each axis was checked)

    def _settle_moved(self, sprite: Any, start: tuple[float, float], x: float, y: float, z: float, hw: float,
                      hh: float, deep: float, block: float | None) -> bool:
        """_settle where the 2D sweep took ``sprite`` from ``start`` (px), its feet then at (x, y) m."""
        return self._settle(sprite, x + (sprite.center_x - start[0]) / PIXELS_PER_METRE,
                            y + (sprite.center_y - start[1]) / PIXELS_PER_METRE, z, hw, hh, deep, block)

    def _settle(self, sprite: Any, x: float, y: float, z: float, hw: float, hh: float,
                deep: float = DEEP_SLACK, block: float | None = None) -> bool:
        where = self.stand(x, y, z, hw, hh, deep, block)
        if where is None:
            return False
        data = getattr(sprite, "mesh_entity_data", None)
        if isinstance(data, dict):
            data["elevation"] = round(where[0] * PIXELS_PER_METRE, 3)
        sprite.mesh_hd2d_floor = where[1]
        sprite.mesh_hd2d_stood = (place_of(sprite), self.hidden)  # (where its own way left it: put_down_the_moved)
        return True

    # ------------------------------------------------------------------ navigation (NPCs)
    def _nav_grid(self) -> dict[tuple[int, int], list[float]]:
        """Every cell centre's standing heights (several where floors overlap: under and on a bridge), worked out for the whole
        room now: what ``ways_out`` and ``walkable`` read. A search works out the cells it meets (``_nav_cell``)."""
        if not self._nav_all or self._nav is None:  # (a grid dropped from outside, ``_nav = None``, is made again)
            x0, y0, x1, y1 = self.bounds
            for i in range(int((x1 - x0) / NAV_CELL)):
                for j in range(int((y1 - y0) / NAV_CELL)):
                    self._nav_cell(i, j)
            self._nav_all = True
        assert self._nav is not None
        return self._nav

    def _nav_cell(self, i: int, j: int) -> tuple[list[float], int]:
        """A cell's standing heights, and how many ``stand`` checks working them out took (none when it is remembered)."""
        if self._nav is None:
            self._nav, self._nav_none = {}, set()
        if (i, j) in self._nav:
            return self._nav[(i, j)], 0
        if (i, j) in self._nav_none:
            return [], 0
        x0, y0, x1, y1 = self.bounds
        if not (0 <= i < int((x1 - x0) / NAV_CELL) and 0 <= j < int((y1 - y0) / NAV_CELL)):
            return [], 0
        x, y = self._centre(i, j)
        here = self.heights_at(x, y)
        heights = sorted({round(stood[0], 3) for h, _ in here if (stood := self.stand(x, y, h, *NAV_HALF)) is not None})
        if heights:
            self._nav[(i, j)] = heights
        else:
            self._nav_none.add((i, j))
        return heights, len(here)

    def walkable_hit(self, origin: tuple[float, float, float],
                     direction: tuple[float, float, float]) -> tuple[tuple[float, float, float], str] | None:
        """Where a ray (metres) first meets something walkable, and that floor's name: what a click in Mesh
        Studio's 3D view points at when placing a character. None if it meets no floor."""
        ox, oy, oz = origin
        dx, dy, dz = direction
        best: tuple[float, tuple[float, float, float], str] | None = None
        for surface in self.surfaces:
            a, b, c = surface.plane
            denom = dz - a * dx - b * dy
            if abs(denom) < 1e-9:
                continue
            t = (a * ox + b * oy + c - oz) / denom
            if t <= 0 or (best is not None and t >= best[0]):
                continue
            px, py = ox + t * dx, oy + t * dy
            if surface.height(px, py) is None:
                continue
            best = (t, (px, py, oz + t * dz), surface.floor)
        if self.terrain is not None:  # the sculpted ground: met where the ray meets its heights
            hit = self.terrain.ray(origin, direction)
            if hit is not None:
                t = math.dist(origin, hit) / max(1e-12, math.sqrt(dx * dx + dy * dy + dz * dz))
                if best is None or t < best[0]:
                    best = (t, hit, "ground")
        return None if best is None else (best[1], best[2])

    def ways_out(self, x: float, y: float, z: float, radius: float = 6.0,
                 limit: int = 4) -> list[tuple[float, float, float]]:
        """Where a character that can't stand where it is (put in deep or blocking water) might walk out to: the
        nearest navigation cell (m) within ``radius`` it could stand on in each of eight directions, each at the height
        nearest its own (a bank rising from the water), the closest first and the same every time (ties by cell); at
        most ``limit``."""
        i0, j0 = self._cell(x, y)
        reach = math.ceil(radius / NAV_CELL)
        found = []
        for i in range(i0 - reach, i0 + reach + 1):
            for j in range(j0 - reach, j0 + reach + 1):
                heights = self._nav_cell(i, j)[0]  # (only the cells within reach are worked out)
                if not heights:
                    continue
                cx, cy = self._centre(i, j)
                d = math.hypot(cx - x, cy - y)
                if d <= radius:
                    found.append((d, i, j, (cx, cy, min(heights, key=lambda v: abs(v - z)))))
        found.sort(key=lambda f: f[:3])
        ways: list[tuple[float, float, float]] = []
        sectors: set[int] = set()  # (the nearest each way round: not four cells side by side, behind one obstacle)
        for d, _i, _j, at in found:
            sector = int((math.atan2(at[1] - y, at[0] - x) + math.pi) / (math.tau / 8)) % 8
            if sector not in sectors:
                sectors.add(sector)
                ways.append(at)
        return ways[:limit]

    def walkable(self) -> int:
        """How many places (navigation cells, counting each floor of a stack) a character can stand."""
        return sum(len(heights) for heights in self._nav_grid().values())

    def _cell(self, x: float, y: float) -> tuple[int, int]:
        return int((x - self.bounds[0]) // NAV_CELL), int((y - self.bounds[1]) // NAV_CELL)

    def _centre(self, i: int, j: int) -> tuple[float, float]:
        return self.bounds[0] + (i + 0.5) * NAV_CELL, self.bounds[1] + (j + 0.5) * NAV_CELL

    def solid_blocker(self, solids: Iterable[Any] | None, skip: Iterable[Any] = (),
                      half: tuple[float, float] = NAV_HALF) -> Callable[..., bool]:
        """What ``_step`` adds to ``stand`` (the scene's 2D solids), as a test: whether a character whose feet box (half
        size ``half`` m) is centred anywhere on the segment (ax, ay) to (bx, by) m, on a floor at z, would overlap one, as
        the solids stand now (a point is a segment of no length). Every solid on
        the level counts (``_on_level``, ponds left out as in ``_step``) but the ones in ``skip`` (the walker, its target) and
        characters (``_character``: who moves anyway, so a route round them is a guess). The segment against each box
        grown by ``half``, found in one metre buckets: the cost of a room's solids is one pass when asked, none per cell."""
        buckets: dict[tuple[int, int], list[tuple[float, float, float, float, Any]]] = {}
        skipped = list(skip)
        for s in solids or ():
            if any(s is k for k in skipped) or _character(s) or (
                    (getattr(s, "mesh_entity_data", None) or {}).get("id") in self._pond_ids):
                continue
            box = entity_aabb(s)
            x0, x1 = (box.x - box.w / 2) / PIXELS_PER_METRE - half[0], (box.x + box.w / 2) / PIXELS_PER_METRE + half[0]
            y0, y1 = (box.y - box.h / 2) / PIXELS_PER_METRE - half[1], (box.y + box.h / 2) / PIXELS_PER_METRE + half[1]
            for i in range(math.floor(x0), math.floor(x1) + 1):
                for j in range(math.floor(y0), math.floor(y1) + 1):
                    buckets.setdefault((i, j), []).append((x0, y0, x1, y1, s))

        def blocked(ax: float, ay: float, bx: float, by: float, z: float, hold: tuple[float, float] | None = None) -> bool:
            """``hold``: where a walker already is: the solids it is pressed into (its feet over them) are not counted, the walk
            pushes it out."""
            cells = {(i, j) for i in range(math.floor(min(ax, bx)), math.floor(max(ax, bx)) + 1)
                     for j in range(math.floor(min(ay, by)), math.floor(max(ay, by)) + 1)}
            for cell in cells:
                for x0, y0, x1, y1, s in buckets.get(cell, ()):
                    if hold is not None and x0 < hold[0] < x1 and y0 < hold[1] < y1:
                        continue
                    lo, hi = 0.0, 1.0  # (the part of the segment inside the box, shrunk 1 um: a touch is no overlap)
                    for a, d, low, high in ((ax, bx - ax, x0 + 1e-6, x1 - 1e-6), (ay, by - ay, y0 + 1e-6, y1 - 1e-6)):
                        if abs(d) < 1e-12:
                            if not low < a < high:
                                break
                        else:
                            t0, t1 = sorted(((low - a) / d, (high - a) / d))
                            lo, hi = max(lo, t0), min(hi, t1)
                    else:
                        if lo <= hi and _on_level(s, z, self.body, self.step):
                            return True
            return False

        return blocked

    def planner(self) -> Planner:
        """The room's planner: the one queue and store all its searches share (engine.hd2d.search)."""
        return planner_of(self)

    def plan_sig(self) -> tuple[Any, ...]:
        """What a search of this room is made for: another (walls, floors, grid or layout changed) and it is thrown away."""
        return (id(self), len(self.walls), id(self.terrain), len(self.surfaces), self.layout)

    def path(self, start: tuple[float, float, float], goal: tuple[float, float, float],
             solids: Iterable[Any] | None = None, skip: Iterable[Any] = (),
             half: tuple[float, float] = NAV_HALF) -> list[tuple[float, float, float]]:
        """A walkable route (metres) from start to goal across floors (A* over the navigation grid: neighbouring
        cells connect where a character can step between them), or [] if there is none: ``path_search`` done at once."""
        search = self.path_search(start, goal, solids, skip, half)
        search.step(math.inf)
        return search.route if search.state == "found" else []

    def path_search(self, start: tuple[float, float, float], goal: tuple[float, float, float],
                    solids: Iterable[Any] | None = None, skip: Iterable[Any] = (), half: tuple[float, float] = NAV_HALF,
                    owner: Any = None, live: Callable[[], bool] | None = None) -> Search:
        """The search for ``path``'s route, not yet advanced (``Search.step``; the room's planner spreads it: ``planner_of``
        the World). ``solids``: the scene's 2D solids (``solid_blocker``: as they stand now, except ``skip`` and characters),
        which a route never goes through, for a walker with feet ``half``; none given, the room's floors and walls alone."""
        counted = [0]

        def cell(i: int, j: int) -> list[float]:
            """A cell's heights, worked out when first asked (its checks are the search's, like any)."""
            heights, work = self._nav_cell(i, j)
            counted[0] += work
            return heights

        blocked = self.solid_blocker(solids, skip, half) if solids is not None else None

        def node(p: tuple[float, float, float]) -> tuple[int, int, float] | None:
            heights = cell(*self._cell(p[0], p[1]))
            if not heights:
                return None
            h = min(heights, key=lambda v: abs(v - p[2]))
            return (*self._cell(p[0], p[1]), h) if abs(h - p[2]) <= self.step else None

        def near(p: tuple[float, float, float]) -> tuple[int, int, float] | None:
            """Its own cell not walkable (its feet on a shore whose cell's middle is water): the nearest neighbouring
            one that is (the same every time)."""
            i0, j0 = self._cell(p[0], p[1])
            around = sorted((math.hypot(self._centre(i, j)[0] - p[0], self._centre(i, j)[1] - p[1]), i, j)
                            for i in (i0 - 1, i0, i0 + 1) for j in (j0 - 1, j0, j0 + 1) if (i, j) != (i0, j0))
            for _d, i, j in around:
                heights = [v for v in cell(i, j) if abs(v - p[2]) <= self.step]
                if heights:
                    return i, j, min(heights, key=lambda v: abs(v - p[2]))
            return None

        sig = self.plan_sig()

        def answer(route: list[tuple[float, float, float]]) -> Search:
            """A search that is done (a way with nothing to search, or none)."""
            found = Search(owner, sig, (0,), lambda n: ([], 1), lambda n: 0.0, lambda n: False, lambda p: [], live, math.inf)
            found.route, found.state = route, "found" if route else "none"
            return found

        own = node(start)
        a, b = own or near(start), node(goal)
        if a is None or b is None or (blocked is not None and blocked(*goal[:2], *goal)):
            return answer([])
        # With solids the first step is tried from where the walker is and the last to the goal itself: the middle of the cell
        # it stands in or of the goal's may lie inside a crate it stands beside (and then it is walked to straight).
        here = start[:2] if blocked is not None and own is not None else None
        if blocked is not None and a == b:
            return answer([] if blocked(*start[:2], *goal[:2], start[2], start[:2]) else [goal])
        def stand(x: float, y: float, z: float) -> tuple[float, str] | None:
            counted[0] += 1
            return self.stand(x, y, z, *NAV_HALF)

        def reach(o: tuple[float, float], c: tuple[float, float], hold: tuple[float, float] | None, h: float, h2: float,
                  mid: tuple[float, float], last: bool) -> tuple[tuple[float, float], bool] | None:
            """Where a step from ``c`` (its spot; ``o``: where it is walked from, the walker's own where that is the first
            step) to the cell with middle ``mid`` ends, and whether the goal is then reached past that cell. Its middle; where
            a solid covers that or the way to it touches one, a free place up to 1/8 m beside it (a doorway of 1 m holds the
            middle of no cell at some offsets to the grid); the last cell, none of those, the goal itself, straight."""
            for u, v in ((0.0, 0.0), *spread):
                nx, ny = mid[0] + u, mid[1] + v
                if (u or v) and stand(nx, ny, h2) is None:
                    continue
                if stand((c[0] + nx) / 2, (c[1] + ny) / 2, h) is None:
                    continue
                if blocked is None or not (blocked(*o, nx, ny, h, hold) or blocked(nx, ny, nx, ny, h2)
                                           or (last and blocked(nx, ny, *goal[:2], h2))):
                    return (nx, ny), False
            if blocked is not None and last and not blocked(*o, *goal[:2], h, hold) and stand(
                    (o[0] + goal[0]) / 2, (o[1] + goal[1]) / 2, h) is not None:
                return mid, True  # (the last cell's middle is no place to walk through, the goal is straight from here)
            return None

        e = NAV_CELL / 4
        spread = () if blocked is None else ((e, 0.0), (-e, 0.0), (0.0, e), (0.0, -e), (e, e), (e, -e), (-e, e), (-e, -e))
        bx, by = self._centre(b[0], b[1])

        def neighbours(n: tuple[Any, ...]) -> tuple[list[tuple[tuple[Any, ...], float]], int]:
            """The nodes (cell, height, where it is gone through, and whether the goal is reached past it) a step from ``n``
            reaches, with their cost, and how many checks that took. Nothing is checked a step from the last cell."""
            counted[0] = 0
            i, j, h, cx, cy = n[:5]
            out: list[tuple[tuple[Any, ...], float]] = []
            for di, dj in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                for h2 in cell(i + di, j + dj):
                    if abs(h2 - h) > self.step:
                        continue
                    if di and dj and not all(any(abs(v - h) <= self.step for v in cell(*c)) for c in ((i + di, j), (i, j + dj))):
                        continue  # no cutting corners past a wall or a ledge
                    hold = here if (i, j, h) == a and n[5] is None else None
                    found = reach(hold or (cx, cy), (cx, cy), hold, h, h2, self._centre(i + di, j + dj), (i + di, j + dj, h2) == b)
                    if found is None:
                        continue  # (a crate, a pipe: the floors don't know them, the walk does)
                    (nx, ny), past = found
                    out.append(((i + di, j + dj, h2, nx, ny, past), math.hypot(nx - cx, ny - cy, h2 - h)))
            return out, max(counted[0], 1)

        def waypoints(path: list[tuple[Any, ...]]) -> list[tuple[float, float, float]]:
            route = [(n[3], n[4], n[2]) for n in path]
            return route[1:-1] + [goal] if path[-1][5] else route[1:] + [goal]

        first = (*a, *self._centre(a[0], a[1]), None)
        return Search(owner, sig, first, neighbours, lambda n: math.hypot(bx - n[3], by - n[4], b[2] - n[2]),
                      lambda n: n[:3] == b, waypoints, live, math.inf)


def build_world(settings: Hd2dSettings, entities: Any, resolve: Callable[[str], Any], *,
                models: dict[str, Model] | None = None,
                always: bool = False) -> tuple[World | None, dict[str, Model], dict[str, str]]:
    """A room's collision world, built the one way single-player (engine.hd2d.runtime), Mesh Studio and the net
    authority build it: no window, no GL (the models are read with engine.hd2d.glb, PIL only).

    ``settings``: its parsed ``settings.hd2d``; ``entities``: the scene's (its ponds, engine.hd2d.river.ponds_of);
    ``resolve``: a scene path to its file (runtime._contained). Every model the room uses that ``models`` (read into in
    place, so the renderer can share it) lacks is read: its structures' (one that can't be found or read raises
    Hd2dSettingsError / GlbError: single-player then plays the room 2D) and its scatter's (one that can't be read is set
    aside, the room stands and its instances block nothing, as the renderer's scatter layer does; one not found is
    skipped, as there). A room gets a World where it has sculpted ground, rivers, or any model with colliders; or
    ``always`` (Mesh Studio: a room that has just got something to collide with).

    Returns (the World or None, the models, {scatter model: why it was set aside})."""
    from engine.hd2d.glb import GlbError, load_glb  # noqa: PLC0415
    from engine.hd2d.river import ponds_of  # noqa: PLC0415

    models = {} if models is None else models
    for st in settings.structures:
        if st.model not in models:
            models[st.model] = load_glb(resolve(st.model))
    set_aside: dict[str, str] = {}
    if settings.scatter:
        from engine.hd2d.scatter import ASSETS, model_path  # noqa: PLC0415

        for name, rows in settings.scatter.items():  # (every model it draws, as the renderer reads them: the same
            asset = ASSETS.get(name)  # models, so the same rooms get a World)
            rel = asset.model if asset is not None and rows else None
            if rel is None or rel in models or rel in set_aside:
                continue
            path = model_path(resolve, rel)
            if path is None:
                continue
            try:
                models[rel] = load_glb(path)
            except GlbError as exc:
                set_aside[rel] = f"its model {rel} can't be read: {exc}"
    sculpted = settings.ground is not None and settings.ground.terrain is not None  # Milestone 20A
    if not (always or sculpted or settings.rivers or any(model.colliders for model in models.values())):
        return None, models, set_aside
    return World(settings, models, ponds_of(entities)), models, set_aside


def new_world(renderer: Any, entities: Any) -> World:
    """The collision world for a Mesh Studio room that had none, the moment it gets something to collide with (its
    ground sculpted, a blocking scatter): ``build_world`` with ``always``, from the renderer drawing the room (its
    settings, its models, shared, and its file resolver) and the room's ``entities`` (its ponds, as in play)."""
    world = build_world(renderer.settings, entities, renderer._resolve, models=renderer.models, always=True)[0]
    assert world is not None  # (always: a World whatever the room has)
    return world
