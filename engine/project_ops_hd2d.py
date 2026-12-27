"""The room's ``settings.hd2d`` ops (T3c S3): authoring of everything under an HD-2D room's ``settings.hd2d``, its
structures, rivers and waterfalls, decoration motion, the look (depth of field, post, haze, bloom, backdrop), camera, sun
and shadows, sculpted and painted ground, and scattered decoration. Each op is the document edit around the HD-2D
subsystem's own rule (``engine.hd2d.settings.parse_hd2d`` and the ``engine.hd2d.*`` parsers), checked as the game reads
it.

``engine.project_ops`` is the op namespace (``authoring``, Studio, tools and tests read ``ops.<name>``): it re-exports
every name here as the same object, permanently. This module imports ``engine.project_ops_base``,
``engine.project_ops_environment`` (``water_of``, ``rgb``) and, lazily, the ``engine.hd2d`` modules; never
``engine.project_ops`` (that would put it in its import cycle). Making and growing an HD-2D room stays in
``engine.project_ops``, next to the other room ops. Its runtime counterpart is the ``hd2d`` subsystem.
"""

from __future__ import annotations

import copy
import itertools
import math
import posixpath
from pathlib import Path
from typing import Any

from engine import project_context
from engine.player_identity import is_player_payload
from engine.project_ops_base import (
    _UNSET,
    Doc,
    OpError,
    _checked,
    _number,
    _put_show_when,
    _retired_here,
    entities,
    entity_behaviours,
    find_entity,
    slug,
)
from engine.project_ops_environment import rgb, water_of


# --- rivers (#461, R1) ----------------------------------------------------------------------------
# settings.hd2d.rivers (engine.hd2d.river): each checked whole (its banks sound, its level falling downstream, no two
# rivers crossing) before anything is written; stored as river.to_json writes it, so the same river saves the same.
def rivers(scene: Doc) -> list[Doc]:
    """The room's rivers as stored (``settings.hd2d.rivers``)."""
    hd2d = (scene.get("settings") or {}).get("hd2d") if isinstance(scene.get("settings"), dict) else None
    found = hd2d.get("rivers") if isinstance(hd2d, dict) else None
    return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []


def _with_rivers(scene: Doc, edit: Any, river_id: str | None = None) -> Doc:
    from engine.hd2d.river import RiverError, join, parse_rivers, ponds_of, to_json  # noqa: PLC0415
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    out = copy.deepcopy(scene)
    settings: Doc = out["settings"] if isinstance(out.get("settings"), dict) else {}
    hd2d = settings.get("hd2d")
    if not isinstance(hd2d, dict):
        raise OpError("Rivers belong to HD-2D rooms; this room isn't HD-2D.")
    raw = edit(rivers(out))
    w, h = settings.get("world_width"), settings.get("world_height")
    size = (float(w), float(h)) if isinstance(w, (int, float)) and isinstance(h, (int, float)) else None
    try:  # checked as the room loads them: against its ground (nothing else of it is read again here)
        found = parse_hd2d({**{k: v for k, v in hd2d.items() if k == "ground"}, "rivers": raw},
                           map_size_px=size, lenient=True)
        if found.rivers_clamped:  # (a number over its limit: play plays it at the limit; an edit refuses it)
            parse_rivers(raw)
    except (Hd2dSettingsError, RiverError) as err:
        raise OpError(str(err)) from err
    if found.rivers_error:
        raise OpError(found.rivers_error)
    parsed = found.rivers
    edited = next((r for r in parsed if r.id == river_id), None)
    if edited is not None and edited.mouth == "auto":  # (R4: the river edited only; others' joins are their own)
        try:
            join(edited, ponds_of(entities(out)))
        except RiverError as err:
            raise OpError(str(err)) from err
    if parsed:
        hd2d["rivers"] = [to_json(r) for r in parsed]
    else:
        hd2d.pop("rivers", None)  # none: no key, as older rooms have
    return _checked(scene, out)


_RIVER_LOOK = ("flow", "colour", "deep_colour", "opacity", "depth", "waves", "reflection", "rain_ripples", "mouth",
               "ends", "passable", "wade_depth", "falls")


def add_river(scene: Doc, river_id: str, points: Any, *, flow: Any = _UNSET, colour: Any = _UNSET,
              deep_colour: Any = _UNSET, opacity: Any = _UNSET, depth: Any = _UNSET, waves: Any = _UNSET,
              reflection: Any = _UNSET, rain_ripples: Any = _UNSET, mouth: Any = _UNSET,
              ends: Any = _UNSET, passable: Any = _UNSET, wade_depth: Any = _UNSET, falls: Any = _UNSET) -> Doc:
    """Add a river to this HD-2D room: ``points`` ``[[x, y, width, level], ...]`` px, upstream to downstream (2-64;
    ``level`` its surface, as an object's elevation, never rising downstream; width 16-512 px). Its course curves
    smoothly through every point; it flows at ``flow`` m/s (0-8, default 1; 0: still). Its look: ``colour`` and
    ``deep_colour`` ("#rrggbb"), ``opacity``, ``depth``, ``waves``, ``reflection`` (0-1) and ``rain_ripples``, as a
    pond's. ``mouth`` (R4): "auto", it flows into the pond (a WaterSurface object) its last point lies in, one
    water surface there; refused, saying what to change, unless its end lies wholly in the pond, it crosses the
    pond's shore once, and where it enters its level is within 5 cm of the pond's (nothing is moved to fit); "none"
    (the default) a free end. ``ends``: which free ends finish in a half circle, its carved bed in a bowl to match:
    "round" (both), "round_source" (where it rises), "round_end" (its last point, if it flows into no pond), or
    "square" (the default, as rivers before R4; right for an end running off the room's edge). Refused, naming where, if its banks would
    fold, cross or touch, it would run uphill, or it would meet another river. It is drawn where its level lies
    above the ground: sculpt its bed first (it doesn't carve one). ``passable`` (R4B: how characters may go into its
    water, whatever it looks like or how deep its bed is carved): "auto" (waded up to half a metre deep, times the
    room's ``body_scale``; the default, as before), "wade" (waded up to ``wade_depth`` m, 0.1-1.5) or "block" (not entered at all; a bridge's
    deck over it stays dry). ``falls`` (M17-W1): its waterfalls, ``[{"from": i, "foam": 0-1, "spray": 0-1}]``, as
    ``set_waterfall`` makes them."""
    look = {k: v for k, v in zip(_RIVER_LOOK, (flow, colour, deep_colour, opacity, depth, waves, reflection,
                                               rain_ripples, mouth, ends, passable, wade_depth, falls))
            if v is not _UNSET}

    def edit(found: list[Doc]) -> list[Doc]:
        if any(r.get("id") == river_id for r in found):
            raise OpError(f"This room already has a river '{river_id}'.")
        if str(river_id) in _retired_here("river"):  # (#462 R3)
            raise OpError(f"This room had a river '{river_id}' earlier in this session (it was removed), so a new one "
                          "can't take its id: a change meant for the old one would land on it. Choose another id.")
        return [*found, {"id": river_id, "points": points, **look}]

    return _with_rivers(scene, edit, river_id)


def unique_river_id(scene: Doc) -> str:
    """A new river's id, as Studio's river tool names them: "river", "river-2", "river-3"...: the first no river here
    has, nor had this session (#462 R3)."""
    taken = {r.get("id") for r in rivers(scene)} | _retired_here("river")
    names = itertools.chain(("river",), (f"river-{n}" for n in itertools.count(2)))  # (one at a time)
    return next(rid for rid in names if rid not in taken)


def set_river(scene: Doc, river_id: str, *, points: Any = _UNSET, flow: Any = _UNSET, colour: Any = _UNSET,
              deep_colour: Any = _UNSET, opacity: Any = _UNSET, depth: Any = _UNSET, waves: Any = _UNSET,
              reflection: Any = _UNSET, rain_ripples: Any = _UNSET, mouth: Any = _UNSET, ends: Any = _UNSET,
              passable: Any = _UNSET, wade_depth: Any = _UNSET, falls: Any = _UNSET) -> Doc:
    """Change a river of this room: its ``points`` (all of them, as ``add_river`` takes them), its look, its
    ``mouth``, its ``ends`` or how characters may go into it (``passable``: "auto", "wade" up to ``wade_depth`` m,
    or "block", as ``add_river`` describes); what isn't given stays. Checked as ``add_river`` checks a new one (a river flowing into
    a pond: its join, whatever changed). A river with waterfalls (``falls``, M17-W1) given a different number of
    points must be given its ``falls`` too (they name points by their place in the list)."""
    given = {k: v for k, v in zip(("points", *_RIVER_LOOK), (points, flow, colour, deep_colour, opacity, depth, waves,
                                                              reflection, rain_ripples, mouth, ends, passable,
                                                              wade_depth, falls)) if v is not _UNSET}

    def edit(found: list[Doc]) -> list[Doc]:
        river = next((r for r in found if r.get("id") == river_id), None)
        if river is None:
            raise OpError(f"This room has no river '{river_id}'.")
        if (river.get("falls") and "falls" not in given and isinstance(points, list)
                and len(points) != len(river.get("points") or [])):
            starts = ", ".join(str(f.get("from")) for f in river["falls"] if isinstance(f, dict))
            raise OpError(f"River '{river_id}' has waterfalls (from points {starts}, counted from 0): giving it "
                          f"{len(points)} points instead of {len(river.get('points') or [])}, give its falls too, "
                          "saying where each now starts")
        return [{**r, **given} if r is river else r for r in found]

    return _with_rivers(scene, edit, river_id)


def carve_river_bed(scene: Doc, river_id: str, depths: Any = None) -> Doc:
    """Carve a river's bed into this HD-2D room's ground (#461 R3), so its water lies in a channel instead of on
    the ground: under the water the ground goes down to the river's level less its depth (deepest in the middle,
    rising to meet the water at its edge), and a bank climbs from the water's edge at a walkable slope (31 degrees)
    until it meets the ground (up to 12 m out). Where its water stands above the ground beside it (as Studio draws
    a new river: over the ground clicked), the water is first lowered to just under that ground (5 cm; its level
    still falling downstream), so it lies in its bed. ``depths``: the bed's depth at each control point (m, one a point;
    linear between them: a shallow point is a ford); if not given, a quarter of the river's width there (0.2 to
    1.2 m). Water deeper than half a metre (times the room's ``body_scale``) can't be waded. The ground only ever goes down: carving again changes
    nothing, other sculpting is kept wherever it is already lower, and nothing else moves (structures, objects and
    scatter keep their places: ``terrain_anchoring`` and ``clear_scatter_in_rivers``). One edit: one undo step."""
    from engine.hd2d.river import RiverError, bed_depths, carve, join, ponds_of, sunk, to_json  # noqa: PLC0415
    from engine.hd2d.terrain import Terrain  # noqa: PLC0415

    river = next((r for r in _parsed_rivers(scene, strict=True) if r.id == river_id), None)
    if river is None:
        raise OpError(f"This room has no river '{river_id}'.")
    try:
        wanted = bed_depths(river, depths)
    except RiverError as err:
        raise OpError(str(err)) from err
    out = copy.deepcopy(scene)  # (as sculpting does: the whole room, its scatter too)
    hd2d = _hd2d_block(out)
    ground = _parsed_ground(out)
    terrain = Terrain.from_ground(ground)
    ponds = ponds_of(entities(out))
    lowered = sunk(terrain, river, ponds, _parsed_rivers(out))
    if lowered is not river:  # its water stood over the ground beside it: lowered into the bed (the same edit)
        hd2d["rivers"] = [to_json(lowered) if r.get("id") == river_id else r for r in rivers(out)]
    try:  # R4: flowing into a pond, its bed runs on into it (no bowl at that end)
        mouth = join(lowered, ponds) if lowered.mouth == "auto" else None
    except RiverError as err:
        raise OpError(f"{err} (so its bed isn't carved yet)") from err
    if not carve(terrain, lowered, wanted, mouth) and lowered is river:
        raise OpError(f"River '{river_id}''s bed is already carved: the ground under it is as low as asked, or lower.")
    raw = hd2d["ground"]
    if not isinstance(raw, dict):
        raw = hd2d["ground"] = {}
    raw["terrain"] = terrain.settings(raw.get("terrain"))  # (only the stored chunks it changed are encoded again)
    return _checked(scene, _checked_structures(out)) if lowered is not river else _checked_structures(out)


