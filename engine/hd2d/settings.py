"""A scene's HD-2D settings (``settings.hd2d``), validated. Positions are Mesh pixels like everything else in a
scene (x east, y north); 32 px is one metre in the 3D world.

    "settings": {"hd2d": {
        "structures": [{"id": "outpost", "model": "assets/models/stone_outpost.glb", "x": 384, "y": 256, "elevation": 0,
                        "rotation": 0, "scale": 1.0}],
        "ground": {"texture": "assets/textures/grass.png", "from": [0, 0], "to": [768, 512], "elevation": 0},
        "camera": {"pitch": 32, "fov": 30, "distance": 15, "ortho": false, "follow": "player", "height": 0.8,
                   "bounds": [0, 0, 768, 512], "view_scale": "fixed"},
        "sun": [-0.45, -0.55, 0.7], "ambient": 0.55,
        "shadows": true, "shadow_resolution": 2048, "sky": "#76a0d6", "water_reflections": "full"
    }}

``sun`` may also be ``{"direction": [x, y, z], "color": "#ffe8c0", "intensity": 1.0}`` (a direction alone is white
sunlight of intensity 1). Lamps are the scene's ordinary ``lights`` (as 2D rooms use them; ``parse_scene_lights``),
with an optional HD-2D ``elevation``; a light of ``"type": "ambient"`` tints the ambient light. The room's
``lighting_shadow_softness`` (sharp / soft / softer) and ``lighting_shadow_strength`` shape HD-2D shadows as they
shape 2D ones. ``sky`` is the colour behind everything (an interior's darkness, say). ``water_reflections`` is how its
puddles and ponds mirror what stands above them: ``"full"`` (a copy of the frame, 8 bytes a pixel), ``"half"`` (a
half-size copy: a quarter of the memory, coarser mirror images) or ``"sky"`` (the sky's colour only, no copy).
``depth_of_field`` is its lens blur (engine.hd2d.dof; no key: off). ``post`` is its colour grade and vignette
(engine.hd2d.post; no key: off). ``haze`` is its atmospheric depth (engine.hd2d.haze; no key: off). ``bloom`` is
its glow from what emits light (engine.hd2d.bloom; no key: off). ``backdrop`` is a distant panorama picture drawn
behind everything in place of the ``sky`` colour (engine.hd2d.backdrop; no key: off).
``camera.view_scale`` is what a bigger window shows: ``"fixed"`` (default) the same view, scaled up; ``"window"``
more of the world, at the pixel density a 720-line window shows the authored view (engine.hd2d.camera.window_fov).
``rivers`` are its streams (engine.hd2d.river: a list of ``{"id", "points": [[x, y, width, level], ...]}``, upstream
to downstream).
"""

from __future__ import annotations

import math
import posixpath
import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable

from engine.hd2d.placement import PIXELS_PER_METRE as PIXELS_PER_METRE  # (re-exported; owned by placement)

# What a structure's floors may be for footstep effects (engine.surface_fx; Studio: its Ground type)
STRUCTURE_SURFACES = ("dirt", "sand", "grass", "stone", "wood", "snow")


class Hd2dSettingsError(ValueError):
    """A scene's HD-2D settings are unusable; the message names the key. ``at``: where it stands in settings.hd2d (its
    keys, and list places), when one setting is to blame, and ``unknown``: the keys there that aren't known."""

    at: tuple[str | int, ...] | None = None
    unknown: tuple[str, ...] = ()


def _refused(where: str, said: str, unknown: Iterable[str] = ()) -> Hd2dSettingsError:
    """The refusal of the setting at ``where`` ("settings.hd2d.structures[0].scale")."""
    exc = Hd2dSettingsError(f"{where} {said}")
    exc.at = tuple(int(step) if step.isdigit() else step for step in re.split(r"[.\[\]]+", where)[2:] if step)
    exc.unknown = tuple(sorted(unknown))
    return exc


@dataclass(frozen=True)
class Move:
    """``move`` of a structure: it goes ``to`` (metres from where it is placed: x, y, up) over ``seconds`` while ``when``
    (a ``show_when``: flags that must be set, flags that must be clear) holds, and back when it does not. No ``when``
    (None): only a game's call (engine.hd2d.movers.move_structure) moves it."""

    to: tuple[float, float, float] = (0.0, 0.0, 0.0)
    seconds: float = 1.0
    when: tuple[tuple[str, ...], tuple[str, ...]] | None = None


