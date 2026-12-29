"""Footstep effects (SurfaceFX): dust, footprints and wet prints where characters walk (``SurfaceFX`` behaviour).

Cosmetic only: nothing here changes movement, collision, saves or the network. Design: docs/design/surfacefx.md.

- **Surfaces** come from what the room already knows, never from pixels (``surface_at``): water first (a pond's
  ``engine.water`` outline, a river's ``World.water_at``); then in an HD-2D room the floor the feet stand on
  (``World.stand``): the ground's terrain paint (Earth, Mud: dirt; Sand; Stone) or a placed structure's ``surface``
  (``settings.hd2d.structures[].surface``); in a 2D room the ``surface`` property of the tile under the feet. Anything
  else (unpainted ground among it: its data can't be told from painted Grass) is no surface: no effects.
- **Water is the water's own**: a step in water draws nothing here (its ripples, splash, sound and ``water_step`` event
  stay with ``WaterSurface`` and the rivers' wading), so nothing is ever doubled. It wets the feet: the next few dry
  steps leave fading wet prints.
- **Wet ground** (``ground_wet``): while the room's rain falls (``engine.water.room_rain``: never indoors), or its
  ``settings.wet_ground`` is true (after the rain), every step on ground that takes wet prints leaves one, raising no
  dust; not under an HD-2D structure's floor (a deck or a collider over the head). A roof with no collider is not seen.
- **Marks** (prints and dust puffs) are plain tuples in a room store with hard caps (the oldest gives way), aged by the
  room's clock (``advance``: it stops while the game is paused); nothing is simulated per frame. ``reset`` on every
  room load empties it and frees the drawing layer; ``release`` on window close.
- **Drawing** (``MarkLayer``): one program and one buffer sized for the caps, at most two draws a frame: in an HD-2D
  room prints lie on the floor (each corner on the floor nearest the feet, ``engine.hd2d.world.floor_near``) under the
  characters, depth-tested (a wall in front hides them), and puffs are small billboards; in a 2D room both lie on the
  map under the characters (``draw_2d``).
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Any

from engine.environment import HasEnvironment, environment_of
from engine.environment import advance as advance_clock
from engine.hd2d.settings import STRUCTURE_SURFACES
from engine.particles_core import apply_curve

PX_PER_M = 32.0
# footprints alive in a room at once (the oldest gives way): the player and two others walking at the default speed
# (about 4 steps a second each) with the strong preset's 10 s prints make about 126, so theirs fade before any is taken
MAX_PRINTS = 160
MAX_PUFFS = 128  # dust puffs likewise (a step raises 2-12, each gone in 0.3-0.6 s)
AUTO_STRIDE = 0.75  # stride 0: this share of the character's height (36 px for a 48 px one: 4 steps/s at 150 px/s)
MIN_STRIDE = 8.0  # px: the shortest stride that may be set
SURFACES = (*STRUCTURE_SURFACES, "water")  # dirt, sand, grass, stone, wood, snow, water
TERRAIN = {"earth": "dirt", "mud": "dirt", "sand": "sand", "stone": "stone"}  # terrain paint -> surface (grass: none)
DUST = {"dirt": 1.0, "sand": 0.6}  # how much dust each surface raises (others none)
DRY_PRINTS = ("dirt", "sand", "snow")  # surfaces a dry foot marks
WET_PRINTS = ("dirt", "sand", "snow", "stone", "wood")  # ... and a wet one (grass and unknown ground: never)
DUST_RGB = {"dirt": (0.84, 0.74, 0.58), "sand": (0.96, 0.91, 0.76)}  # (paler than the ground it rises from)
PRINT_RGB = {"dirt": (0.16, 0.10, 0.06), "sand": (0.40, 0.30, 0.17), "snow": (0.45, 0.52, 0.66)}
WET_RGB = (0.04, 0.06, 0.09)
PRINT_SIZE = (0.32, 0.22)  # m, along and across the way it walks (10 x 7 px of the art: readable seen at a slant)
PRINT_SIDE = 4.0 / PX_PER_M  # m: left and right feet this far either side of its path
# m a print lies above its floor: a few depth-buffer steps at the HD-2D camera's distance (about 100 m with its long
# lens), so it never sinks into the floor it lies on (1 cm did: lost on a deck, flickering on the ground)
PRINT_LIFT = 0.05
PUFF_LIFE = 0.45  # s, give or take a third (each puff its own)
PUFF_SIZE = 0.10  # m across at its start (3 px), up to twice that at speed, each different; it grows by half
PUFF_RISE = 0.08  # m it rises over its life: dust stays low (HD-2D; in 2D: up the map)
PUFF_SPREAD = 0.30  # m: how far round the foot a step's puffs start (apart: specks, not one lump)
FADE_START = 0.7  # a print starts fading at this share of its lifetime
WET_STEPS = 6  # wet prints after leaving water (the first as dark as a dry one, the last 0.5 of that) ...
WET_SECONDS = 8.0  # ... while the feet stay wet
TELEPORT_PX = 64.0  # moved further than this in one update: put there (a door, a respawn), not walked
MIN_SPEED = 20.0  # px/s: slower is standing (no steps)
RUN_SPEED = 200.0  # px/s: full dust from here
PRESETS = {
    "standard": {"dust": 1.0, "footprint_lifetime": 6.0, "footprint_opacity": 0.7},
    "subtle": {"dust": 0.5, "footprint_lifetime": 3.5, "footprint_opacity": 0.45},
    "strong": {"dust": 1.6, "footprint_lifetime": 10.0, "footprint_opacity": 0.9},
}
DEFAULTS: dict[str, Any] = {"enabled": True, "preset": "standard", "dust": -1.0, "footprint_lifetime": -1.0,
                            "footprint_opacity": -1.0, "wet_prints": True, "stride": 0.0, "contact_frames": []}


class SurfaceFxError(ValueError):
    """SurfaceFX settings that can't be used."""