def clear_scatter_in_rivers(scene: Doc, river_id: Any = None) -> Doc:
    """Take away the scattered decoration (grass, flowers, bushes, rocks, ...) standing in a river's water (#461
    R3): what a scatter stroke wouldn't put there now (``engine.hd2d.scatter.submerged``: reeds may stand in its
    shallows). ``river_id``: that river's water only, else every river's. Objects, characters and structures are
    never touched, nor scatter anywhere else. One edit: one undo step."""
    from engine.hd2d.river import RiverIndex  # noqa: PLC0415
    from engine.hd2d.scatter import ASSETS, ScatterError, parse_scatter, stored, submerged  # noqa: PLC0415
    from engine.hd2d.terrain import Terrain  # noqa: PLC0415

    chosen = [r for r in _parsed_rivers(scene, strict=True) if river_id is None or r.id == river_id]
    if not chosen:
        raise OpError(f"This room has no river '{river_id}'." if river_id is not None else "This room has no rivers.")
    hd2d = _hd2d_block(scene)
    try:
        instances = parse_scatter(hd2d.get("scatter") or {})
    except ScatterError as err:
        raise OpError(str(err)) from err
    ground = _parsed_ground(scene)
    terrain = Terrain.from_ground(ground) if ground.terrain is not None else None
    from engine.hd2d.river import ponds_of  # noqa: PLC0415

    water = RiverIndex(tuple(chosen), ponds_of(entities(scene)))
    kept: dict[str, list[tuple[int, int, int, int]]] = {}
    removed = 0
    for name, rows in instances.items():
        asset = ASSETS[name]
        for row in rows:
            x, y = row[0], row[1]
            level = water.level_at(x / PX_PER_M, y / PX_PER_M)
            height = (terrain.height(x, y) if terrain is not None else float(ground.elevation)) if level else None
            if level is not None and height is not None and submerged(asset, height, level[0] * PX_PER_M):
                removed += 1
            else:
                kept.setdefault(name, []).append(row)
    if not removed:
        raise OpError("Nothing scattered stands in " + (f"river '{river_id}''s" if river_id else "the rivers'")
                      + " water.")
    return set_scatter(scene, stored(kept))


def remove_river(scene: Doc, river_id: str) -> Doc:
    """Remove a river from this room."""
    def edit(found: list[Doc]) -> list[Doc]:
        if not any(r.get("id") == river_id for r in found):
            raise OpError(f"This room has no river '{river_id}'.")
        return [r for r in found if r.get("id") != river_id]

    return _with_rivers(scene, edit)


# --- waterfalls (M17-W1) ----------------------------------------------------------------------------
# A river's ``falls`` (engine.hd2d.river): the stretch from a control point (its lip) to the next (its foot) falls,
# the two points' water levels the water above and below it. Checked with the river, whole, before anything is written.
def set_waterfall(scene: Doc, river_id: str, point: int, *, foam: Any = _UNSET, spray: Any = _UNSET) -> Doc:
    """Make the stretch of a river from control point ``point`` (counted from 0, as its ``points`` list is) to the
    next one a waterfall, or change that waterfall's ``foam`` (the whitewater where it lands, 0-1, default 0.6) and
    ``spray`` (0-1, default 0.4; 0: none). The two points' water levels are the water above and below it: they must
    already drop at least 0.5 m, and at least half as far as the stretch runs; the river needs a point before the lip
    and one after the foot, and no other waterfall next to it. Refused, saying what to change, otherwise: nothing is
    relevelled, moved or carved to make it fit (sculpt the ledge, or carve the river's bed, separately)."""
    if not isinstance(point, int) or isinstance(point, bool):
        raise OpError(f"A waterfall starts at a control point's number, counted from 0 (got {point!r}).")
    change = {k: v for k, v in (("foam", foam), ("spray", spray)) if v is not _UNSET}

    def edit(found: list[Doc]) -> list[Doc]:
        river = next((r for r in found if r.get("id") == river_id), None)
        if river is None:
            raise OpError(f"This room has no river '{river_id}'.")
        falls = [dict(f) for f in river.get("falls") or [] if isinstance(f, dict)]
        same = next((f for f in falls if f.get("from") == point), None)
        if same is not None:
            same.update(change)
        else:
            falls.append({"from": point, **change})
        falls.sort(key=_fall_start)
        return [{**r, "falls": falls} if r is river else r for r in found]

    return _with_rivers(scene, edit, river_id)


def _fall_start(fall: Doc) -> int:
    start = fall.get("from")
    return start if isinstance(start, int) else -1


def remove_waterfall(scene: Doc, river_id: str, point: int) -> Doc:
    """Make a river's waterfall from control point ``point`` (counted from 0) an ordinary stretch again: its water
    slopes from one point's level to the next's, as any stretch does."""
    def edit(found: list[Doc]) -> list[Doc]:
        river = next((r for r in found if r.get("id") == river_id), None)
        if river is None:
            raise OpError(f"This room has no river '{river_id}'.")
        falls = [f for f in river.get("falls") or [] if not (isinstance(f, dict) and f.get("from") == point)]
        if len(falls) == len(river.get("falls") or []):
            raise OpError(f"River '{river_id}' has no waterfall from point {point}.")
        out = {k: v for k, v in river.items() if k != "falls"}
        return [({**out, "falls": falls} if falls else out) if r is river else r for r in found]

    return _with_rivers(scene, edit, river_id)


# --- HD-2D structures (Milestone 16 Stage 5A) ---------------------------------------------------
# An HD-2D room's structures are ``settings.hd2d.structures``: placed GLB models with stable ids, in Mesh pixels
# (32 px = 1 m). These ops are the one way Mesh Studio and AI tools change them; each result is validated as the
# runtime will read it (engine.hd2d.settings.parse_hd2d). Whether the model file exists and is a usable GLB is
# checked where the project's files are known (Mesh Studio, engine.authoring), not here.


def structures(scene: Doc) -> list[Doc]:
    """The room's placed structures (empty for a room that isn't HD-2D)."""
    hd2d = (scene.get("settings") or {}).get("hd2d")
    items = hd2d.get("structures") if isinstance(hd2d, dict) else None
    return items if isinstance(items, list) else []


# --- the room's decoration's motion (Milestone 20E; the room's wind: engine.project_ops_environment) -----------

def set_motion(scene: Doc, enabled: Any = _UNSET, sway: Any = _UNSET, wind: Any = _UNSET, speed: Any = _UNSET,
               assets: Any = _UNSET) -> Doc:
    """How this HD-2D room's scattered decoration moves (``settings.hd2d.motion``; engine.hd2d.motion): only what
    is given changes. ``enabled`` (animation on or off), ``sway`` (0-2: how far plants bend), ``wind`` (0-2: how
    much the room's wind moves them), ``speed`` (0.25-3: how fast they flutter and frames turn), ``assets``
    ({asset id: {"enabled", "sway" 0-3, "fps" 1-30, "loop" "loop"|"pingpong", "phase" 0-1}}, replacing the
    room's per-asset settings; {} clears them). Off with nothing else set: the key is removed (as older rooms)."""
    from engine.hd2d.motion import MotionError, parse_motion  # noqa: PLC0415

    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no decoration to move.")
    hd2d = _hd2d_block(out)
    raw = dict(hd2d["motion"]) if isinstance(hd2d.get("motion"), dict) else {"enabled": False}
    try:  # (a block that can't be read: start afresh from what is given, so it can be repaired)
        parse_motion(raw)
    except MotionError:
        raw = {"enabled": False}
    for key, value in (("enabled", enabled), ("sway", sway), ("wind", wind), ("speed", speed), ("assets", assets)):
        if value is not _UNSET:
            raw[key] = copy.deepcopy(value)
    try:
        motion = parse_motion(raw)
    except MotionError as exc:
        raise OpError(str(exc)) from exc
    if not raw.get("assets"):
        raw.pop("assets", None)
    if motion.enabled:
        raw.pop("enabled", None)  # (on is what a motion block means)
    if not motion.enabled and set(raw) <= {"enabled"}:
        hd2d.pop("motion", None)
    else:
        hd2d["motion"] = raw
    return _checked(scene, out)


def depth_of_field_of(scene: Doc) -> Doc:
    """The room's depth of field as Studio shows it (engine.hd2d.dof): ``enabled``, ``focus_range``,
    ``near_falloff``, ``far_falloff``, ``max_blur``, ``strength``, plus ``error`` (why a block that can't be read is
    set aside: off) and ``indoor`` (a steep, close camera, like the indoor preset's, or a room out of the weather: little
    depth to blur)."""
    from engine.hd2d.dof import FIELDS, OFF, DofError, parse_dof  # noqa: PLC0415

    hd2d = (scene.get("settings") or {}).get("hd2d")
    error = None
    try:
        dof = parse_dof(hd2d.get("depth_of_field") if isinstance(hd2d, dict) else None)
    except DofError as exc:
        dof, error = OFF, str(exc)
    camera = hd2d.get("camera") if isinstance(hd2d, dict) else None
    pitch = camera.get("pitch") if isinstance(camera, dict) else None
    indoor = (isinstance(pitch, (int, float)) and not isinstance(pitch, bool) and pitch >= INDOOR_PITCH) \
        or (scene.get("settings") or {}).get("weather_exposure") == "indoor"
    return {"enabled": dof.enabled, **{k: getattr(dof, k) for k in FIELDS}, "error": error, "indoor": indoor}


INDOOR_PITCH = 50.0  # degrees: a camera this steep (the indoor preset's 55) sees only a few metres of depth


def set_depth_of_field(scene: Doc, enabled: Any = _UNSET, focus_range: Any = _UNSET, near_falloff: Any = _UNSET,
                       far_falloff: Any = _UNSET, max_blur: Any = _UNSET, strength: Any = _UNSET,
                       preset: Any = _UNSET) -> Doc:
    """This HD-2D room's depth of field (``settings.hd2d.depth_of_field``; engine.hd2d.dof): what the camera
    follows stays sharp, nearer and farther things soften with their distance from it. Only what is given changes.
    ``preset`` "subtle" (the conservative look for outdoor rooms; every value reset to it), ``enabled`` (on or off;
    turning it on keeps the room's own values, Subtle's if it has none), ``focus_range`` (0.5-20 m: kept fully sharp
    in front of and behind the focus), ``near_falloff`` (1-60 m) and ``far_falloff`` (1-120 m: how far it takes to
    reach the most blur), ``max_blur`` (0.5-4: px of a 720-line picture, scaled with the window), ``strength``
    (0-1). Off with Subtle's values: the key is removed (as older rooms). Off by default in every room."""
    from engine.hd2d.dof import OFF, SUBTLE, DofError, parse_dof, stored, with_changes  # noqa: PLC0415

    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no camera depth to blur.")
    hd2d = _hd2d_block(out)
    try:  # (a block that can't be read: start afresh, so it can be repaired)
        now = parse_dof(hd2d.get("depth_of_field"))
    except DofError:
        now = OFF
    if preset is not _UNSET:
        if preset != "subtle":
            raise OpError(f"Depth of field preset must be \"subtle\" (got {preset!r}).")
        now = SUBTLE  # (on, every value Subtle's; what else is given still applies)
    change = {k: copy.deepcopy(v) for k, v in (("enabled", enabled), ("focus_range", focus_range),
                                                ("near_falloff", near_falloff), ("far_falloff", far_falloff),
                                                ("max_blur", max_blur), ("strength", strength)) if v is not _UNSET}
    try:
        dof = with_changes(now, **change)
    except DofError as exc:
        raise OpError(str(exc)) from exc
    saved = stored(dof)
    if saved is None:
        hd2d.pop("depth_of_field", None)
    else:
        hd2d["depth_of_field"] = saved
    return _checked(scene, out)