@dataclass(frozen=True)
class Structure:
    model: str  # project-relative path to a .glb
    x: float
    y: float
    elevation: float = 0.0
    rotation: float = 0.0  # degrees, about the vertical axis
    scale: float = 1.0
    id: str = ""  # stable within the scene ("structure<index>" when not given): names its floors ("outpost/deck")
    # In play, the part of it between the camera and the followed character (above that character's floor) is not
    # drawn, so a house never hides the player behind or inside it (renderer.cutaway_cuts: only where it covers the
    # character's picture). Opt-in, per structure.
    cutaway: bool = False
    # What its floors are for footstep effects (engine.surface_fx): one of STRUCTURE_SURFACES, or "" (none: no effects)
    surface: str = ""
    # (flags that must be set, flags that must be clear) for it to be there at all (``show_when`` in the room file, the
    # keys of an entity's ConditionalActivator); a hidden structure is neither drawn nor collided with. () and (): always
    show_when: tuple[tuple[str, ...], tuple[str, ...]] = ((), ())
    move: Move | None = None  # where it goes (and when): see Move

    def shown(self, get_flag: Callable[[str, bool], bool] | None) -> bool:
        """Whether the flags (``window.get_flag``) leave it there: the entities' own test (engine.scene_entity_gating)."""
        return show_when_passes(self.show_when, get_flag)


def show_when_passes(show_when: tuple[tuple[str, ...], tuple[str, ...]],
                     get_flag: Callable[[str, bool], bool] | None) -> bool:
    """Whether the flags (``window.get_flag``; None: as authored) meet a parsed ``show_when`` (``parse_show_when``):
    the entities' own test (engine.scene_entity_gating). Structures and a room's particle effects ask it."""
    require, forbid = show_when
    if not require and not forbid:
        return True
    from engine.scene_entity_gating import entity_passes_flag_gates  # noqa: PLC0415

    return entity_passes_flag_gates({"require_flags": list(require), "forbid_flags": list(forbid)}, get_flag=get_flag)


@dataclass(frozen=True)
class Ground:
    texture: str | None
    lo: tuple[float, float]
    hi: tuple[float, float]
    elevation: float = 0.0
    terrain: Any = None  # its sculpted heights and paint (engine.hd2d.terrain): {"cell", "chunks", ...}; None plain

    def __hash__(self) -> int:  # (terrain is a dict: hashed by what it reads as)
        return hash((self.texture, self.lo, self.hi, self.elevation, repr(self.terrain)))


@dataclass(frozen=True)
class CameraSettings:
    pitch: float = 32.0  # degrees below horizontal
    fov: float = 30.0  # vertical field of view, degrees
    distance: float = 15.0  # metres from the target
    ortho: bool = False
    follow: str = "player"  # entity tag the camera follows
    height: float = 0.8  # metres above the followed entity's feet
    # px (x0, y0, x1, y1): the follow camera never shows past these edges of the room, and centres on them where
    # they are smaller than the picture (a small interior stays still). None: it simply follows.
    bounds: tuple[float, float, float, float] | None = None
    # "fixed": every window shows the same view, scaled to fit. "window": a taller window shows more of the world at
    # the pixel density a 720-line one shows the authored view (engine.hd2d.camera.window_fov).
    view_scale: str = "fixed"


VIEW_SCALES = ("fixed", "window")

Rgb = tuple[float, float, float]
LAMP_HEIGHT_PX = 48.0  # a lamp without an elevation hangs 1.5 m up
MAX_LIGHTS = 8  # lamps lit per room (the shader's budget)
MAX_SHADOW_LIGHTS = 2  # of them, casting shadows (each a 6-face shadow map)


@dataclass(frozen=True)
class PointLight:
    x: float  # px
    y: float
    elevation: float  # px above the ground
    radius: float  # px: its light ends here
    color: Rgb  # 0..1
    intensity: float = 1.0
    shadows: bool = True