@dataclass(frozen=True)
class Settings:
    enabled: bool = True
    dust: float = 1.0  # 0-2
    lifetime: float = 6.0  # s a footprint lasts
    opacity: float = 0.7  # a fresh footprint's
    wet_prints: bool = True
    stride: float = 0.0  # px a step (0: from the character's height)
    contact_frames: tuple[int, ...] = ()


def _number(raw: dict[str, Any], key: str, lo: float, hi: float) -> float | None:
    """``raw[key]`` as a number in lo..hi, or None for -1 (the preset's)."""
    value = raw.get(key, DEFAULTS[key])
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise SurfaceFxError(f"SurfaceFX {key} must be a number (got {value!r})")
    if value == -1:
        return None
    if not lo <= value <= hi:
        raise SurfaceFxError(f"SurfaceFX {key} must be between {lo:g} and {hi:g}, or -1 for the preset's (got {value!r})")
    return float(value)


def parse_settings(raw: Any) -> Settings:
    """``behaviour_config.SurfaceFX`` as the game reads it (Studio and AI: checked by ``set_behaviour_param``)."""
    raw = dict(raw or {})
    preset = str(raw.get("preset", "standard") or "standard").strip().lower()
    if preset not in PRESETS:
        raise SurfaceFxError(f"SurfaceFX preset must be one of {', '.join(PRESETS)} (got {raw.get('preset')!r})")
    base = PRESETS[preset]
    for key in ("enabled", "wet_prints"):
        if not isinstance(raw.get(key, True), bool):
            raise SurfaceFxError(f"SurfaceFX {key} must be true or false (got {raw.get(key)!r})")
    dust = _number(raw, "dust", 0.0, 2.0)
    lifetime = _number(raw, "footprint_lifetime", 0.5, 60.0)
    opacity = _number(raw, "footprint_opacity", 0.0, 1.0)
    stride = raw.get("stride", 0.0)
    if isinstance(stride, bool) or not isinstance(stride, (int, float)) or not (stride == 0 or MIN_STRIDE <= stride <= 128):
        raise SurfaceFxError(f"SurfaceFX stride must be 0 (from the character's height) or {MIN_STRIDE:g} to 128 px "
                             f"(got {stride!r})")
    frames = raw.get("contact_frames", []) or []
    if not isinstance(frames, (list, tuple)) or not all(isinstance(f, int) and not isinstance(f, bool) and f >= 0
                                                        for f in frames):
        raise SurfaceFxError(f"SurfaceFX contact_frames must be a list of frame numbers (got {frames!r})")
    return Settings(enabled=bool(raw.get("enabled", True)), dust=base["dust"] if dust is None else dust,
                    lifetime=base["footprint_lifetime"] if lifetime is None else lifetime,
                    opacity=base["footprint_opacity"] if opacity is None else opacity,
                    wet_prints=bool(raw.get("wet_prints", True)), stride=float(stride),
                    contact_frames=tuple(sorted(set(frames))))