def post_of(scene: Doc) -> Doc:
    """The room's colour grade and vignette as Studio shows them (engine.hd2d.post): ``preset`` (None: off),
    ``strength``, ``vignette`` (the room's own or its preset's), ``vignette_default`` (the preset's), plus ``error``
    (why a block that can't be read is set aside: off)."""
    from engine.hd2d.post import PRESETS, STRENGTH, PostError, parse_post  # noqa: PLC0415

    hd2d = (scene.get("settings") or {}).get("hd2d")
    error = None
    try:
        post = parse_post(hd2d.get("post") if isinstance(hd2d, dict) else None)
    except PostError as exc:
        post, error = None, str(exc)
    if post is None:
        return {"preset": None, "strength": STRENGTH[0], "vignette": 0.0, "vignette_default": 0.0, "error": error}
    return {"preset": post.preset, "label": PRESETS[post.preset].label, "strength": post.strength,
            "vignette": post.vignette_amount, "vignette_default": post.grade.vignette, "error": None}


def set_hd2d_post(scene: Doc, preset: Any = _UNSET, strength: Any = _UNSET, vignette: Any = _UNSET) -> Doc:
    """This HD-2D room's colour grade and vignette (``settings.hd2d.post``; engine.hd2d.post), drawn in the game and
    in Studio's view; off in every room until chosen, and never changed by the sun. ``preset``: "natural" (gentle,
    daylight), "golden_hour" (warmer highlights, cooler shadows), "moonlight" (cooler, lamp glass kept warm, no added
    contrast), "interior_warm" (a gentle warmth for enclosed rooms), or "off" (the original picture: the block
    removed). Choosing a preset resets the strength and vignette to its own. ``strength`` (0-1): the whole treatment,
    scaled (0: the original picture). ``vignette`` (0-0.5, or None for the preset's own): how much the corners
    darken at full strength. Only what is given changes."""
    from engine.hd2d.post import PRESETS, PostError, parse_post, stored  # noqa: PLC0415

    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no picture to grade.")
    hd2d = _hd2d_block(out)
    try:  # (a block that can't be read: start afresh, so it can be repaired)
        now = parse_post(hd2d.get("post"))
    except PostError:
        now = None
    if preset == "off":
        if strength is not _UNSET or vignette is not _UNSET:
            raise OpError("The picture treatment is off: there is no strength or vignette to set.")
        hd2d.pop("post", None)
        return _checked(scene, out)
    raw: dict[str, Any]
    if preset is not _UNSET:
        if not isinstance(preset, str) or preset not in PRESETS:
            raise OpError(f"Picture preset must be one of off, {', '.join(PRESETS)} (got {preset!r}).")
        raw = {"preset": preset}
    elif now is None:
        raise OpError("This room's picture treatment is off: choose a preset first (natural, golden_hour, moonlight "
                      "or interior_warm).")
    else:
        raw = stored(now) or {}
    if strength is not _UNSET:
        raw["strength"] = copy.deepcopy(strength)
    if vignette is not _UNSET:
        if vignette is None:
            raw.pop("vignette", None)
        else:
            raw["vignette"] = copy.deepcopy(vignette)
    try:
        post = parse_post(raw)
    except PostError as exc:
        raise OpError(str(exc)) from exc
    hd2d["post"] = stored(post)
    return _checked(scene, out)


def haze_of(scene: Doc) -> Doc:
    """The room's atmospheric depth as Studio shows it (engine.hd2d.haze): ``preset`` (None: off), ``label``,
    ``strength``, ``color`` ("#rrggbb"), ``start`` and ``falloff`` (the room's own or its preset's), plus ``error``
    (why a block that can't be read is set aside: off)."""
    from engine.hd2d.haze import HazeError, hex_color, parse_haze  # noqa: PLC0415

    hd2d = (scene.get("settings") or {}).get("hd2d")
    error = None
    try:
        haze = parse_haze(hd2d.get("haze") if isinstance(hd2d, dict) else None)
    except HazeError as exc:
        haze, error = None, str(exc)
    if haze is None:
        return {"preset": None, "error": error}
    v = haze.values
    return {"preset": haze.preset, "label": v.label, "strength": v.strength, "color": hex_color(v.color),
            "start": v.start, "falloff": v.falloff, "error": None}


def set_hd2d_haze(scene: Doc, preset: Any = _UNSET, strength: Any = _UNSET, color: Any = _UNSET, start: Any = _UNSET,
                  falloff: Any = _UNSET) -> Doc:
    """This HD-2D room's atmospheric depth (``settings.hd2d.haze``; engine.hd2d.haze): distant scenery fades toward a
    haze colour with its distance from the camera (from the depth it was drawn with, never its height on screen),
    in the game and in Studio's view; off in every room until chosen. ``preset``: "daytime" (subtle, cool), "evening"
    (a little stronger, warm), or "off" (the original picture: the block removed). Choosing a preset resets every
    value to its own. ``strength`` (0-0.5): how far the most distant things move toward the haze colour (0: the
    original picture). ``color`` ("#rrggbb", or None for the preset's): the haze in full daylight; it is lit by the
    room's own sun and ambient light, so it dims at night and warms with an evening sun. ``start`` (m, 0-40): how far
    beyond the camera's focus (the player, in play) it begins; in play never within the player's own depth.
    ``falloff`` (m, 1-80): how far beyond the start it takes to reach its full strength. Only what is given changes."""
    from engine.hd2d.haze import PRESETS, HazeError, parse_haze, stored  # noqa: PLC0415

    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no depth to haze.")
    hd2d = _hd2d_block(out)
    try:  # (a block that can't be read: start afresh, so it can be repaired)
        now = parse_haze(hd2d.get("haze"))
    except HazeError:
        now = None
    given = {k: v for k, v in (("strength", strength), ("color", color), ("start", start), ("falloff", falloff))
             if v is not _UNSET}
    if preset == "off":
        if given:
            raise OpError("The haze is off: there is nothing to set.")
        hd2d.pop("haze", None)
        return _checked(scene, out)
    raw: dict[str, Any]
    if preset is not _UNSET:
        if not isinstance(preset, str) or preset not in PRESETS:
            raise OpError(f"Haze preset must be one of off, {', '.join(PRESETS)} (got {preset!r}).")
        raw = {"preset": preset}
    elif now is None:
        raise OpError("This room's haze is off: choose a preset first (daytime or evening).")
    else:
        raw = stored(now) or {}
    for key, value in given.items():
        if value is None:
            raw.pop(key, None)
        else:
            raw[key] = copy.deepcopy(value)
    try:
        haze = parse_haze(raw)
    except HazeError as exc:
        raise OpError(str(exc)) from exc
    hd2d["haze"] = stored(haze)
    return _checked(scene, out)


def bloom_of(scene: Doc) -> Doc:
    """The room's bloom as Studio shows it (engine.hd2d.bloom): ``preset`` (None: off), ``label``, ``strength``,
    ``threshold`` and ``spread`` (the room's own or its preset's), plus ``error`` (why a block that can't be read is set
    aside: off)."""
    from engine.hd2d.bloom import BloomError, parse_bloom  # noqa: PLC0415

    hd2d = (scene.get("settings") or {}).get("hd2d")
    error = None
    try:
        bloom = parse_bloom(hd2d.get("bloom") if isinstance(hd2d, dict) else None)
    except BloomError as exc:
        bloom, error = None, str(exc)
    if bloom is None:
        return {"preset": None, "error": error}
    v = bloom.values
    return {"preset": bloom.preset, "label": v.label, "strength": v.strength, "threshold": v.threshold,
            "spread": v.spread, "error": None}


def set_hd2d_bloom(scene: Doc, preset: Any = _UNSET, strength: Any = _UNSET, threshold: Any = _UNSET,
                   spread: Any = _UNSET) -> Doc:
    """This HD-2D room's bloom (``settings.hd2d.bloom``; engine.hd2d.bloom): a soft glow around what emits light
    (lamp heads, glowing materials, campfire flames and embers, torches, glowing plants), never around what is merely
    bright (a white wall, the sky, sunlit grass) and never around the HUD or Studio's lines; in the game and in
    Studio's view; off in every room until chosen. ``preset``: "subtle" (a gentle glow from the brighter emitters),
    "warm" (a stronger, wider glow for lamp-lit evenings and nights), or "off" (the original picture: the block
    removed). Choosing a preset resets every value to its own. ``strength`` (0-3): how much glow is added (0: the
    original picture). ``threshold`` (0-1, linear light): how bright an emitter must be to glow (a soft knee, no hard
    edge). ``spread`` (0-1): how far the glow reaches (0: tight, 1: wide and faint). Only what is given changes."""
    from engine.hd2d.bloom import PRESETS, BloomError, parse_bloom, stored  # noqa: PLC0415

    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no bloom.")
    hd2d = _hd2d_block(out)
    try:  # (a block that can't be read: start afresh, so it can be repaired)
        now = parse_bloom(hd2d.get("bloom"))
    except BloomError:
        now = None
    given = {k: v for k, v in (("strength", strength), ("threshold", threshold), ("spread", spread)) if v is not _UNSET}
    if preset == "off":
        if given:
            raise OpError("Bloom is off: there is nothing to set.")
        hd2d.pop("bloom", None)
        return _checked(scene, out)
    raw: dict[str, Any]
    if preset is not _UNSET:
        if not isinstance(preset, str) or preset not in PRESETS:
            raise OpError(f"Bloom preset must be one of off, {', '.join(PRESETS)} (got {preset!r}).")
        raw = {"preset": preset}
    elif now is None:
        raise OpError("This room's bloom is off: choose a preset first (subtle or warm).")
    else:
        raw = stored(now) or {}
    for key, value in given.items():
        if value is None:
            raw.pop(key, None)
        else:
            raw[key] = copy.deepcopy(value)
    try:
        bloom = parse_bloom(raw)
    except BloomError as exc:
        raise OpError(str(exc)) from exc
    hd2d["bloom"] = stored(bloom)
    return _checked(scene, out)


def set_hd2d_backdrop(scene: Doc, image: Any = _UNSET, span: Any = _UNSET, horizon: Any = _UNSET,
                      tint: Any = _UNSET) -> Doc:
    """This HD-2D room's distant backdrop (``settings.hd2d.backdrop``; engine.hd2d.backdrop): a panorama picture drawn
    behind everything, in place of the sky colour, in the game and in Studio's view; as if infinitely far, fixed to the
    world: turning the camera scrolls it, tilting it moves it up or down; off in every room until chosen. By default a
    16:9 picture fills the game's screen: its width spans the game camera's view and its middle row sits at the
    view's centre. ``image``: a picture in the project (its middle faces north, where the game's camera looks; about as
    many pixels wide as the game's screen for one picture pixel per screen pixel), or None (off: the block removed).
    ``span`` (degrees, more than 0, at most 360): how far round the camera its width reaches (it repeats every span);
    default the game camera's view across. ``horizon`` (a row: 0 its top, 1 its bottom, beyond either allowed): the row
    put on the world's horizon instead, for a picture with a horizon of its own (a reveal shot). ``tint`` ("#rrggbb",
    default white): multiplies its colours. None for any of these: its default. Only what is given changes."""
    from engine.hd2d.backdrop import BackdropError, parse_backdrop, stored  # noqa: PLC0415

    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no backdrop.")
    hd2d = _hd2d_block(out)
    try:  # (a block that can't be read: start afresh, so it can be repaired)
        now = parse_backdrop(hd2d.get("backdrop"))
    except BackdropError:
        now = None
    given = {k: v for k, v in (("span", span), ("horizon", horizon), ("tint", tint)) if v is not _UNSET}
    if image is None:
        if given:
            raise OpError("The backdrop is off: there is nothing to set.")
        hd2d.pop("backdrop", None)
        return _checked(scene, out)
    if image is _UNSET and now is None:
        raise OpError("This room has no backdrop: choose its image first.")
    raw: dict[str, Any] = stored(now) or {}
    if image is not _UNSET:
        raw["image"] = image
    for key, value in given.items():
        if value is None:
            raw.pop(key, None)
        else:
            raw[key] = copy.deepcopy(value)
    try:
        backdrop = parse_backdrop(raw)
    except BackdropError as exc:
        raise OpError(str(exc)) from exc
    hd2d["backdrop"] = stored(backdrop)
    return _checked(scene, out)