@dataclass(frozen=True)
class Hd2dSettings:
    structures: tuple[Structure, ...] = ()
    ground: Ground | None = None
    camera: CameraSettings = field(default_factory=CameraSettings)
    sun: tuple[float, float, float] = (-0.45, -0.55, 0.70)  # towards the sun
    ambient: float = 0.55
    sun_color: Rgb = (1.0, 1.0, 1.0)
    sun_intensity: float = 1.0
    ambient_color: Rgb = (1.0, 1.0, 1.0)
    shadows: bool = True
    shadow_resolution: int = 2048
    shadow_softness: str = "sharp"  # the room's lighting_shadow_softness
    shadow_strength: float = 1.0  # the room's lighting_shadow_strength: 0 none .. 1 full
    lights: tuple[PointLight, ...] = ()
    sky: Rgb = (118 / 255, 160 / 255, 214 / 255)
    water_reflections: str = "full"  # engine.water.REFLECTIONS
    terrain_error: str | None = None  # why the ground's sculpted heights were set aside (parse_hd2d(lenient=True))
    scatter: dict[str, Any] = field(default_factory=dict, hash=False)  # scattered decoration (engine.hd2d.scatter, 20D)
    scatter_error: str | None = None  # why it was set aside (lenient)
    motion: Any = None  # how its decoration moves (engine.hd2d.motion.Motion, 20E); None: still
    wind: Any = None  # the room's wind (engine.wind.Wind: its settings.wind, set by the runtime); None: calm
    motion_error: str | None = None  # why its motion (or wind) was set aside (lenient)
    rivers: tuple[Any, ...] = ()  # its streams (engine.hd2d.river.River, #461)
    rivers_error: str | None = None  # why they were set aside (lenient)
    rivers_clamped: tuple[str, ...] = ()  # their numbers over or under a limit, played at it (lenient): a line each
    depth_of_field: Any = None  # its depth of field (engine.hd2d.dof.DepthOfField, #460); None: off
    dof_error: str | None = None  # why it was set aside (lenient: off, the reason kept)
    post: Any = None  # its colour grade and vignette (engine.hd2d.post.Post, M17-L4-2); None: off
    post_error: str | None = None  # why it was set aside (lenient: off, the reason kept)
    haze: Any = None  # its atmospheric depth (engine.hd2d.haze.Haze, M17-L4-3); None: off
    haze_error: str | None = None  # why it was set aside (lenient: off, the reason kept)
    bloom: Any = None  # its glow (engine.hd2d.bloom.Bloom, M17-L4-4); None: off
    bloom_error: str | None = None  # why it was set aside (lenient: off, the reason kept)
    surface_error: str | None = None  # why a structure's footstep surface was set aside (lenient: none)
    backdrop: Any = None  # its distant panorama (engine.hd2d.backdrop.Backdrop, E42); None: the sky colour alone
    backdrop_error: str | None = None  # why it was set aside (lenient: off, the reason kept)
    body_scale: float = 1.0  # the room's character size (engine.hd2d.world.body_sizes): 1 as the engine's metres
    body_scale_error: str | None = None  # why it was set aside (lenient: 1, the reason kept)
    # (load_hd2d) every other setting that can't be used, or that this Mesh doesn't know: (where it stands: its keys, and
    # list places; why)
    set_aside: tuple[tuple[tuple[str | int, ...], str], ...] = ()

    def said_aside(self) -> str:
        """Why each of ``set_aside`` was, in one line."""
        return "; ".join(dict.fromkeys(why for _at, why in self.set_aside))

    def aside_in(self, *parts: str) -> dict[tuple[str | int, ...], str]:
        """What of ``set_aside`` is in these keys of settings.hd2d."""
        return {at: why for at, why in self.set_aside if at[0] in parts}

    def lost_by(self, chosen: set[tuple[str, ...]], *parts: str) -> str | None:
        """Why an edit that writes ``parts`` whole, setting only what it ``chosen`` (("camera", "pitch")), is refused
        (None: it isn't): it would write a default over a setting that is only set aside."""
        lost = next((why for at, why in self.aside_in(*parts).items() if at not in chosen), None)
        return f"{lost}. Set that first, or correct it in the room's file: this edit would lose it." if lost else None


STEP = 0.35  # m: the highest a character steps up or down without stairs (engine.hd2d.world's base)
BODY = 1.5  # m: a character's standing height (a 48 px sprite)
DEEP = BODY / 3  # m: water deeper than a third of a character's height can't be waded (0.5 m) ...
BODY_SCALE_RANGE = (0.5, 3.0)  # settings.hd2d.body_scale: half to three times the engine's character


def asset_path(value: Any, where: str) -> str:
    """The one rule for an HD-2D asset path (a structure's model, the ground's texture): relative to the project,
    inside it: no absolute or drive path, no '..'. Returns it with '/' separators. Whether the file really lies in
    the project (symlinks) is checked where the project's files are known (``engine.hd2d.glb.model_problem``,
    ``engine.hd2d.runtime``)."""
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise _refused(where, f"must be a project-relative path (got {value!r})")
    path = value.strip().replace("\\", "/")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in path.split("/"):
        raise _refused(where, f"must stay inside the project: a relative path without '..' (got {value!r})")
    return posixpath.normpath(path)