class StepClock:
    """When a walking character's foot comes down: every ``stride`` px it actually moves (a wall, a stop or turning on
    the spot is no movement, so no step), or, with ``contact`` given, on its animation's contact frames (with a step
    forced every two strides without one). At most one step an update; a move longer than TELEPORT_PX is a jump (a
    door, a respawn): no step, and the count starts again."""

    def __init__(self, stride: float) -> None:
        self.stride = max(1.0, float(stride))
        self.travelled = self.stride / 2  # (the first step comes half a stride after it sets off)

    def advance(self, moved: float, dt: float, contact: bool | None = None) -> bool:
        if moved > TELEPORT_PX:
            self.travelled = self.stride / 2
            return False
        if moved <= 0.0 or (dt > 0.0 and moved / dt < MIN_SPEED):
            return False  # (standing: what it had walked is kept)
        if contact is None:
            self.travelled += moved
            if self.travelled >= self.stride:  # (a slow frame: one step, the next half a stride on: never a burst)
                self.travelled = min(self.travelled - self.stride, self.stride / 2)
                return True
            return False
        self.travelled += moved
        if contact or self.travelled >= 2 * self.stride:
            self.travelled = 0.0
            return True
        return False


def intensity(speed: float) -> float:
    """0 at walking off, 1 from RUN_SPEED px/s."""
    return min(1.0, max(0.0, (speed - MIN_SPEED) / (RUN_SPEED - MIN_SPEED)))


def puff_count(speed: float, dust: float, surface: str | None) -> int:
    """Puffs a step raises: none where the ground raises no dust or ``dust`` is 0; else more with speed and with the
    ground's and the setting's dust (standard dirt: 4 creeping, 7 walking, 8 running; subtle 3-4; strong 6-12)."""
    strength = DUST.get(surface or "", 0.0) * dust
    return 0 if strength <= 0.0 else max(2, round(1 + (3 + 4 * intensity(speed)) * min(1.5, strength)))


# --- what is underfoot ------------------------------------------------------------------------------------------

def terrain_surface(terrain: Any, x: float, y: float) -> str | None:
    """A sculpted ground's surface at (x, y) px by its paint; plain or unpainted ground (or painted Grass, the same
    data): None."""
    if terrain is None or getattr(terrain, "paint", None) is None:
        return None
    return TERRAIN.get(terrain.material_at(x, y))


def tile_surface(instance: Any, x: float, y: float, unknown: set[str] | None = None) -> str | None:
    """A 2D map's surface at (x, y) px: the ``surface`` property of the topmost tile under the characters (layers
    with z < 0) that has one. A value that isn't a surface is none; ``unknown`` (the room's): each such value is
    logged the first time it is met."""
    if instance is None:
        return None
    from engine.tilemap import FLIP_MASK  # noqa: PLC0415

    (width, height), (tw, th) = instance.layer_dimensions, instance.tile_size
    if width <= 0 or height <= 0 or tw <= 0 or th <= 0:
        return None
    for layer in sorted((lay for lay in instance.draw_layers if lay.z < 0), key=lambda lay: -lay.z):
        data = instance.layer_data.get(layer.id)
        if not data:
            continue
        ox, oy = instance.layer_offsets.get(layer.id, (0.0, 0.0))
        col, row = math.floor((x - ox) / tw), math.floor((height * th + oy - y) / th)
        if not (0 <= col < width and 0 <= row < height) or row * width + col >= len(data):
            continue
        gid = int(data[row * width + col] or 0) & ~FLIP_MASK
        if not gid:
            continue
        tileset = next((ts for ts in instance.tilesets if ts.contains(gid)), None)
        surface = (tileset.tile_properties.get(gid - tileset.first_gid) or {}).get("surface") if tileset else None
        if surface:
            if surface in SURFACES:
                return str(surface)
            if unknown is not None and str(surface) not in unknown:
                unknown.add(str(surface))
                from engine.logging_tools import get_logger  # noqa: PLC0415

                get_logger(__name__).warning("[Mesh][SurfaceFX] a tile's surface %r isn't one of %s: no footstep "
                                             "effects on it", surface, ", ".join(SURFACES))
            return None
    return None