def find_structure(scene: Doc, structure_id: str) -> Doc | None:
    return next((s for s in structures(scene) if isinstance(s, dict) and s.get("id") == structure_id), None)


# --- an HD-2D room's camera, sun and sky, and its structures (Milestone 22A; making and growing the room: engine.project_ops) ---

CAMERA_PRESETS: dict[str, Doc] = {  # what the game's camera shows (view: m of the world top to bottom at the player)
    "outdoor": {"view": 11.25, "pitch": 30.0, "fov": 12.0, "height": 0.8},  # the HD-2D template's village
    "indoor": {"view": 7.5, "pitch": 55.0, "fov": 12.0, "height": 0.8},  # ... and its cottage
    "close": {"view": 7.5, "pitch": 35.0, "fov": 12.0, "height": 0.8},
    "wide": {"view": 18.0, "pitch": 40.0, "fov": 12.0, "height": 0.8},
}
SUN_PRESETS: dict[str, Doc] = {  # azimuth: the compass bearing the sun is in (0 north, 90 east); elevation: degrees up
    "morning": {"azimuth": 110.0, "elevation": 20.0, "color": "#ffd9a8", "intensity": 0.9, "ambient": 0.45,
                "sky": "#9fb8d8"},
    "noon": {"azimuth": 219.3, "elevation": 44.6, "color": "#fff0d8", "intensity": 1.0, "ambient": 0.45,
             "sky": "#76a0d6"},  # Mesh's default sun: high in the south-west
    "evening": {"azimuth": 250.0, "elevation": 12.0, "color": "#ffb070", "intensity": 0.85, "ambient": 0.38,
                "sky": "#d8906a"},
    "overcast": {"azimuth": 200.0, "elevation": 55.0, "color": "#dfe4ea", "intensity": 0.45, "ambient": 0.7,
                 "sky": "#9aa3ad"},
    "night": {"azimuth": 160.0, "elevation": 35.0, "color": "#8fa6e0", "intensity": 0.25, "ambient": 0.22,
              "sky": "#141a2e"},
}


def hd2d_camera_of(scene: Doc) -> Doc:
    """The room's gameplay camera as Studio shows it: ``view`` (m of the world top to bottom at the player), ``pitch``
    and ``fov`` (degrees), ``height`` (m above the player's feet), ``bounded`` (it never shows past the room),
    ``ortho`` (flat, no perspective) and ``view_scale`` (what a bigger window shows: "fixed" or "window")."""
    from engine.hd2d.settings import Hd2dSettingsError, load_hd2d  # noqa: PLC0415

    try:
        c = load_hd2d((scene.get("settings") or {}).get("hd2d")).camera
    except Hd2dSettingsError:
        from engine.hd2d.settings import CameraSettings  # noqa: PLC0415

        c = CameraSettings()
    view = 2 * c.distance * math.tan(math.radians(c.fov / 2))
    return {"view": round(view, 2), "pitch": c.pitch, "fov": c.fov, "height": c.height, "bounded": c.bounds is not None,
            "ortho": c.ortho, "distance": c.distance, "view_scale": c.view_scale}


def set_hd2d_camera(scene: Doc, *, preset: Any = _UNSET, view: Any = _UNSET, pitch: Any = _UNSET, fov: Any = _UNSET,
                    height: Any = _UNSET, bounded: Any = _UNSET, ortho: Any = _UNSET, view_scale: Any = _UNSET) -> Doc:
    """The room's gameplay camera (``settings.hd2d.camera``): a ``preset`` ("outdoor", "indoor", "close", "wide"),
    then only what is given: ``view`` (m of the world top to bottom at the player, 2-200: its distance follows from
    it and the lens), ``pitch`` (5-89 degrees down), ``fov`` (5-120 degrees), ``height`` (m above the player's feet,
    -10-50), ``bounded`` (it never shows past the room's ground), ``ortho`` (flat) and ``view_scale`` ("fixed": every
    window shows the same view, scaled; "window": a bigger window shows more of the world at the same pixel density;
    presets leave it). Who it follows is kept."""
    from engine.hd2d.settings import load_hd2d  # noqa: PLC0415

    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no 3D camera.")
    hd2d = _hd2d_block(out)
    now = hd2d_camera_of(scene)
    if preset is not _UNSET:
        if preset not in CAMERA_PRESETS:
            raise OpError(f"Camera preset must be one of {', '.join(CAMERA_PRESETS)} (got {preset!r}).")
        now.update(CAMERA_PRESETS[str(preset)])
    chosen: set[tuple[str, ...]] = {("camera", k) for k, v in (("distance", view), ("pitch", pitch), ("fov", fov), ("height", height), ("bounds", bounded),
                             ("view_scale", view_scale)) if v is not _UNSET}
    if preset is not _UNSET:
        chosen |= {("camera",), *(("camera", k) for k in ("distance", "pitch", "fov", "height"))}
    w, h = out["settings"].get("world_width"), out["settings"].get("world_height")
    size = (float(w), float(h)) if isinstance(w, (int, float)) and isinstance(h, (int, float)) else None
    loaded = load_hd2d(hd2d, map_size_px=size)
    lost = loaded.lost_by(chosen, "camera")
    if lost:
        raise OpError(lost)
    for key, value in (("view", view), ("pitch", pitch), ("fov", fov), ("height", height)):
        if value is not _UNSET:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise OpError(f"The camera's {key} must be a number (got {value!r}).")
            now[key] = float(value)
    for key, value in (("bounded", bounded), ("ortho", ortho)):
        if value is not _UNSET:
            if not isinstance(value, bool):
                raise OpError(f"The camera's {key} must be true or false (got {value!r}).")
            now[key] = value
    if not 2.0 <= now["view"] <= 200.0:
        raise OpError(f"The camera's view must be 2 to 200 m (got {now['view']:g}).")
    camera = {k: v for k, v in hd2d["camera"].items() if ("camera", k) not in loaded.aside_in("camera")
              } if isinstance(hd2d.get("camera"), dict) else {}
    camera.update(pitch=round(now["pitch"], 2), fov=round(now["fov"], 2), height=round(now["height"], 2),
                  ortho=bool(now["ortho"]),
                  distance=round(now["view"] / 2 / math.tan(math.radians(max(1e-3, now["fov"]) / 2)), 3))
    camera.setdefault("follow", "player")
    if view_scale is not _UNSET:
        from engine.hd2d.settings import VIEW_SCALES  # noqa: PLC0415

        if view_scale not in VIEW_SCALES:
            raise OpError(f"The camera's view_scale must be fixed or window (got {view_scale!r}).")
        camera["view_scale"] = view_scale
    if now["bounded"]:
        if not camera.get("bounds"):
            for at, why in loaded.aside_in("ground").items():
                if at in (("ground",), ("ground", "from"), ("ground", "to")):  # (its size isn't known)
                    raise OpError(why)
            if loaded.ground is None:
                raise OpError("This room has no ground for the camera to keep inside; set its edges by hand.")
            camera["bounds"] = [*loaded.ground.lo, *loaded.ground.hi]
    else:
        camera.pop("bounds", None)
    hd2d["camera"] = camera
    return _checked_structures(_checked(scene, out), "camera")


def _sun_angles(direction: Any) -> tuple[float, float]:
    x, y, z = (float(v) for v in direction)
    length = math.sqrt(x * x + y * y + z * z) or 1.0
    return (math.degrees(math.atan2(x, y)) % 360.0, math.degrees(math.asin(max(-1.0, min(1.0, z / length)))))


def hd2d_sun_of(scene: Doc) -> Doc:
    """The room's sun and sky as Studio shows them: ``azimuth`` (the compass bearing the sun is in: 0 north, 90
    east), ``elevation`` (degrees above the horizon), ``color`` ("#rrggbb"), ``intensity``, ``ambient`` (0-1) and
    ``sky`` ("#rrggbb")."""
    from engine.hd2d.settings import Hd2dSettings, Hd2dSettingsError, load_hd2d  # noqa: PLC0415

    try:
        hd = load_hd2d((scene.get("settings") or {}).get("hd2d"))
    except Hd2dSettingsError:
        hd = Hd2dSettings()
    azimuth, elevation = _sun_angles(hd.sun)

    def hexed(c: Any) -> str:
        return "#" + "".join(f"{round(max(0.0, min(1.0, v)) * 255):02x}" for v in c)

    return {"azimuth": round(azimuth, 1), "elevation": round(elevation, 1), "color": hexed(hd.sun_color),
            "intensity": hd.sun_intensity, "ambient": hd.ambient, "sky": hexed(hd.sky)}


def set_hd2d_sun(scene: Doc, *, preset: Any = _UNSET, azimuth: Any = _UNSET, elevation: Any = _UNSET,
                 color: Any = _UNSET, intensity: Any = _UNSET, ambient: Any = _UNSET, sky: Any = _UNSET) -> Doc:
    """The room's sun (``settings.hd2d.sun``), ambient light and sky: a ``preset`` ("morning", "noon", "evening",
    "overcast", "night"), then only what is given: ``azimuth`` (the compass bearing the sun is in, 0-360: 0 north, 90
    east), ``elevation`` (5-90 degrees above the horizon), ``color`` ("#rrggbb"), ``intensity`` (0-10), ``ambient``
    (0-1: how bright shadowed places are) and ``sky`` ("#rrggbb": the colour behind everything)."""
    from engine.hd2d.settings import load_hd2d  # noqa: PLC0415

    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no sun.")
    hd2d = _hd2d_block(out)
    now = hd2d_sun_of(scene)
    if preset is not _UNSET:
        if preset not in SUN_PRESETS:
            raise OpError(f"Sun preset must be one of {', '.join(SUN_PRESETS)} (got {preset!r}).")
        now.update(SUN_PRESETS[str(preset)])
    turned = any(v is not _UNSET for v in (preset, azimuth, elevation))
    chosen: set[tuple[str, ...]] = {at for at, v in ((("sun", "color"), color), (("sun", "intensity"), intensity), (("ambient",), ambient),
                               (("sky",), sky)) if v is not _UNSET or preset is not _UNSET}
    chosen |= {("sun",), ("sun", "direction")} if turned else set()
    lost = load_hd2d(hd2d).lost_by(chosen, "sun", "ambient", "sky")
    if lost:
        raise OpError(lost)
    for key, value, lo, hi in (("azimuth", azimuth, -360.0, 720.0), ("elevation", elevation, 5.0, 90.0),
                               ("intensity", intensity, 0.0, 10.0), ("ambient", ambient, 0.0, 1.0)):
        if value is not _UNSET:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                    or not lo <= float(value) <= hi:
                raise OpError(f"The sun's {key} must be a number from {max(lo, 0.0):g} to {min(hi, 360.0):g} "
                              f"(got {value!r}).")
            now[key] = float(value)
    for key, value in (("color", color), ("sky", sky)):
        if value is not _UNSET:
            if rgb(value) is None:
                raise OpError(f"The {'sun colour' if key == 'color' else 'sky'} must be a colour like #ffeedd "
                              f"(got {value!r}).")
            now[key] = value
    a, e = math.radians(float(now["azimuth"]) % 360.0), math.radians(float(now["elevation"]))
    direction = [round(math.cos(e) * math.sin(a), 4), round(math.cos(e) * math.cos(a), 4), round(math.sin(e), 4)]
    hd2d["sun"] = {"direction": direction, "color": now["color"], "intensity": round(float(now["intensity"]), 3)}
    hd2d["ambient"] = round(float(now["ambient"]), 3)
    hd2d["sky"] = now["sky"]
    return _checked_structures(_checked(scene, out), "sun", "ambient", "sky")


def set_hd2d_shadows(scene: Doc, on: Any) -> Doc:
    """An HD-2D room's shadows on or off (``settings.hd2d.shadows``: the sun's and every lamp's at once; on is the
    default, kept as no key). Its lights stay lit either way."""
    if not isinstance(on, bool):
        raise OpError(f"Shadows are on (true) or off (false) (got {on!r}).")
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room (it has no settings.hd2d).")
    hd2d = _hd2d_block(out)
    if on:
        hd2d.pop("shadows", None)
    else:
        hd2d["shadows"] = False
    return _checked(scene, out)