def _finite(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def parse_show_when(raw: Any, where: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """A structure's (or a particle effect's: engine.scene_particles) ``show_when``: ``{"require_flags": [...],
    "forbid_flags": [...]}`` (either may be left out)."""
    if raw is None:
        return (), ()
    if not isinstance(raw, dict):
        raise _refused(where, "must be an object with require_flags and/or forbid_flags")
    extra = set(raw) - {"require_flags", "forbid_flags"}
    if extra:
        raise _refused(where, f"has unknown keys: {', '.join(sorted(extra))}", extra)
    out = []
    for key in ("require_flags", "forbid_flags"):
        names = raw.get(key, [])
        if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
            raise _refused(f"{where}.{key}", f"must be a list of flag names (got {names!r})")
        out.append(tuple(n.strip() for n in names))
    return out[0], out[1]


MOVE_LIMIT_M, MOVE_MAX_SECONDS = 1000.0, 60.0


def parse_move(raw: Any, where: str) -> Move | None:
    """A structure's ``move``: ``{"to": {"x": m, "y": m, "up": m}, "seconds": s, "when": {...}}``; offsets are in METRES from
    where the structure is placed (its own x and y are pixels), ``when`` as ``show_when``. None or {} : none."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise _refused(where, "must be an object with to, seconds and when")
    extra = set(raw) - {"to", "seconds", "when"}
    if extra:
        raise _refused(where, f"has unknown keys: {', '.join(sorted(extra))} (turning is not supported yet)", extra)
    to = raw.get("to")
    if not isinstance(to, dict) or set(to) - {"x", "y", "up"}:
        raise _refused(f"{where}.to", f"must be an object with x, y and up, in metres (got {to!r})")
    try:
        offset = tuple(_number(to, key, f"{where}.to", 0.0, -MOVE_LIMIT_M, MOVE_LIMIT_M) for key in ("x", "y", "up"))
    except Hd2dSettingsError as exc:
        exc.args = (f"{exc.args[0]} (metres)",)
        raise
    seconds = _number(raw, "seconds", where, 1.0, 0.0, MOVE_MAX_SECONDS)
    when = None if raw.get("when") is None else parse_show_when(raw["when"], f"{where}.when")
    return Move((offset[0], offset[1], offset[2]), seconds, when)


def _number(block: dict, key: str, where: str, default: float, lo: float | None = None, hi: float | None = None) -> float:
    value = block.get(key, default)
    if not _finite(value):
        raise _refused(f"{where}.{key}", f"must be a finite number (got {value!r})")
    if (lo is not None and value < lo) or (hi is not None and value > hi):
        raise _refused(f"{where}.{key}", f"must be between {lo} and {hi} (got {value})")
    return float(value)


def _pair(block: dict, key: str, where: str, default: tuple[float, float]) -> tuple[float, float]:
    value = block.get(key, default)
    if not (isinstance(value, (list, tuple)) and len(value) == 2 and all(_finite(v) for v in value)):
        raise _refused(f"{where}.{key}", f"must be [x, y], finite numbers (got {value!r})")
    return float(value[0]), float(value[1])


def _bounds(value: Any, where: str) -> tuple[float, float, float, float] | None:
    if value is None:
        return None
    if not (isinstance(value, (list, tuple)) and len(value) == 4 and all(_finite(v) for v in value)
            and value[2] > value[0] and value[3] > value[1]):
        raise _refused(where, f"must be [x0, y0, x1, y1] in px with x1 > x0 and y1 > y0 (got {value!r})")
    return float(value[0]), float(value[1]), float(value[2]), float(value[3])


# Every key settings.hd2d may hold. docs/capabilities.md names each one (tests/test_capabilities_catalogue.py).
KEYS = frozenset({"structures", "ground", "camera", "sun", "ambient", "shadows", "shadow_resolution", "sky",
                  "water_reflections", "scatter", "motion", "rivers", "depth_of_field", "post", "haze", "bloom",
                  "backdrop", "body_scale"})


_SET_ASIDE = object()  # (load_hd2d) stands in the list for a structure it left out: the others keep their places and ids


def load_hd2d(raw: Any, *, map_size_px: tuple[float, float] | None = None) -> Hd2dSettings:
    """``settings.hd2d`` as a room is loaded with it, to play or to edit: ``parse_hd2d(lenient=True)``, and a setting
    that still can't be used, or that this Mesh doesn't know (a newer one's), is set aside by itself: its default is
    used (a structure without a usable model or place is left out) and ``set_aside`` says which and why. ``raw`` is not
    changed, so what is set aside stays in the room's file. Raises only when it isn't an object at all."""
    aside: list[tuple[tuple[str | int, ...], str]] = []
    while True:
        try:
            found = parse_hd2d(raw, map_size_px=map_size_px, lenient=True)
            return replace(found, set_aside=tuple(aside)) if aside else found
        except Hd2dSettingsError as exc:
            if exc.at is None:
                raise
            for at in [(*exc.at, key) for key in exc.unknown] or [exc.at]:
                raw = _without(raw, at)
                aside.append((at, str(exc)))


def _without(raw: dict[str, Any], path: tuple[Any, ...]) -> dict[str, Any]:
    """A copy of ``raw`` without what stands at ``path`` (its keys, and list places)."""
    if path[0] == "structures" and len(path) == 3 and path[2] in ("model", "x", "y"):
        path = path[:2]  # (no default stands in for these: the structure)
    out: Any = dict(raw)
    block = out
    for part in path[:-1]:
        block[part] = block = list(block[part]) if isinstance(block[part], list) else dict(block[part])
    if isinstance(block, list):
        block[path[-1]] = _SET_ASIDE
    elif path[-1] in block:
        del block[path[-1]]
        if path == ("ground",):
            block["ground"] = {}  # (a plain floor, not none)
    else:
        return _without(raw, path[:-1])  # (its default doesn't do either)
    return dict(out)


def parse_hd2d(raw: Any, *, map_size_px: tuple[float, float] | None = None, lenient: bool = False) -> Hd2dSettings:
    """``settings.hd2d`` as Hd2dSettings. Raises Hd2dSettingsError naming the bad key. ``lenient`` (loading a room
    to play or edit): broken sculpted heights are set aside, the ground flat, the reason kept in ``terrain_error``,
    rather than the whole room failing (and so on for each part with an ``_error``; a room is loaded with ``load_hd2d``,
    which sets any other wrong setting aside too)."""
    terrain_error = None
    if not isinstance(raw, dict):
        raise Hd2dSettingsError(f"settings.hd2d must be an object (got {type(raw).__name__})")
    unknown = set(raw) - KEYS
    if unknown:
        raise _refused("settings.hd2d", f"has unknown keys: {', '.join(sorted(unknown))}", unknown)
    structures = []
    surface_error: str | None = None  # (lenient) why a structure's footstep surface was set aside
    seen: set[str] = set()
    items = raw.get("structures", []) or []
    if not isinstance(items, list):
        raise _refused("settings.hd2d.structures", f"must be a list (got {type(items).__name__})")
    for i, item in enumerate(items):
        if item is _SET_ASIDE:
            continue
        where = f"settings.hd2d.structures[{i}]"
        if not isinstance(item, dict):
            raise _refused(where, "must be an object")
        extra = set(item) - {"id", "model", "x", "y", "elevation", "rotation", "scale", "cutaway", "surface", "show_when", "move"}
        if extra:
            raise _refused(where, f"has unknown keys: {', '.join(sorted(extra))}", extra)
        model = item.get("model")
        if not isinstance(model, str) or not model.lower().endswith(".glb"):
            raise _refused(f"{where}.model", f"must be a project-relative .glb path (got {model!r})")
        model = asset_path(model, f"{where}.model")
        sid = item.get("id", f"structure{i}")
        if not isinstance(sid, str) or not sid.strip() or "/" in sid:
            raise _refused(f"{where}.id", f"must be a non-empty name without '/' (got {sid!r})")
        if sid in seen:
            raise _refused(f"{where}.id", f"'{sid}' is used twice; structure ids must be unique in a scene")
        seen.add(sid)
        cutaway = item.get("cutaway", False)
        if not isinstance(cutaway, bool):
            raise _refused(f"{where}.cutaway", f"must be true or false (got {cutaway!r})")
        surface = item.get("surface", "")
        if surface != "" and surface not in STRUCTURE_SURFACES:
            problem = f"{where}.surface must be one of {', '.join(STRUCTURE_SURFACES)} (got {surface!r})"
            if not lenient:  # (authoring, Studio and AI: refused)
                raise Hd2dSettingsError(problem)
            # (playing or editing a room: only its footstep effects are set aside, never the room)
            surface_error = surface_error or f"{problem}: no footstep effects on its floors"
            surface = ""
        show_when = parse_show_when(item.get("show_when"), f"{where}.show_when")
        structures.append(Structure(model, _number(item, "x", where, 0.0), _number(item, "y", where, 0.0),
                                    _number(item, "elevation", where, 0.0), _number(item, "rotation", where, 0.0),
                                    _number(item, "scale", where, 1.0, 0.01, 100.0), sid, cutaway, surface,
                                    show_when, parse_move(item.get("move"), f"{where}.move")))
    ground = None
    if raw.get("ground") is not None:
        g = raw["ground"]
        if not isinstance(g, dict):
            raise _refused("settings.hd2d.ground", "must be an object")
        texture = g.get("texture")
        if texture is not None:
            texture = asset_path(texture, "settings.hd2d.ground.texture")
        default_hi = map_size_px or (32.0 * 24, 32.0 * 16)
        terrain = None
        lo, hi = _pair(g, "from", "settings.hd2d.ground", (0.0, 0.0)), _pair(g, "to", "settings.hd2d.ground", default_hi)
        elevation = _number(g, "elevation", "settings.hd2d.ground", 0.0)
        if g.get("terrain") is not None:
            from engine.hd2d.terrain import Terrain, TerrainError, parse_terrain  # noqa: PLC0415

            tries = [g["terrain"]]
            if lenient and isinstance(g["terrain"], dict) and "materials" in g["terrain"]:  # (broken paint alone: only
                tries.append({k: v for k, v in g["terrain"].items() if k != "materials"})  # the paint is set aside)
            for attempt, candidate in enumerate(tries):
                try:
                    terrain = parse_terrain(candidate)
                    if not terrain["chunks"] and not terrain.get("materials") and terrain.get("edges", "soft") == "soft":
                        terrain = None  # no heights, no paint, no edges chosen: the plain ground exactly
                    if terrain is not None:  # its chunks' keys and sizes against the ground's extent
                        Terrain.from_ground(Ground(texture, lo, hi, elevation, terrain))
                    break
                except TerrainError as exc:
                    if not lenient:
                        raise Hd2dSettingsError(str(exc)) from exc
                    terrain = None
                    if attempt == 0:
                        terrain_error = str(exc)
            if terrain_error and terrain is not None:
                terrain_error = f"its paint is set aside ({terrain_error})"
        ground = Ground(texture, lo, hi, elevation, terrain)
    c = raw.get("camera", {}) or {}
    if not isinstance(c, dict):
        raise _refused("settings.hd2d.camera", "must be an object")
    where = "settings.hd2d.camera"
    camera = CameraSettings(_number(c, "pitch", where, 32.0, 5.0, 89.0), _number(c, "fov", where, 30.0, 5.0, 120.0),
                            _number(c, "distance", where, 15.0, 1.0, 500.0), bool(c.get("ortho", False)),
                            str(c.get("follow", "player")), _number(c, "height", where, 0.8, -10.0, 50.0),
                            _bounds(c.get("bounds"), f"{where}.bounds"), c.get("view_scale", "fixed"))
    if camera.view_scale not in VIEW_SCALES:
        raise _refused(f"{where}.view_scale", f"must be fixed or window (got {camera.view_scale!r})")
    sun_raw = raw.get("sun", [-0.45, -0.55, 0.70])
    sun_block = sun_raw if isinstance(sun_raw, dict) else {"direction": sun_raw}
    extra = set(sun_block) - {"direction", "color", "intensity"}
    if extra:
        raise _refused("settings.hd2d.sun", f"has unknown keys: {', '.join(sorted(extra))}", extra)
    sun = sun_block.get("direction", [-0.45, -0.55, 0.70])
    if not (isinstance(sun, (list, tuple)) and len(sun) == 3 and all(_finite(v) for v in sun) and any(sun)):
        where = "settings.hd2d.sun.direction" if isinstance(sun_raw, dict) else "settings.hd2d.sun"
        raise _refused(where, f"must be a direction [x, y, z] of finite numbers (got {sun!r})")
    sun_color = rgb(sun_block.get("color", (255, 255, 255)))
    if sun_color is None:
        raise _refused("settings.hd2d.sun.color", f"must be a colour (got {sun_block.get('color')!r})")
    shadows = raw.get("shadows", True)
    if not isinstance(shadows, bool):
        raise _refused("settings.hd2d.shadows", f"must be true or false (got {shadows!r})")
    resolution = raw.get("shadow_resolution", 2048)
    if resolution not in (1024, 2048, 4096):
        raise _refused("settings.hd2d.shadow_resolution", f"must be 1024, 2048 or 4096 (got {resolution!r})")
    reflections = raw.get("water_reflections", "full")
    if reflections not in ("full", "half", "sky"):
        raise _refused("settings.hd2d.water_reflections", f"must be full, half or sky (got {reflections!r})")
    sky = rgb(raw.get("sky", "#76a0d6"))
    if sky is None:
        raise _refused("settings.hd2d.sky", f"must be a colour (got {raw.get('sky')!r})")
    scatter: dict[str, Any] = {}
    scatter_error = None
    if raw.get("scatter") is not None:
        from engine.hd2d.scatter import ScatterError, parse_scatter  # noqa: PLC0415

        try:
            scatter = parse_scatter(raw["scatter"])
        except ScatterError as exc:
            if not lenient:
                raise Hd2dSettingsError(str(exc)) from exc
            scatter_error = str(exc)  # (broken scatter: none drawn, the reason kept; the rest of the room stands)
    from engine.hd2d.motion import MotionError, parse_motion  # noqa: PLC0415

    motion_error = None
    try:
        motion = parse_motion(raw.get("motion"))
    except MotionError as exc:
        if not lenient:
            raise Hd2dSettingsError(str(exc)) from exc
        motion, motion_error = parse_motion(None), str(exc)  # (still, the reason kept)
    rivers: tuple[Any, ...] = ()
    rivers_error = None
    rivers_clamped: list[str] = []
    if raw.get("rivers") is not None:
        from engine.hd2d.river import RiverError, parse_rivers  # noqa: PLC0415

        bounds = ((ground.lo[0], ground.lo[1], ground.hi[0], ground.hi[1]) if ground is not None else
                  (0.0, 0.0, map_size_px[0], map_size_px[1]) if map_size_px is not None else None)
        try:
            rivers = parse_rivers(raw["rivers"], bounds, rivers_clamped if lenient else None)
        except RiverError as exc:
            if not lenient:
                raise Hd2dSettingsError(str(exc)) from exc
            rivers_error = str(exc)  # (broken rivers: none drawn, the reason kept; the rest of the room stands)
    from engine.hd2d.dof import OFF, DofError, parse_dof  # noqa: PLC0415

    dof_error = None
    try:
        dof = parse_dof(raw.get("depth_of_field"))
    except DofError as exc:
        if not lenient:
            raise Hd2dSettingsError(str(exc)) from exc
        dof, dof_error = OFF, str(exc)  # (off, the reason kept; the rest of the room stands)
    from engine.hd2d.post import PostError, parse_post  # noqa: PLC0415

    post_error = None
    try:
        post = parse_post(raw.get("post"))
    except PostError as exc:
        if not lenient:
            raise Hd2dSettingsError(str(exc)) from exc
        post, post_error = None, str(exc)  # (off, the reason kept; the rest of the room stands)
    from engine.hd2d.haze import HazeError, parse_haze  # noqa: PLC0415

    haze_error = None
    try:
        haze = parse_haze(raw.get("haze"))
    except HazeError as exc:
        if not lenient:
            raise Hd2dSettingsError(str(exc)) from exc
        haze, haze_error = None, str(exc)  # (off, the reason kept; the rest of the room stands)
    from engine.hd2d.bloom import BloomError, parse_bloom  # noqa: PLC0415

    bloom_error = None
    try:
        bloom = parse_bloom(raw.get("bloom"))
    except BloomError as exc:
        if not lenient:
            raise Hd2dSettingsError(str(exc)) from exc
        bloom, bloom_error = None, str(exc)  # (off, the reason kept; the rest of the room stands)
    from engine.hd2d.backdrop import BackdropError, parse_backdrop  # noqa: PLC0415

    backdrop_error = None
    try:
        backdrop = parse_backdrop(raw.get("backdrop"))
    except BackdropError as exc:
        if not lenient:
            raise Hd2dSettingsError(str(exc)) from exc
        backdrop, backdrop_error = None, str(exc)  # (off, the reason kept; the rest of the room stands)
    body_scale, body_scale_error = 1.0, None
    try:
        body_scale = _number(raw, "body_scale", "settings.hd2d", 1.0, *BODY_SCALE_RANGE)
    except Hd2dSettingsError as exc:
        if not lenient:
            raise
        body_scale_error = str(exc)  # (1, the reason kept: never a 2D room for it)
    return Hd2dSettings(tuple(structures), ground, camera, (float(sun[0]), float(sun[1]), float(sun[2])),
                        _number(raw, "ambient", "settings.hd2d", 0.55, 0.0, 1.0), sun_color,
                        _number(sun_block, "intensity", "settings.hd2d.sun", 1.0, 0.0, 10.0), shadows=shadows,
                        shadow_resolution=int(resolution), sky=sky, water_reflections=reflections,
                        terrain_error=terrain_error, scatter=scatter, scatter_error=scatter_error, motion=motion,
                        motion_error=motion_error, rivers=rivers, rivers_error=rivers_error,
                        rivers_clamped=tuple(rivers_clamped), depth_of_field=dof,
                        dof_error=dof_error, post=post, post_error=post_error, haze=haze, haze_error=haze_error,
                        bloom=bloom, bloom_error=bloom_error, surface_error=surface_error, backdrop=backdrop,
                        backdrop_error=backdrop_error, body_scale=body_scale, body_scale_error=body_scale_error)


def rgb(value: Any) -> Rgb | None:
    """A colour as Mesh's lights write it ("#rrggbb", "#rrggbbaa" or [r, g, b(, a)] in 0..255) as 0..1 floats."""
    if isinstance(value, str) and value.startswith("#") and len(value) in (7, 9):
        try:
            return (int(value[1:3], 16) / 255, int(value[3:5], 16) / 255, int(value[5:7], 16) / 255)
        except ValueError:
            return None
    if isinstance(value, (list, tuple)) and len(value) >= 3 and all(isinstance(v, (int, float)) for v in value[:3]):
        return (min(max(value[0], 0), 255) / 255, min(max(value[1], 0), 255) / 255, min(max(value[2], 0), 255) / 255)
    return None


# What HD-2D does with each of a scene's ``lights`` (``shadow_allocation``), for Studio and the AI tools to show:
SHADOW_MAP = "shadow_map"  # lit, and casts shadows (one of the room's MAX_SHADOW_LIGHTS shadow maps)
NO_SHADOWS = "no_shadows"  # lit, and set not to cast shadows
OVER_SHADOW_LIMIT = "over_shadow_limit"  # lit, set to cast shadows, but the maps are taken: it shines through walls
OVER_LIGHT_LIMIT = "over_light_limit"  # not lit: the room already has MAX_LIGHTS lamps
LIGHT_OFF = "off"  # turned off
AMBIENT = "ambient"  # the room light's colour, not a lamp
UNUSABLE = "unusable"  # can't be read (no size, or a value that isn't a number): skipped, as the 2D lighting skips it
ROOM_SHADOWS_OFF = "room_shadows_off"  # lit, but the room's shadows are off (settings.hd2d.shadows): through walls

# The 2D room lighting settings an HD-2D room doesn't use (its lamps are always lit; its daylight and ambient light are
# settings.hd2d's; its shadow filter is fixed), and per light, its flicker (HD-2D lamps shine steadily): Studio shows
# them as kept but unused there, the AI tools list them. Only lighting_shadow_softness and lighting_shadow_strength of
# the room's are read (parse_scene_lights).
IGNORED_ROOM_SETTINGS = ("lighting_enabled", "lighting_ambient_color", "lighting_shadows_mode", "lighting_shadow_edge",
                         "lighting_shadow_quality", "lighting_character_shadows")


def _read_scene_lights(lights: Any) -> tuple[list[PointLight], Rgb | None, list[str]]:
    """The lamps HD-2D lights, the ambient colour, and what happens to each entry of ``lights`` (in order)."""
    lamps: list[PointLight] = []
    ambient: Rgb | None = None
    status: list[str] = []
    shadowed = 0
    for cfg in lights if isinstance(lights, list) else []:
        if not isinstance(cfg, dict):
            status.append(UNUSABLE)
            continue
        if cfg.get("enabled", True) is False:
            status.append(LIGHT_OFF)
            continue
        colour = rgb(cfg.get("color_rgba", cfg.get("color", (255, 255, 255)))) or (1.0, 1.0, 1.0)
        if cfg.get("type") == "ambient":
            ambient = colour
            status.append(AMBIENT)
            continue
        try:
            x, y, radius = float(cfg.get("x", 0.0)), float(cfg.get("y", 0.0)), float(cfg.get("radius", 100.0))
            elevation, intensity = float(cfg.get("elevation", LAMP_HEIGHT_PX)), float(cfg.get("intensity", 1.0))
        except (TypeError, ValueError):
            status.append(UNUSABLE)
            continue
        if radius <= 0:
            status.append(UNUSABLE)
            continue
        if len(lamps) >= MAX_LIGHTS:
            status.append(OVER_LIGHT_LIMIT)
            continue
        asks = cfg.get("shadows", True) is not False
        casts = asks and shadowed < MAX_SHADOW_LIGHTS
        shadowed += casts
        lamps.append(PointLight(x, y, elevation, radius, colour, max(0.0, intensity), casts))
        status.append(SHADOW_MAP if casts else OVER_SHADOW_LIMIT if asks else NO_SHADOWS)
    return lamps, ambient, status


def shadow_allocation(lights: Any) -> list[str]:
    """For each entry of a scene's ``lights``, in order, what an HD-2D room does with it (SHADOW_MAP, NO_SHADOWS,
    OVER_SHADOW_LIMIT, OVER_LIGHT_LIMIT, LIGHT_OFF, AMBIENT or UNUSABLE): the same reading ``parse_scene_lights``
    gives the renderer, so what Studio shows is what the room draws."""
    return _read_scene_lights(lights)[2]


def scene_shadow_allocation(scene: Any) -> list[str]:
    """``shadow_allocation`` of a whole scene: with the room's shadows off (``settings.hd2d.shadows`` false: the sun's
    and every lamp's) a light that would have a shadow map, or asks for one, reads ROOM_SHADOWS_OFF."""
    scene = scene if isinstance(scene, dict) else {}
    status = shadow_allocation(scene.get("lights"))
    if room_shadows(scene):
        return status
    return [ROOM_SHADOWS_OFF if s in (SHADOW_MAP, OVER_SHADOW_LIMIT) else s for s in status]


def room_shadows(scene: Any) -> bool:
    """Whether an HD-2D room draws shadows (``settings.hd2d.shadows``, as ``parse_hd2d`` reads it: on unless false)."""
    settings = scene.get("settings") if isinstance(scene, dict) else None
    hd2d = settings.get("hd2d") if isinstance(settings, dict) else None
    return not (isinstance(hd2d, dict) and hd2d.get("shadows", True) is False)


def parse_scene_lights(lights: Any, room: Any) -> dict[str, Any]:
    """The scene's ordinary ``lights`` and the room's shadow settings, as Hd2dSettings fields. Read as leniently
    as the 2D lighting reads them (a light it can't use is skipped, as there), keeping the first MAX_LIGHTS
    enabled lamps and letting the first MAX_SHADOW_LIGHTS that ask for shadows (the 2D default) cast them
    (``shadow_allocation`` says which, per light)."""
    out: dict[str, Any] = {}
    lamps, ambient, _status = _read_scene_lights(lights)
    if ambient is not None:
        out["ambient_color"] = ambient
    out["lights"] = tuple(lamps)
    room = room if isinstance(room, dict) else {}
    softness = room.get("lighting_shadow_softness", "sharp")
    out["shadow_softness"] = softness if softness in ("sharp", "soft", "softer") else "sharp"
    strength = room.get("lighting_shadow_strength", 1.0)
    out["shadow_strength"] = min(max(float(strength), 0.0), 1.0) if isinstance(strength, (int, float)) else 1.0
    return out