def _structure_surfaces(window: Any, renderer: Any) -> dict[str, str]:
    marks = marks_of(window)
    if marks.structures is None:
        settings = getattr(renderer, "settings", None)
        marks.structures = {s.id: s.surface for s in getattr(settings, "structures", ()) if s.surface}
    return marks.structures


def in_water(window: Any, x: float, y: float, z: float) -> bool:
    """Whether feet at (x, y) px and elevation ``z`` m stand in water: a pond (as ``WaterSurface`` sees it; in an
    HD-2D room by the World's own rule, ``World.excess``: a floor from a body's height under its level to just over
    it, so neither a dock above it nor the ground under a raised one is wet; a pond whose shore is the sculpted ground,
    any floor under its level) or a river's water (``World.water_at``: never on a deck above it)."""
    from engine import water as water_mod  # noqa: PLC0415
    from engine.hd2d.world import POND_DRY, body_of  # noqa: PLC0415

    hd2d = getattr(window, "hd2d_renderer", None) is not None
    world = getattr(window, "hd2d_world", None)
    tall = body_of(world)  # (an HD-2D room without a World: the base)
    for body in water_mod.bodies_of(window):
        cx, cy, level = body.place()
        if not water_mod.inside(body.water, (cx * PX_PER_M, cy * PX_PER_M), (x, y)):
            continue
        if not hd2d:
            return True
        if body.water.shore == "terrain" and getattr(world, "terrain", None) is not None:
            if z < level:
                return True
        elif level - tall < z < level + POND_DRY:
            return True
    return world is not None and world.water_at(x / PX_PER_M, y / PX_PER_M, z) is not None


def surface_at(window: Any, x: float, y: float, z: float) -> tuple[str | None, float]:
    """(surface, the elevation m of the floor it is on) for feet at (x, y) px whose character stands at ``z`` m."""
    if in_water(window, x, y, z):
        return "water", z
    renderer = getattr(window, "hd2d_renderer", None)
    world = getattr(window, "hd2d_world", None)
    if world is not None:
        where = world.stand(x / PX_PER_M, y / PX_PER_M, z, 0.0, 0.0)
        if where is None:
            return None, z
        floor = where[1]
        if floor == "ground":
            return terrain_surface(world.terrain, x, y), where[0]
        return _structure_surfaces(window, renderer).get(floor.split("/", 1)[0]), where[0]
    if renderer is not None:  # an HD-2D room without floors: its ground
        return terrain_surface(getattr(renderer, "terrain", None), x, y), z
    scene = getattr(window, "scene_controller", None)
    return tile_surface(getattr(scene, "tilemap_instance", None), x, y, marks_of(window).unknown), 0.0


def ground_wet(window: Any, x: float, y: float, z: float) -> bool:
    """Whether the ground is wet for feet at (x, y) px on a floor at ``z`` m: the room's rain falls or its
    ``settings.wet_ground`` is true, and no HD-2D floor is over the head there."""
    settings = getattr(getattr(window, "scene_controller", None), "scene_settings", None)
    if not (isinstance(settings, dict) and settings.get("wet_ground") is True):
        from engine.water import room_rain  # noqa: PLC0415

        if room_rain(window) <= 0.0:
            return False
    world = getattr(window, "hd2d_world", None)
    if world is None:
        return True
    from engine.hd2d.world import body_of  # noqa: PLC0415

    return not any(h > z + body_of(world) for h, _ in world.heights_at(x / PX_PER_M, y / PX_PER_M))