def set_body_scale(scene: Doc, scale: Any) -> Doc:
    """An HD-2D room's character size (``settings.hd2d.body_scale``, 0.5 to 3, 1 is the engine's: no key): how big its
    characters are in metres. The step they climb, the height they stand under a deck and the depth they wade all
    follow it (1.5 m tall at 1; 2.475 m at 1.65), and so does how far the player's use of things reaches. For a game
    drawn bigger than the engine's base (the same 32 px a metre, taller people). One call per room; a batch may name
    many rooms. A save made in the room under a deck that is now too low puts the player on free ground when loaded."""
    from engine.hd2d.settings import BODY_SCALE_RANGE  # noqa: PLC0415

    lo, hi = BODY_SCALE_RANGE
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not math.isfinite(scale) \
            or not lo <= float(scale) <= hi:
        raise OpError(f"A room's character size is a number from {lo:g} to {hi:g}, 1 being the engine's (got {scale!r}).")
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room (it has no settings.hd2d).")
    hd2d = _hd2d_block(out)
    value = round(float(scale), 4)
    if value == 1.0:
        hd2d.pop("body_scale", None)
    else:
        hd2d["body_scale"] = value
    return _checked(scene, out)


def body_scale_of(scene: Doc) -> Doc:
    """What a room's character size is and comes to: ``{"hd2d": whether it is an HD-2D room, "scale", "error": why a
    value it holds can't be used (it plays as 1), "body_m", "step_m", "wade_m" (what the engine's base 1.5 m, 0.35 m and
    0.5 m become)}"""
    from engine.hd2d.settings import BODY, DEEP, STEP, parse_hd2d  # noqa: PLC0415

    raw = (scene.get("settings") or {}).get("hd2d")
    if not isinstance(raw, dict):
        return {"hd2d": False, "scale": 1.0, "error": None, "body_m": BODY, "step_m": STEP, "wade_m": DEEP}
    parsed = parse_hd2d({"body_scale": raw["body_scale"]} if "body_scale" in raw else {}, lenient=True)
    s = parsed.body_scale
    return {"hd2d": True, "scale": s, "error": parsed.body_scale_error, "body_m": round(BODY * s, 4),
            "step_m": round(STEP * s, 4), "wade_m": round(DEEP * s, 4)}


def _hd2d_block(out: Doc) -> Doc:
    hd2d = (out.get("settings") or {}).get("hd2d")
    if not isinstance(hd2d, dict):
        raise OpError("This room isn't an HD-2D room (it has no settings.hd2d), so it has no structures.")
    return hd2d


def _checked_structures(after: Doc, *parts: str) -> Doc:
    """``after``, if what the edit wrote (these ``parts`` of settings.hd2d, else its structures) can be used: a wrong
    setting elsewhere in the room is only set aside, as when the room is loaded."""
    from engine.hd2d.settings import Hd2dSettingsError, load_hd2d  # noqa: PLC0415

    settings = after.get("settings") or {}
    w, h = settings.get("world_width"), settings.get("world_height")
    size = (float(w), float(h)) if isinstance(w, (int, float)) and isinstance(h, (int, float)) else None
    try:
        parsed = load_hd2d(settings.get("hd2d"), map_size_px=size)
    except Hd2dSettingsError as err:
        raise OpError(str(err)) from err
    for refused in parsed.aside_in(*(parts or ("structures",))).values():
        raise OpError(refused)
    ground = parsed.ground
    if ground is not None:
        for st in parsed.structures:
            if not (ground.lo[0] <= st.x <= ground.hi[0] and ground.lo[1] <= st.y <= ground.hi[1]):
                raise OpError(f"Structure '{st.id}' would stand at ({st.x / 32:.1f} m, {st.y / 32:.1f} m), outside "
                              f"the room's ground ({ground.hi[0] / 32:.0f} x {ground.hi[1] / 32:.0f} m).")
    return after


def _structure_number(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise OpError(f"A structure's {name} must be a finite number (got {value!r}).")
    return float(value)


def unique_structure_id(scene: Doc, base: str) -> str:
    """``base`` (a model's name), or ``base_2``, ``base_3``...: the first no structure here has, nor had this session
    (#462 R3: a structure deleted and another placed never share an id, so a proposal about the first can't change
    the second)."""
    taken = {str(s.get("id")) for s in structures(scene) if isinstance(s, dict)} | _retired_here("structure")
    for i, st in enumerate(structures(scene)):
        if isinstance(st, dict) and not st.get("id"):
            taken.add(f"structure{i}")  # an id-less structure is known by its position
    base = slug(base) or "structure"
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}_{n}"
        n += 1
    return candidate


def place_structure(scene: Doc, model: str, x: float, y: float, elevation: float = 0.0, rotation: float = 0.0,
                    scale: float = 1.0, structure_id: str | None = None, show_when: Any = None) -> tuple[Doc, str]:
    """Place a copy of an imported Blender model (its id from the project's models, or its project-relative .glb)
    in this HD-2D room, at (x, y) px on the ground (32 px = 1 m), ``elevation`` px up, turned ``rotation`` degrees.
    Its collision and floors come with the model. Returns the new structure's id (unique in the room; from the
    model's name unless given). ``show_when`` (``{"require_flags": [...], "forbid_flags": [...]}``): it is only there
    while those flags allow."""
    out = copy.deepcopy(scene)
    hd2d = _hd2d_block(out)
    if not isinstance(model, str) or not model.lower().endswith(".glb"):
        raise OpError(f"A structure's model must be a project-relative .glb file (got {model!r}).")
    from engine.hd2d.settings import Hd2dSettingsError, asset_path  # noqa: PLC0415

    try:
        model = asset_path(model, "A structure's model")
    except Hd2dSettingsError as err:
        raise OpError(str(err)) from err
    if structure_id:  # (#462 R3: an id given is checked as a river's is, never stored as given whatever it is)
        from engine.hd2d.river import ID_RE  # noqa: PLC0415

        if not isinstance(structure_id, str) or not ID_RE.match(structure_id):
            raise OpError("A structure's id must be a short name of lowercase letters, digits, '-' or '_' (got "
                          f"{structure_id!r}); leave it out for one made from the model's name.")
    sid = str(structure_id) if structure_id else unique_structure_id(out, posixpath.splitext(posixpath.basename(model.replace("\\", "/")))[0])
    if find_structure(out, sid) is not None:
        raise OpError(f"There is already a structure '{sid}' in this room.")
    if structure_id and sid in _retired_here("structure"):
        raise OpError(f"This room had a structure '{sid}' earlier in this session (it was removed), so a new one can't "
                      "take its id: a change meant for the old one would land on it. Leave structure_id out for a new "
                      "id, or choose another.")
    entry: Doc = {"id": sid, "model": model, "x": round(_structure_number("x", x), 2),
                  "y": round(_structure_number("y", y), 2)}
    for key, value, default in (("elevation", elevation, 0.0), ("rotation", rotation, 0.0), ("scale", scale, 1.0)):
        number = _structure_number(key, value)
        if key == "rotation":
            number %= 360.0
        if number != default:
            entry[key] = round(number, 2)
    _put_show_when(entry, show_when)
    placed = hd2d.setdefault("structures", [])
    if not isinstance(placed, list):
        raise OpError(f"settings.hd2d.structures must be a list (got {type(placed).__name__}): correct it in the room's file.")
    placed.append(entry)
    return _checked_structures(out), sid


def set_structure(scene: Doc, structure_id: str, x: Any = _UNSET, y: Any = _UNSET, elevation: Any = _UNSET,
                  rotation: Any = _UNSET, scale: Any = _UNSET, cutaway: Any = _UNSET, surface: Any = _UNSET,
                  show_when: Any = _UNSET) -> Doc:
    """Move, raise, turn or resize a placed structure (px, degrees); settings left out stay as they are.
    ``cutaway`` (true/false): in play, the part of it between the camera and the player is not drawn, so a house never
    hides the player behind or inside it. ``surface``: what its floors are for footstep effects (SurfaceFX): dirt,
    sand, grass, stone, wood or snow; "" for none (no effects on it). ``show_when``
    (``{"require_flags": [...], "forbid_flags": [...]}``): it is only there while those flags allow; null or {} clears."""
    out = copy.deepcopy(scene)
    _hd2d_block(out)
    entry = find_structure(out, structure_id)
    if entry is None:
        raise OpError(f"There is no structure '{structure_id}' in this room.")
    for key, value in (("x", x), ("y", y), ("elevation", elevation), ("rotation", rotation), ("scale", scale)):
        if value is _UNSET:
            continue
        number = _structure_number(key, value)
        if key == "rotation":
            number %= 360.0
        entry[key] = round(number, 2)
    if cutaway is not _UNSET:
        if not isinstance(cutaway, bool):
            raise OpError(f"A structure's cutaway must be true or false (got {cutaway!r}).")
        if cutaway:
            entry["cutaway"] = True
        else:
            entry.pop("cutaway", None)
    if surface is not _UNSET:
        from engine.hd2d.settings import STRUCTURE_SURFACES  # noqa: PLC0415

        if surface not in ("", None, *STRUCTURE_SURFACES):
            raise OpError(f"A structure's ground type must be one of {', '.join(STRUCTURE_SURFACES)}, or none "
                          f"(got {surface!r}).")
        if surface:
            entry["surface"] = surface
        else:
            entry.pop("surface", None)
    if show_when is not _UNSET:
        _put_show_when(entry, show_when)
    return _checked_structures(out)


def remove_structure(scene: Doc, structure_id: str) -> Doc:
    """Take a placed structure out of this HD-2D room (its model file stays in the project)."""
    out = copy.deepcopy(scene)
    hd2d = _hd2d_block(out)
    entry = find_structure(out, structure_id)
    if entry is None:
        raise OpError(f"There is no structure '{structure_id}' in this room.")
    hd2d["structures"] = [s for s in structures(out) if s is not entry]  # (never another a hand-edited file gave its id)
    return _checked_structures(out)


# --- sculpted ground (Milestone 20A, feasibility) ---------------------------------------------------------------

def _parsed_ground(scene: Doc) -> Any:
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    settings = scene.get("settings") or {}
    w, h = settings.get("world_width"), settings.get("world_height")
    size = (float(w), float(h)) if isinstance(w, (int, float)) and isinstance(h, (int, float)) else None
    raw = settings.get("hd2d")
    if isinstance(raw, dict):  # (the ground alone: not its scatter, up to 50,000 rows, read each time, nor what else may
        raw = {k: v for k, v in raw.items() if k == "ground"}  # be wrong in the room: one broken river, or a sky that
        # is no colour, doesn't stop the ground being sculpted, painted or scattered on)
    try:
        ground = parse_hd2d(raw, map_size_px=size).ground
    except Hd2dSettingsError as err:
        raise OpError(str(err)) from err
    if ground is None:
        raise OpError("This HD-2D room has no ground to sculpt.")
    return ground


def sculpt_terrain(scene: Doc, tool: str, x: float, y: float, radius: float = 96.0, strength: float = 16.0,
                   target: Any = _UNSET) -> Doc:
    """Sculpt this HD-2D room's ground with one brush stroke centred at (x, y) px: ``tool`` "raise" or "lower" (by up
    to ``strength`` px at the centre, 0-512), "smooth" (towards its neighbours) or "flatten" (towards ``target`` px,
    the height at the centre if not given), by up to ``strength`` (0-1) of the way; ``radius`` px (8-2048), easing to
    nothing at its edge (32 px = 1 m). Structures, objects and water keep their elevations: sculpting never moves
    them (``terrain_anchoring`` lists any it leaves buried or floating; ``settle_on_ground`` stands objects back on
    it). Ground made flat again is the plain ground. A dragged stroke is ``sculpt_terrain_stroke``."""
    return sculpt_terrain_stroke(scene, tool, [[x, y, strength]], radius, target)


STROKE_DABS = 20000  # the most dabs one stroke may hold


def sculpt_terrain_stroke(scene: Doc, tool: str, dabs: Any, radius: float = 96.0, target: Any = _UNSET) -> Doc:
    """One whole brush stroke over this HD-2D room's ground (what Mesh Studio records while the mouse is held): its
    ``dabs``, ``[[x, y, strength], ...]`` px in order, each applied as ``sculpt_terrain`` applies one (strength: px
    for "raise"/"lower", 0-1 of the way for "smooth"/"flatten"), all with the same ``tool``, ``radius`` px and, for
    flatten, ``target`` px (the height under the first dab if not given). One edit: one undo step. Applying the same
    dabs to the same ground always gives the same heights, so what Studio showed while sculpting is what is saved."""
    from engine.hd2d.terrain import TOOLS, Terrain, TerrainError  # noqa: PLC0415

    if tool not in TOOLS:
        raise OpError(f"The terrain tool is one of {', '.join(TOOLS)} (got {tool!r}).")
    if not isinstance(dabs, list) or not dabs:
        raise OpError("A stroke's dabs are a list of [x, y, strength], at least one.")
    if len(dabs) > STROKE_DABS:
        raise OpError(f"A stroke holds at most {STROKE_DABS} dabs (got {len(dabs)}).")
    radius = _number(radius, "The brush radius", 8, 2048)
    gentle = tool in ("smooth", "flatten")
    checked = []
    for k, dab in enumerate(dabs):
        if not isinstance(dab, (list, tuple)) or len(dab) != 3:
            raise OpError(f"Dab {k} must be [x, y, strength] (got {dab!r}).")
        x, y = _number(dab[0], f"Dab {k}'s x", -1e6, 1e6), _number(dab[1], f"Dab {k}'s y", -1e6, 1e6)
        strength = (_number(dab[2], f"Dab {k}'s strength (the share of the way, for smooth and flatten)", 0, 1)
                    if gentle else _number(dab[2], f"Dab {k}'s strength", 0, 512))
        checked.append((x, y, strength))
    goal = None if target is _UNSET or target is None else _number(target, "The target height", -8192, 8192)
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no ground to sculpt.")
    hd2d = _hd2d_block(out)
    ground = _parsed_ground(out)
    for x, y, _s in checked:
        if not (ground.lo[0] - radius < x < ground.hi[0] + radius and ground.lo[1] - radius < y < ground.hi[1] + radius):
            raise OpError(f"The brush at ({x / 32:.1f} m, {y / 32:.1f} m) is off the room's ground.")
    terrain = Terrain.from_ground(ground)
    if tool == "flatten" and goal is None:  # the height under the stroke's start
        here = terrain.height(checked[0][0], checked[0][1])
        goal = here if here is not None else float(ground.elevation)
    exact: dict[int, float] = {}  # (as Studio carries them: the same dabs give the same heights)
    try:
        for x, y, strength in checked:
            terrain.sculpt(tool, x, y, radius, strength, goal, exact)
    except TerrainError as err:
        raise OpError(str(err)) from err
    raw = hd2d["ground"]
    if not isinstance(raw, dict):
        raw = hd2d["ground"] = {}
    stored = terrain.settings(raw.get("terrain"))  # (only the stored chunks the stroke changed are encoded again)
    if stored:
        raw["terrain"] = stored
    else:
        raw.pop("terrain", None)  # flat again: the plain ground, as before it was sculpted
    return _checked_structures(out)


def paint_terrain_stroke(scene: Doc, material: str, dabs: Any, radius: float = 32.0) -> Doc:
    """One whole brush stroke of paint over this HD-2D room's ground (what Mesh Studio records while the mouse is
    held in Paint): its ``dabs``, ``[[x, y, strength], ...]`` px in order, each moving the ground under the brush
    ``strength`` (0-1) of the way to all ``material`` ("grass", the ground's own texture, takes paint away), softly
    to the brush's edge, ``radius`` px. Heights are never changed: what is walked on stays as it was. One edit: one
    undo step; the same dabs on the same ground always give the same paint, so what Studio showed is what is saved."""
    from engine.hd2d.terrain import MATERIALS, Terrain, TerrainError  # noqa: PLC0415

    if material not in MATERIALS:
        raise OpError(f"The ground's material is one of {', '.join(MATERIALS)} (got {material!r}).")
    if not isinstance(dabs, list) or not dabs:
        raise OpError("A stroke's dabs are a list of [x, y, strength], at least one.")
    if len(dabs) > STROKE_DABS:
        raise OpError(f"A stroke holds at most {STROKE_DABS} dabs (got {len(dabs)}).")
    radius = _number(radius, "The brush radius", 8, 2048)
    checked = []
    for k, dab in enumerate(dabs):
        if not isinstance(dab, (list, tuple)) or len(dab) != 3:
            raise OpError(f"Dab {k} must be [x, y, strength] (got {dab!r}).")
        checked.append((_number(dab[0], f"Dab {k}'s x", -1e6, 1e6), _number(dab[1], f"Dab {k}'s y", -1e6, 1e6),
                        _number(dab[2], f"Dab {k}'s strength (the share of the way)", 0, 1)))
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no ground to paint.")
    hd2d = _hd2d_block(out)
    ground = _parsed_ground(out)
    for x, y, _s in checked:
        if not (ground.lo[0] - radius < x < ground.hi[0] + radius and ground.lo[1] - radius < y < ground.hi[1] + radius):
            raise OpError(f"The brush at ({x / 32:.1f} m, {y / 32:.1f} m) is off the room's ground.")
    terrain = Terrain.from_ground(ground)
    exact: dict[int, list[float]] = {}  # (as Studio carries them: the same dabs give the same paint)
    try:
        for x, y, strength in checked:
            terrain.paint_dab(material, x, y, radius, strength, exact)
    except TerrainError as err:
        raise OpError(str(err)) from err
    raw = hd2d["ground"]
    if not isinstance(raw, dict):
        raw = hd2d["ground"] = {}
    stored = terrain.settings(raw.get("terrain"))  # (only the stored chunks the stroke changed are encoded again)
    if stored:
        raw["terrain"] = stored
    else:
        raw.pop("terrain", None)  # flat and unpainted again: the plain ground, as before
    return _checked_structures(out)


def set_terrain_paint(scene: Doc, chunks: Any) -> Doc:
    """Set stored chunks of this HD-2D room's paint exactly: ``{"i,j": base64 weights, or None for none}``, as
    ``ground.terrain.materials`` keeps them (16 x 16 corners, four bytes each: earth, stone, mud, sand). What Mesh
    Studio saves when a paint stroke ends (the paint it drew, chunk by chunk); to paint, ``paint_terrain_stroke``.
    Each chunk is checked (its place on the ground, its size, no corner more than all of one material)."""
    from engine.hd2d.terrain import Terrain, TerrainError, parse_key  # noqa: PLC0415

    if not isinstance(chunks, dict) or not all(isinstance(k, str) and (v is None or isinstance(v, str))
                                               for k, v in chunks.items()):
        raise OpError('The paint is {"i,j": base64 weights or null, ...}.')
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no ground to paint.")
    hd2d = _hd2d_block(out)
    ground = _parsed_ground(out)
    raw = hd2d["ground"]
    if not isinstance(raw, dict):
        raw = hd2d["ground"] = {}
    terrain = dict(raw["terrain"]) if isinstance(raw.get("terrain"), dict) else {"cell": 16, "chunks": {}}
    probe = Terrain((float(ground.lo[0]), float(ground.lo[1])), (ground.hi[0] - ground.lo[0], ground.hi[1] - ground.lo[1]),
                    0.0, int(terrain.get("cell", 16)))
    try:
        probe.load_paint({k: v for k, v in chunks.items() if v is not None})
        materials = dict(terrain.get("materials") or {})
        for key, text in chunks.items():
            parse_key(key)
            if text is None:
                materials.pop(key, None)
            else:
                materials[key] = text
    except TerrainError as err:
        raise OpError(str(err)) from err
    if materials:
        terrain["materials"] = dict(sorted(materials.items(), key=lambda kv: parse_key(kv[0])[::-1]))
    else:
        terrain.pop("materials", None)
    if terrain.get("chunks") or terrain.get("materials") or terrain.get("edges", "soft") != "soft":
        raw["terrain"] = terrain
    else:
        raw.pop("terrain", None)  # (nothing left: the plain ground)
    return out


def set_terrain_edges(scene: Doc, edges: str) -> Doc:
    """How this HD-2D room's painted materials meet: "soft" (their borders wander a little, crisp pixels, and bare
    earth shows along cliff tops) or "hard" (exactly along the paint)."""
    from engine.hd2d.terrain import EDGES  # noqa: PLC0415

    if edges not in EDGES:
        raise OpError(f"The ground's edges are one of {', '.join(EDGES)} (got {edges!r}).")
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no ground.")
    hd2d = _hd2d_block(out)
    _parsed_ground(out)
    raw = hd2d["ground"]
    if not isinstance(raw, dict):
        raw = hd2d["ground"] = {}
    terrain: dict[str, Any] = dict(raw["terrain"]) if isinstance(raw.get("terrain"), dict) else {}
    if edges == "soft":
        terrain.pop("edges", None)
    else:
        terrain = {"cell": 16, "chunks": {}, **terrain, "edges": edges}
    if terrain and (terrain.get("chunks") or terrain.get("materials") or terrain.get("edges")):
        raw["terrain"] = terrain
    else:
        raw.pop("terrain", None)
    return _checked_structures(out)


def flatten_all_terrain(scene: Doc) -> Doc:
    """Make this HD-2D room's sculpted ground flat again (the plain ground at its elevation); its paint and edges
    stay."""
    return _ground_terrain_without(scene, "chunks")


def clear_terrain_paint(scene: Doc) -> Doc:
    """Take all the paint off this HD-2D room's ground (grass everywhere again); its heights and edges stay. Also the
    way out when the paint can't be read (the room then shows unpainted, and says why)."""
    return _ground_terrain_without(scene, "materials")


def _ground_terrain_without(scene: Doc, key: str) -> Doc:
    out = copy.deepcopy(scene)
    hd2d = _hd2d_block(out)
    ground = hd2d.get("ground")
    terrain = ground.get("terrain") if isinstance(ground, dict) else None
    if isinstance(ground, dict) and isinstance(terrain, dict):
        kept = {k: v for k, v in terrain.items() if k != key}
        if kept.get("chunks") or kept.get("materials") or kept.get("edges", "soft") != "soft":
            ground["terrain"] = {**kept, "chunks": kept.get("chunks") or {}}
        else:
            ground.pop("terrain", None)  # (nothing left: the plain ground)
    return _checked_structures(out)


# --- scattered decoration (Milestone 20D: engine.hd2d.scatter) ------------------------------------------------------

PX_PER_M = 32.0
_MODELS_READ: dict[tuple[str, float], Any] = {}


def _model_read(model: str) -> Any:
    """A structure's model (engine.hd2d.glb.Model), read once per file version; None if it can't be read."""
    from engine.hd2d.glb import GlbError, load_glb  # noqa: PLC0415
    from engine.paths import resolve_path  # noqa: PLC0415

    try:
        root = project_context.editing_root()
        path = root / model if root is not None and not Path(model).is_absolute() else resolve_path(model)
        key = (str(path), path.stat().st_mtime)
        if key not in _MODELS_READ:
            _MODELS_READ[key] = load_glb(path)
        return _MODELS_READ[key]
    except (OSError, GlbError, ValueError):
        return None


def _hd2d_world(scene: Doc) -> Any:
    """The collision world of an HD-2D room (``engine.hd2d.world.build_world``: no window, no GL), the way the game builds
    it, from the project being edited; None for a 2D room, a room with nothing to collide with, or one whose settings or
    models can't be read (then nothing is asked of it)."""
    from engine.hd2d.glb import GlbError  # noqa: PLC0415
    from engine.hd2d.settings import Hd2dSettingsError, load_hd2d  # noqa: PLC0415
    from engine.hd2d.world import build_world  # noqa: PLC0415
    from engine.paths import resolve_path  # noqa: PLC0415

    settings = scene.get("settings")
    raw = settings.get("hd2d") if isinstance(settings, dict) else None
    if not isinstance(raw, dict):
        return None
    root = project_context.editing_root()
    wide, deep = settings.get("world_width"), settings.get("world_height")
    size = (float(wide), float(deep)) if isinstance(wide, (int, float)) and isinstance(deep, (int, float)) else None
    try:
        parsed = load_hd2d(raw, map_size_px=size)
        world = build_world(parsed, entities(scene), lambda rel: root / rel if root is not None else resolve_path(rel))[0]
    except (Hd2dSettingsError, GlbError, OSError, ValueError):
        return None
    return world