# --- the room's marks -------------------------------------------------------------------------------------------

class Marks:
    """A room's footprints and puffs: (born s, ...) tuples, oldest first, at most MAX_PRINTS and MAX_PUFFS."""

    def __init__(self) -> None:
        self.time = 0.0  # s: the room's clock (engine.environment room_time) as last read: each frame, each mark made
        # (born, life, opacity, (r, g, b), corners: four (x, y, z) m)
        self.prints: deque[tuple[float, float, float, tuple[float, float, float], tuple[tuple[float, float, float], ...]]] = \
            deque(maxlen=MAX_PRINTS)
        # (born, life, (x, y, z) m, (vx, vy) m/s, size m, opacity, (r, g, b))
        self.puffs: deque[tuple[float, float, tuple[float, float, float], tuple[float, float], float, float,
                                tuple[float, float, float]]] = deque(maxlen=MAX_PUFFS)
        self.structures: dict[str, str] | None = None  # structure id -> surface (made on the first step on one)
        self.unknown: set[str] = set()  # tile surface values met that aren't surfaces (each logged once a room)
        self.layer: MarkLayer | None = None
        self.error: str | None = None  # why nothing is drawn in this room (the driver refused the layer)
        self.draw_calls = 0

    def prune(self) -> None:
        """Drop what has faded (each deque is in the order things were made; lives differ: the front's is checked)."""
        now = self.time
        while self.prints and now - self.prints[0][0] >= self.prints[0][1]:
            self.prints.popleft()
        while self.puffs and now - self.puffs[0][0] >= self.puffs[0][1]:
            self.puffs.popleft()


def marks_of(window: Any) -> Marks:
    """The room shown's marks (``engine.environment``: each room starts with none), made on the first."""
    room = environment_of(window).room
    if room.marks is None:
        room.marks = Marks()
    marks: Marks = room.marks
    return marks


def release(window: Any) -> None:
    """Free the marks' layer (its GPU objects): before the next room is built, and as the window closes."""
    marks = environment_of(window).room.marks
    if marks is not None and marks.layer is not None:
        marks.layer.release()
        marks.layer = None


def follow_clock(window: HasEnvironment) -> None:
    """Each frame, after the room's clock moved (engine.environment; not while paused): the marks age by it, and what
    has faded is dropped."""
    marks = environment_of(window).room.marks
    if marks is not None:
        marks.time = environment_of(window).room_time
        marks.prune()


def advance(window: Any, delta_time: float) -> None:
    """Compatibility (TD3 shim, until TD4): the window's clock moves (``engine.environment.advance``), then the marks
    follow it. The engine's loops advance the clock themselves and call ``follow_clock``."""
    advance_clock(window, delta_time)
    follow_clock(window)


def print_corners(world: Any, x: float, y: float, z: float, direction: tuple[float, float],
                  side: float) -> tuple[tuple[float, float, float], ...] | None:
    """A footprint's four corners (m) at the feet (x, y) px, the floor at ``z`` m, pointing ``direction`` (a unit
    vector), ``side`` -1 left / 1 right of the path. Each corner lies on the floor nearest the feet' (``floor_at``),
    PRINT_LIFT above it; one that would land a step or more away (a deck's edge, a ledge) or on no floor at all (deep
    water, past the world's edge): no print (never stretched down to the ground below, never floating)."""
    from engine.hd2d.world import floor_at, step_of  # noqa: PLC0415

    step = step_of(world)
    dx, dy = direction
    nx, ny = -dy, dx  # (left of the way it walks)
    cx, cy = x / PX_PER_M + nx * PRINT_SIDE * -side, y / PX_PER_M + ny * PRINT_SIDE * -side
    half_l, half_w = PRINT_SIZE[0] / 2, PRINT_SIZE[1] / 2
    out = []
    for a, b in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        px, py = cx + dx * half_l * a + nx * half_w * b, cy + dy * half_l * a + ny * half_w * b
        h = floor_at(world, px, py, z) if world is not None else z
        if h is None or abs(h - z) >= step:
            return None
        out.append((px, py, h + PRINT_LIFT))
    return tuple(out)