def scatter_context(scene: Doc, models: Any = None) -> tuple[Any, list[tuple[str, tuple[float, float]]],
                                                              list[tuple[str, list[tuple[float, float]]]]]:
    """What scattering needs of an HD-2D room: its ``Ground`` (heights, materials, water, structures' footprints),
    and where people need to pass: spots (doors, arrivals, the player's start, the feet of walkable structures) and
    NPC routes (their waypoints). ``models``: already-read models by path (Mesh Studio's), else read from disk."""
    from engine.hd2d.scatter import ground_for  # noqa: PLC0415
    from engine.hd2d.settings import load_hd2d  # noqa: PLC0415
    from engine.hd2d.terrain import Terrain  # noqa: PLC0415
    from engine.water import WaterError, parse_water  # noqa: PLC0415

    ground = _parsed_ground(scene)
    terrain = Terrain.from_ground(ground) if ground.terrain is not None else None
    flat = None if terrain is not None else (ground.lo, ground.hi, float(ground.elevation))
    waters, spots, routes = [], [], []
    for e in entities(scene):
        if not isinstance(e.get("x"), (int, float)) or not isinstance(e.get("y"), (int, float)):
            continue
        at = (float(e["x"]), float(e["y"]))
        name = str(e.get("name") or e.get("id"))
        if "WaterSurface" in entity_behaviours(e):
            config = (e.get("behaviour_config") or {}).get("WaterSurface")
            try:
                level = e.get("elevation", 0.0)
                waters.append((parse_water(config if isinstance(config, dict) else {}), at,
                               float(level) if isinstance(level, (int, float)) and not isinstance(level, bool) else 0.0))
            except WaterError:
                pass
            continue
        if "SceneTransition" in entity_behaviours(e):
            spots.append((f"the door '{name}'", at))
        elif e.get("tag") == "spawn_point":
            spots.append((f"the arrival '{name}'", at))
        elif is_player_payload(e):  # (stored, or as editors see it)
            spots.append(("the player's start", at))
        for config in (e.get("behaviour_config") or {}).values():
            for value in (config or {}).values() if isinstance(config, dict) else ():
                if isinstance(value, list) and len(value) > 1 and all(
                        isinstance(p, dict) and isinstance(p.get("x"), (int, float)) for p in value):
                    routes.append((f"{name}'s route", [at] + [(float(p["x"]), float(p.get("y", 0))) for p in value]))
    footprints: list[tuple[float, float, float, float, float]] = []
    shapes: list[tuple[float, float, float, float, Any]] = []
    for s in load_hd2d({"structures": structures(scene)}).structures:  # (as the room stands: what is wrong left out)
        model = (models or {}).get(s.model) or _model_read(s.model)
        scale, turn = s.scale, s.rotation
        a = math.radians(turn)
        boxes, drawn = _ground_footprint(model)
        for x0, y0, x1, y1 in boxes:
            mx, my = (x0 + x1) / 2 * scale * PX_PER_M, (y0 + y1) / 2 * scale * PX_PER_M
            cx, cy = s.x + mx * math.cos(a) - my * math.sin(a), s.y + mx * math.sin(a) + my * math.cos(a)
            hw, hd = (x1 - x0) / 2 * scale * PX_PER_M, (y1 - y0) / 2 * scale * PX_PER_M
            footprints.append((cx, cy, hw, hd, turn))
        if drawn is not None:
            shapes.append((s.x, s.y, turn, scale * PX_PER_M, drawn))
        for col in model.colliders if model is not None else ():  # where a raised floor comes down to the ground:
            if col.kind not in ("floor", "solid") or not col.triangles:  # the foot of stairs or a ramp (not every
                continue  # side of a crate, a wall or a bridge's railing)
            corners = [p for tri in col.triangles for p in tri]
            low = [p for p in corners if p[2] < 0.2]
            if not low or max(p[2] for p in corners) < 0.3:
                continue
            fx, fy = sum(p[0] for p in low) / len(low) * scale * PX_PER_M, sum(p[1] for p in low) / len(low) * scale * PX_PER_M
            spots.append((f"the way onto '{s.id}'",
                          (s.x + fx * math.cos(a) - fy * math.sin(a), s.y + fx * math.sin(a) + fy * math.cos(a))))
    from engine.hd2d.river import ponds_of  # noqa: PLC0415

    return ground_for(terrain, flat, waters, footprints, spots=[at for _label, at in spots],
                      rivers=_parsed_rivers(scene), ponds=ponds_of(entities(scene)), shapes=shapes), spots, routes


GROUND_REACH_M = 0.5  # a collider whose bottom is below this (m, in its model) stands on the ground: scatter keeps off it


def _ground_footprint(model: Any) -> tuple[list[tuple[float, float, float, float]], Any]:
    """Where a structure's model stands on the ground, in its own space (m), for scatter to keep off (E13): the boxes
    (x0, y0, x1, y1) of its colliders that reach the ground (not a bridge's deck, a lintel or a roof overhead), so an
    L-shaped house leaves its corner free; a model with no colliders (a path, lanes, a rug) by its drawn triangles
    seen from above (x, y), so the meadow grows between its lanes. A model whose one collider is its drawn box (a
    crate, a hedge) is kept off exactly as before; one that can't be read, or draws nothing, is 2 x 2 m."""
    if model is None or not model.parts:
        return [(-1.0, -1.0, 1.0, 1.0)], None
    if not model.colliders:
        return [], _drawn_triangles(model)
    return [(c.lo[0], c.lo[1], c.hi[0], c.hi[1]) for c in model.colliders if c.lo[2] < GROUND_REACH_M], None


def _drawn_triangles(model: Any) -> Any:
    """A model's drawn triangles as seen from above, in its own space (m), as ``engine.hd2d.scatter.ground_for``'s
    ``shapes`` take them: (their box, [(a, b, c, the triangle's box), ...]). Worked out once a model (it never changes
    once read), for the last few hundred models."""
    kept = _DRAWN.get(id(model))
    if kept is None or kept[0] is not model:
        if len(_DRAWN) >= 256:
            _DRAWN.clear()
        tris = []
        for part in model.parts:
            v, ix = part.vertices, part.indices
            for k in range(0, len(ix) - 2, 3):
                tri = tuple((v[8 * i], v[8 * i + 1]) for i in ix[k:k + 3])
                xs, ys = [p[0] for p in tri], [p[1] for p in tri]
                tris.append((*tri, (min(xs), min(ys), max(xs), max(ys))))
        (x0, y0, _z0), (x1, y1, _z1) = model.bounds()
        kept = _DRAWN[id(model)] = (model, ((x0, y0, x1, y1), tris))
    return kept[1]


_DRAWN: dict[int, tuple[Any, Any]] = {}  # id(model) -> (model, its drawn triangles: _drawn_triangles)


def _parsed_rivers(scene: Doc, strict: bool = False) -> tuple[Any, ...]:
    """The room's rivers (engine.hd2d.river.River). ``strict``: all of them, or an OpError saying why one can't
    be; else those that can be, each on its own (one broken river doesn't hide the others' water from scatter), a number
    over its limit at the limit, as in play."""
    from engine.hd2d.river import RiverError, parse_rivers  # noqa: PLC0415

    try:
        return parse_rivers(rivers(scene))
    except RiverError as err:
        if strict:
            raise OpError(str(err)) from err
    kept: list[Any] = []
    for raw in rivers(scene):
        try:
            kept.extend(parse_rivers([raw], clamped=[]))
        except RiverError:
            continue  # (this one set aside, as a load would set them all aside)
    return tuple(kept)


def _scatter_rules(on: Any, slope: Any, avoid_water: Any, avoid_structures: Any, default_on: tuple[str, ...],
                   default_slope: float) -> Any:
    from engine.hd2d.scatter import MATERIALS, Rules  # noqa: PLC0415

    if on is None:
        on = default_on
    if not isinstance(on, (list, tuple)) or not on or any(m not in MATERIALS for m in on):
        raise OpError(f"Scatter on one or more of: {', '.join(MATERIALS)} (got {on!r}).")
    return Rules(on=tuple(on), slope=_number(default_slope if slope is None else slope, "The steepest slope", 0, 89),
                 avoid_water=bool(avoid_water), avoid_structures=bool(avoid_structures))


def scatter_stroke(scene: Doc, collection: Any, dabs: Any, radius: float = 64.0, density: Any = None,
                   mode: str = "add", seed: int = 0, clumping: float = 0.5, share: float = 0.5, on: Any = None,
                   slope: Any = None, avoid_water: bool = True, avoid_structures: bool = True, tally: Any = None) -> Doc:
    """One brush stroke of scattered decoration over this HD-2D room's ground (engine.hd2d.scatter): its ``dabs``,
    ``[[x, y], ...]`` px. ``collection``: a collection's or an asset's name (``engine.hd2d.scatter.COLLECTIONS``),
    or {asset id: weight}. ``mode`` "add": each dab fills its circle (``radius`` px) up to ``density`` instances a
    square metre (the collection's default if not given), in clumps (``clumping`` 0-1), where the rules allow (on
    materials ``on``, no steeper than ``slope`` degrees, out of water and off structures unless told otherwise);
    "thin": removes ``share`` (0-1) of the collection's instances under each dab; "remove": all of them (all assets,
    for the collection "all"). ``seed`` makes it repeatable: the same stroke on the same room always gives the same
    scatter. One edit: one undo step. ``tally``: an ``engine.hd2d.scatter.Tally``, filled in with why places were
    refused (``engine.hd2d.scatter.explain`` says it in words); the scatter is the same with or without one."""
    from engine.hd2d.scatter import ASSETS, COLLECTIONS, DENSITY, MATERIALS, MAX_INSTANCES, Scatter, ScatterError, brush, parse_scatter, stored  # noqa: PLC0415

    if mode not in ("add", "thin", "remove"):
        raise OpError(f"A scatter brush adds, thins or removes (got {mode!r}).")
    if isinstance(collection, str) and collection == "all" and mode != "add":
        weights: dict[str, float] = {}
    elif isinstance(collection, str) and collection in COLLECTIONS:
        weights = dict(COLLECTIONS[collection])
    elif isinstance(collection, dict) and collection and all(k in ASSETS for k in collection):
        weights = {k: _number(v, f"The weight of {k}", 0, 1000) for k, v in collection.items()}
    else:
        raise OpError(f"Scatter one of: {', '.join(COLLECTIONS)}, or {{asset: weight}} (got {collection!r}).")
    if not isinstance(dabs, list) or not dabs:
        raise OpError("A stroke's dabs are a list of [x, y], at least one.")
    if len(dabs) > STROKE_DABS:
        raise OpError(f"A stroke holds at most {STROKE_DABS} dabs (got {len(dabs)}).")
    checked = []
    for k, dab in enumerate(dabs):
        if not isinstance(dab, (list, tuple)) or len(dab) != 2:
            raise OpError(f"Dab {k} must be [x, y] (got {dab!r}).")
        checked.append((_number(dab[0], f"Dab {k}'s x", -1e6, 1e6), _number(dab[1], f"Dab {k}'s y", -1e6, 1e6)))
    radius = _number(radius, "The brush radius", 8, 1024)
    name = collection if isinstance(collection, str) else ""
    density = _number(DENSITY.get(name, 1.0) if density is None else density, "The density (a square metre)", 0.01, 20)
    clumping, share = _number(clumping, "The clumping", 0, 1), _number(share, "The share to thin", 0, 1)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise OpError(f"The seed is a whole number (got {seed!r}).")
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has nothing to scatter on.")
    hd2d = _hd2d_block(out)
    try:
        scatter = Scatter({k: list(v) for k, v in parse_scatter(hd2d.get("scatter") or {}).items()})
    except ScatterError as err:
        raise OpError(str(err)) from err
    ground, _spots, _routes = scatter_context(out)
    first = [ASSETS[a] for a in weights] or list(ASSETS.values())
    rules = _scatter_rules(on, slope, avoid_water, avoid_structures,
                           tuple(m for m in MATERIALS if any(m in a.on for a in first)),
                           max(a.slope for a in first))
    seen: set[Any] = set()  # (thinning: each instance once a stroke)
    try:
        for k, (x, y) in enumerate(checked):
            brush(scatter, mode, weights, x, y, radius, density, f"{seed}:{k}", ground, rules, clumping, share, seen,
                  tally)
    except ScatterError as err:
        raise OpError(str(err)) from err
    if scatter.count() > MAX_INSTANCES:
        raise OpError(f"A room holds at most {MAX_INSTANCES} scattered things; thin some first.")
    result = stored(scatter.instances)
    if result:
        hd2d["scatter"] = result
    else:
        hd2d.pop("scatter", None)
    return out