def add_print(window: Any, corners: tuple[tuple[float, float, float], ...], rgb: tuple[float, float, float],
              opacity: float, life: float) -> None:
    if opacity > 0.0:
        marks = marks_of(window)
        marks.time = environment_of(window).room_time  # (made now, by the room's clock)
        marks.prints.append((marks.time, life, opacity, rgb, corners))


def add_puffs(window: Any, x: float, y: float, z: float, direction: tuple[float, float], count: int, strength: float,
              rgb: tuple[float, float, float], seed: int, amount: float = 1.0) -> None:
    """``count`` small puffs about the foot at (x, y) px, z m: each its own size, place, life and drift, mostly back from
    the way it walks and a little to the sides; bigger and quicker with ``strength`` (0-1, from speed), a little
    bigger with ``amount`` (the ground's and the setting's dust, 1 for the standard preset on dirt). Repeatable:
    the same step (``seed``) always raises the same puffs."""
    marks = marks_of(window)
    marks.time = environment_of(window).room_time  # (made now, by the room's clock)
    back = math.atan2(-direction[1], -direction[0])
    for i in range(count):
        a = back + (_jitter(seed, i, 0) - 0.5) * 2.4  # (behind it, fanning up to about 70 degrees either side)
        start = PUFF_SPREAD * _jitter(seed, i, 1)
        speed = (0.20 + 0.50 * strength) * (0.5 + _jitter(seed, i, 2))
        marks.puffs.append((marks.time, PUFF_LIFE * (0.67 + 0.66 * _jitter(seed, i, 4)),
                            (x / PX_PER_M + math.cos(a) * start, y / PX_PER_M + math.sin(a) * start, z),
                            (math.cos(a) * speed, math.sin(a) * speed),
                            PUFF_SIZE * (0.7 + 0.8 * strength) * (0.6 + 0.8 * _jitter(seed, i, 3))
                            * (0.85 + 0.15 * min(1.5, amount)),
                            0.6 + 0.3 * _jitter(seed, i, 5) + 0.1 * strength, rgb))


def _jitter(seed: int, i: int, k: int) -> float:
    """A repeatable number in [0, 1) for puff ``i`` of step ``seed``, its ``k``-th property (no random state)."""
    return ((seed * 7919 + i * 104729 + k * 1299709) * 2654435761 % 4294967296) / 4294967296


# --- drawing ----------------------------------------------------------------------------------------------------

VS = """
#version 330
uniform mat4 u_vp; uniform float u_scale;
in vec3 in_pos; in vec2 in_uv; in vec4 in_colour;
out vec2 v_uv; out vec4 v_colour;
void main() { v_uv = in_uv; v_colour = in_colour; gl_Position = u_vp * vec4(in_pos * u_scale, 1.0); }
"""
FS_HEAD = """
#version 330
uniform int u_soft;
in vec2 v_uv; in vec4 v_colour;
"""
FS_BODY = """
void main() {
    vec2 q = (floor(v_uv * 8.0) + 0.5) / 8.0;  // on the art's pixel grid (a mark is about 8 texels across)
    float d = length(q - 0.5) * 2.0; if (d > 1.0) discard;
    float a = v_colour.a * (u_soft == 1 ? 1.0 - d * d * 0.6 : (d > 0.75 ? 0.75 : 1.0));  // dust soft, prints crisp
    f_color = vec4(v_colour.rgb, a); f_emit = vec4(0.0, 0.0, 0.0, a);
}
"""
_FLOATS = 9  # x, y, z, u, v, r, g, b, a


def _quad(out: list[float], corners: Any, rgba: tuple[float, float, float, float]) -> None:
    for (x, y, z), (u, v) in zip(corners, ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0))):
        out.extend((x, y, z, u, v, *rgba))