def set_scatter(scene: Doc, scatter: Any) -> Doc:
    """Set this HD-2D room's scattered decoration exactly (``settings.hd2d.scatter``, checked): what Mesh Studio
    saves when a scatter stroke ends (what it drew); to scatter, ``scatter_stroke``."""
    from engine.hd2d.scatter import ScatterError, parse_scatter, stored  # noqa: PLC0415

    if not isinstance((scene.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has nothing to scatter on.")
    # The old scatter is not copied only to be replaced (thousands of rows), and the caller's scene is left as it was:
    # its key order too (A-20a), so the copy is taken of a shallow view without it.
    settings = scene["settings"]
    view = {**scene, "settings": {**settings, "hd2d": {k: v for k, v in settings["hd2d"].items() if k != "scatter"}}}
    out = copy.deepcopy(view)
    hd2d = _hd2d_block(out)
    try:
        result = stored(parse_scatter(scatter))
    except ScatterError as err:
        raise OpError(str(err)) from err
    if result:
        hd2d["scatter"] = result
    else:
        hd2d.pop("scatter", None)
    return out


def clear_scatter(scene: Doc, assets: Any = None) -> Doc:
    """Take this HD-2D room's scattered decoration away: all of it, or only ``assets`` (ids)."""
    from engine.hd2d.scatter import ASSETS  # noqa: PLC0415

    out = copy.deepcopy(scene)
    hd2d = _hd2d_block(out)
    if assets is not None and (not isinstance(assets, list) or any(a not in ASSETS for a in assets)):
        raise OpError(f"Name assets among: {', '.join(ASSETS)}.")
    current = hd2d.get("scatter")
    if isinstance(current, dict) and assets is not None:
        kept = {k: v for k, v in current.items() if k not in assets}
        if kept:
            hd2d["scatter"] = kept
            return out
    hd2d.pop("scatter", None)
    return out


def scatter_obstructions(scene: Doc, models: Any = None) -> list[str]:
    """``scatter_report``'s first half alone, reading only what blocks: what Studio says as a stroke ends."""
    from engine.hd2d.scatter import ASSETS, ScatterError, obstructions, parse_scatter  # noqa: PLC0415

    hd2d = (scene.get("settings") or {}).get("hd2d")
    raw = hd2d.get("scatter") if isinstance(hd2d, dict) else None
    if not isinstance(raw, dict):
        return []
    blocking = {k: v for k, v in raw.items() if k in ASSETS and ASSETS[k].blocks}
    if not blocking:
        return []
    try:
        instances = parse_scatter(blocking)
        _ground, spots, routes = scatter_context(scene, models)
    except (ScatterError, OpError):
        return []
    return obstructions(instances, spots, routes)


def scatter_report(scene: Doc, models: Any = None) -> tuple[list[str], dict[str, int]]:
    """What this room's scatter means for play: blocking things where people need to pass (in words), and per asset
    how many stand where their own rules wouldn't put them now (after sculpting, painting, water)."""
    from engine.hd2d.scatter import ScatterError, obstructions, out_of_rule, parse_scatter  # noqa: PLC0415

    hd2d = (scene.get("settings") or {}).get("hd2d")
    if not isinstance(hd2d, dict) or not hd2d.get("scatter"):
        return [], {}
    try:
        instances = parse_scatter(hd2d["scatter"])
        ground, spots, routes = scatter_context(scene, models)
    except (ScatterError, OpError):
        return [], {}
    return obstructions(instances, spots, routes), out_of_rule(instances, ground)


def _ground_heights(scene: Doc) -> Any:
    """A function (x, y) px -> the ground's height (px) there, or None off it: the sculpted ground's, else the flat
    ground's elevation. None if the room has no HD-2D ground."""
    from engine.hd2d.terrain import Terrain  # noqa: PLC0415

    try:
        ground = _parsed_ground(scene)
    except OpError:
        return None
    if ground.terrain is not None:
        return Terrain.from_ground(ground).height

    def flat(x: float, y: float) -> float | None:
        inside = ground.lo[0] <= x <= ground.hi[0] and ground.lo[1] <= y <= ground.hi[1]
        return float(ground.elevation) if inside else None

    return flat


def _out_of_place(scene: Doc, tolerance: float) -> dict[str, tuple[str, str, str]]:
    """What stands out of step with the ground under it: id -> (kind, name, words). Objects by the ground under their
    feet (a small box below the picture's centre, where characters stand: on a slope, any of it will do); structures
    by the ground under their centre and across their middle (partly buried)."""
    from engine.hd2d.settings import load_hd2d  # noqa: PLC0415

    height = _ground_heights(scene)
    if height is None:
        return {}
    out: dict[str, tuple[str, str, str]] = {}
    for s in load_hd2d({"structures": structures(scene)}).structures:  # (as the room stands: what is wrong left out)
        x, y, z = s.x, s.y, s.elevation
        centre = height(x, y)
        if centre is None:
            continue
        around = [h for dx in (-48, 0, 48) for dy in (-48, 0, 48) if (h := height(x + dx, y + dy)) is not None]
        name = s.id
        if centre - z > tolerance or max(around) - z > 16.0:
            out[name] = ("structure", name, f"'{name}' is {(max(centre, max(around)) - z) / 32:.1f} m into the ground")
        elif z - centre > tolerance:
            out[name] = ("structure", name, f"'{name}' is {(z - centre) / 32:.1f} m above the ground")
    for e in entities(scene):
        if "WaterSurface" in entity_behaviours(e) and isinstance(e.get("x"), (int, float)) \
                and isinstance(e.get("y"), (int, float)):  # water: dry, or standing in the air
            water = water_of(e) or {}
            level = e.get("elevation", 0.0)
            level = float(level) if isinstance(level, (int, float)) and not isinstance(level, bool) else 0.0
            hw, hh = float(water.get("width", 0)) / 2, float(water.get("height", 0)) / 2
            under = [h for fx in (-0.6, 0.0, 0.6) for fy in (-0.6, 0.0, 0.6)
                     if (h := height(float(e["x"]) + fx * hw, float(e["y"]) + fy * hh)) is not None]
            name = str(e.get("name") or e.get("id"))
            if under and min(under) > level + tolerance:
                out[str(e.get("id"))] = ("water", name, f"'{name}' (water) is under the ground: its level is "
                                         f"{(min(under) - level) / 32:.1f} m below it everywhere")
            elif under and water.get("shore") != "terrain" and max(under) < level - tolerance:
                out[str(e.get("id"))] = ("water", name, f"'{name}' (water) stands {(level - max(under)) / 32:.1f} m "
                                         "above the ground")
            continue
        if not isinstance(e.get("x"), (int, float)) or not isinstance(e.get("y"), (int, float)):
            continue
        elevation = e.get("elevation", 0.0)
        z = float(elevation) if isinstance(elevation, (int, float)) and not isinstance(elevation, bool) else 0.0
        x, y = float(e["x"]), float(e["y"]) - 16.0  # (the feet: below the picture's centre)
        under = [h for dx in (-8, 0, 8) for dy in (-8, 0, 8) if (h := height(x + dx, y + dy)) is not None]
        if not under or any(abs(z - h) <= tolerance for h in under):
            continue
        name = str(e.get("name") or e.get("prefab_id") or e.get("tag") or e.get("id"))
        gap = z - min(under, key=lambda h: abs(z - h))
        out[str(e.get("id"))] = ("object", name, f"'{name}' is {abs(gap) / 32:.1f} m {'above' if gap > 0 else 'below'} "
                                                 "the ground")
    return out


def left_out_of_place(scene: Doc, before: Any = None, tolerance: float = 8.0) -> dict[str, tuple[str, str, str]]:
    """``_out_of_place``, less (given ``before``, the room before an edit) what was already out of place then: what
    the three lists below are made from (one call gives all three, for a caller that wants them all)."""
    now = _out_of_place(scene, tolerance)
    if isinstance(before, dict):
        was = _out_of_place(before, tolerance)
        now = {k: v for k, v in now.items() if k not in was}
    return now


def terrain_anchoring(scene: Doc, before: Any = None, tolerance: float = 8.0) -> list[str]:
    """What stands out of step with the ground: objects whose elevation is more than ``tolerance`` px from the ground
    under their feet, structures sunk into it or above it ("'Elder' is 1.5 m above the ground"). With ``before`` (the
    room before an edit), only what that edit left out of place: what stood on the ground then and doesn't now (a
    bridge over a valley or someone on a platform was never on the ground). Nothing is moved: ``settle_on_ground``
    does that, when asked."""
    return [words for _kind, _name, words in left_out_of_place(scene, before, tolerance).values()]


def anchoring_ids(scene: Doc, before: Any = None, tolerance: float = 8.0) -> list[str]:
    """The objects ``terrain_anchoring`` lists (their ids): what ``settle_on_ground`` would settle."""
    return [k for k, (kind, _n, _w) in left_out_of_place(scene, before, tolerance).items() if kind == "object"]


def anchoring_structure_ids(scene: Doc, before: Any = None, tolerance: float = 8.0) -> list[str]:
    """The structures ``terrain_anchoring`` lists (their ids): what ``settle_on_ground`` settles given them."""
    return [k for k, (kind, _n, _w) in left_out_of_place(scene, before, tolerance).items() if kind == "structure"]


def find_entity_or_none(scene: Doc, entity_id: str) -> Doc | None:
    return next((e for e in entities(scene) if e.get("id") == entity_id), None)


def settle_on_ground(scene: Doc, entity_ids: list[str], structure_ids: Any = _UNSET) -> Doc:
    """Stand these objects on the ground under their feet, and these structures (``structure_ids``) on the ground
    under their centre (their elevation made the ground's height there): the explicit answer to
    ``terrain_anchoring``'s list after sculpting (it is never done by itself). Water is never settled: its level is a
    choice."""
    height = _ground_heights(scene)
    if height is None:
        raise OpError("This room has no HD-2D ground to stand things on.")
    structure_list = [] if structure_ids is _UNSET or structure_ids is None else structure_ids
    if not isinstance(entity_ids, list) or not isinstance(structure_list, list) or not (entity_ids or structure_list):
        raise OpError("Name the objects (entity_ids) or structures (structure_ids) to settle, as lists.")
    out = copy.deepcopy(scene)
    for structure_id in structure_list:
        st = find_structure(out, str(structure_id))
        if st is None:
            raise OpError(f"There is no structure '{structure_id}' in this room.")
        here = height(_structure_number("x", st.get("x", 0.0)), _structure_number("y", st.get("y", 0.0)))
        if here is None:
            raise OpError(f"'{structure_id}' isn't over the room's ground.")
        st["elevation"] = round(here, 2)
    for entity_id in entity_ids:
        entity = find_entity(out, str(entity_id))
        x, y = entity.get("x"), entity.get("y")
        if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            raise OpError(f"'{entity_id}' has no place to settle at.")
        here = height(float(x), float(y) - 16.0)
        if here is None:
            raise OpError(f"'{entity_id}' isn't over the room's ground.")
        entity["elevation"] = round(here, 2)
    return _checked_structures(_checked(scene, out)) if structure_list else _checked(scene, out)