def build(marks: Marks, right: tuple[float, float, float], up: tuple[float, float, float],
          light: tuple[float, ...] = (1.0, 1.0, 1.0)) -> tuple[list[float], int, int]:
    """This frame's vertices: the prints' quads, then the puffs' (facing ``right`` and ``up``), both in the room's
    ``light``; (floats, prints, puffs). A new list each frame there are marks (at most the caps' 288 quads: about
    41 KB), none when there are none."""

    def lit(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
        return min(1.0, rgb[0] * light[0]), min(1.0, rgb[1] * light[1]), min(1.0, rgb[2] * light[2])

    now, out = marks.time, list[float]()
    for born, life, opacity, rgb, corners in marks.prints:
        t = (now - born) / life
        fade = 1.0 if t <= FADE_START else 1.0 - apply_curve("linear", (t - FADE_START) / (1.0 - FADE_START))
        _quad(out, corners, (*lit(rgb), opacity * max(0.0, fade)))
    for born, life, (x, y, z), (vx, vy), size, opacity, rgb in marks.puffs:
        t = min(1.0, (now - born) / life)
        ease = t * (1.0 - t / 2)  # (slowing as it spreads)
        cx, cy = x + vx * life * ease, y + vy * life * ease
        s = size * (1.0 + 0.5 * t) / 2  # (half its width)
        lift = PUFF_RISE * ease
        bx, by, bz = cx + up[0] * lift, cy + up[1] * lift, z + up[2] * lift
        rx, ry, rz = right[0] * s, right[1] * s, right[2] * s
        ux, uy, uz = up[0] * 1.6 * s, up[1] * 1.6 * s, up[2] * 1.6 * s  # (a little squat: low dust)
        _quad(out, ((bx - rx, by - ry, bz - rz), (bx + rx, by + ry, bz + rz),
                    (bx - rx + ux, by - ry + uy, bz - rz + uz), (bx + rx + ux, by + ry + uy, bz + rz + uz)),
              (*lit(rgb), opacity * (1.0 - apply_curve("ease_in", t))))  # (seen, then gone)
    return out, len(marks.prints), len(marks.puffs)


class MarkLayer:
    """The marks on the GPU: one program, one vertex buffer sized for the caps (rewritten each frame it draws), one
    index buffer; ``release`` frees them."""

    def __init__(self, ctx: Any, *, gl: Any) -> None:
        from array import array  # noqa: PLC0415

        from engine.hd2d.bloom import OUTPUTS  # noqa: PLC0415

        self.ctx = ctx
        self.program: Any = None
        self.vbo: Any = None
        self.ibo: Any = None
        self.geometry: Any = None
        self.counts = (0, 0)  # (prints, puffs) in the buffer now
        quads = MAX_PRINTS + MAX_PUFFS
        try:
            self.program = ctx.program(vertex_shader=VS, fragment_shader=FS_HEAD + OUTPUTS + FS_BODY)
            self.vbo = ctx.buffer(reserve=quads * 4 * _FLOATS * 4)
            idx = array("I")
            for q in range(quads):
                b = q * 4
                idx.extend((b, b + 1, b + 2, b + 2, b + 1, b + 3))
            self.ibo = ctx.buffer(data=idx.tobytes())
            self.geometry = ctx.geometry([gl.BufferDescription(self.vbo, "3f 2f 4f", ["in_pos", "in_uv", "in_colour"])],
                                         index_buffer=self.ibo, index_element_size=4)
        except BaseException:
            self.release()
            raise

    def write(self, floats: list[float], prints: int, puffs: int) -> None:
        from array import array  # noqa: PLC0415

        if floats:
            self.vbo.write(array("f", floats).tobytes())
        self.counts = (prints, puffs)

    def render(self, vp: tuple[float, ...], scale: float, part: str) -> int:
        """Draw the prints (crisp) or the puffs (soft), blended, writing no depth; the draws made (0 or 1)."""
        prints, puffs = self.counts
        first, count = (0, prints) if part == "prints" else (prints, puffs)
        if not count:
            return 0
        prog = self.program
        prog["u_vp"], prog["u_scale"], prog["u_soft"] = vp, scale, 0 if part == "prints" else 1
        fbo = self.ctx.active_framebuffer
        with self.ctx.enabled(self.ctx.BLEND):
            fbo.depth_mask = False
            self.geometry.render(prog, first=first * 6, vertices=count * 6)
            fbo.depth_mask = True
        return 1

    def gl_objects(self) -> list[Any]:
        return [o for o in (self.program, self.vbo, self.ibo) if o is not None]

    def release(self) -> None:
        if self.geometry is not None:
            self.geometry.flush()  # (its vertex array, as water's and the particles' layers free theirs)
        for obj in (self.vbo, self.ibo, self.program):
            if obj is not None:
                obj.delete()
        self.vbo = self.ibo = self.program = self.geometry = None


def _gpu_refused() -> tuple[type[BaseException], ...]:
    """What the GPU raises when it refuses a program or a buffer (a draw only with MESH_GL_CHECK=1: engine.gl_checks; as engine.hd2d.renderer's)."""
    from pyglet.gl import GLException  # noqa: PLC0415

    import engine.optional_arcade as optional_arcade  # noqa: PLC0415  # the engine's one arcade import route

    return (optional_arcade.arcade.gl.ShaderException, GLException)


def _refused(window: Any, marks: Marks, exc: BaseException) -> None:
    """The driver refused the marks: none drawn in this room (its next load tries again), said once."""
    marks.error = f"footstep effects: {exc}"
    release(window)
    from engine.logging_tools import get_logger  # noqa: PLC0415

    get_logger(__name__).error("[Mesh][SurfaceFX] %s (off in this room)", marks.error)


def _layer(window: Any, marks: Marks) -> MarkLayer | None:
    if marks.layer is None and marks.error is None:
        import engine.optional_arcade as optional_arcade  # noqa: PLC0415  # the engine's one arcade import route

        try:
            marks.layer = MarkLayer(window.ctx, gl=optional_arcade.arcade.gl)
        except _gpu_refused() as exc:
            _refused(window, marks, exc)
    return marks.layer


def draw_3d(window: Any, vp: tuple[float, ...], part: str, *, right: tuple[float, float, float] = (1.0, 0.0, 0.0),
            light: tuple[float, ...] = (1.0, 1.0, 1.0)) -> int:
    """An HD-2D frame's marks (``engine.hd2d.renderer``): ``prints`` before its characters (writes this frame's
    buffer), ``puffs`` after them. Returns the draws made (0 when there are no marks)."""
    marks = environment_of(window).room.marks
    if marks is None or not (marks.prints or marks.puffs):
        return 0
    layer = _layer(window, marks)
    if layer is None:
        return 0
    try:
        if part == "prints":
            layer.write(*build(marks, right, (0.0, 0.0, 1.0), light))
            marks.draw_calls = 0
        drawn = layer.render(vp, 1.0, part)
    except _gpu_refused() as exc:  # (as draw_2d: off in this room, said once, the room drawn on without it)
        marks.draw_calls = 0
        _refused(window, marks, exc)
        return 0
    marks.draw_calls += drawn
    return drawn


def draw_2d(window: Any) -> None:
    """A 2D room's marks: on the map, under its characters (``engine.scene_controller_parts.rendering``)."""
    marks = environment_of(window).room.marks
    if marks is None or not (marks.prints or marks.puffs) or getattr(window, "hd2d_renderer", None) is not None:
        if marks is not None:
            marks.draw_calls = 0
        return
    layer = _layer(window, marks)
    if layer is None:
        return
    ctx = window.ctx
    try:
        layer.write(*build(marks, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
        vp = tuple(ctx.projection_matrix @ ctx.view_matrix)
        marks.draw_calls = layer.render(vp, PX_PER_M, "prints") + layer.render(vp, PX_PER_M, "puffs")
    except _gpu_refused() as exc:  # (as water.draw_2d: off in this room, said, never taking the game down)
        marks.draw_calls = 0
        _refused(window, marks, exc)
