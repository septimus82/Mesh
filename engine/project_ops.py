"""Validated operations on Mesh project documents (scenes and the world file).

This is the one mutation layer for authored content: the Studio editor calls it,
and the AI/CLI layers are meant to call it too. Every operation is pure: it takes
documents, returns new documents, and never touches disk or a running game. An
operation that would leave a scene with new validation errors raises OpError
instead, with a message fit to show a user.
"""

from __future__ import annotations

import copy
import itertools
import json
import math
import posixpath
import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Collection, Iterable, Iterator

from engine.ai_ops import build_prefab_entity_definition
from engine.behaviours import load_builtin_behaviours
from engine.behaviours.dialogue import parse_counter_amounts
from engine.behaviours.registry import get_behaviour_info, list_behaviours
from engine.entity_paint_mode import make_entity_id
from engine.inventory import parse_item_specs
from engine.log_utils import get_logger
from engine.pathfinding.nav_grid import NavGrid, build_nav_grid_from_scene_payload
from engine.physics_model import Aabb
from engine.physics_runtime import footprint
from engine.player_identity import is_player_payload, primary_player_payload
from engine.scene_loader import SceneLoader
from engine.tilemap_edit import TilemapDims, ensure_tiles_array, get_layer_by_id, set_tile
from engine.tilemap_flood_fill import flood_fill_indices

Doc = dict[str, Any]
_LOG = get_logger(__name__)

DOOR_SPRITE = "assets/sprites/door.png"

# Maps use the engine's existing tilemap format: the scene's inline ``tile_layers`` hold
# the painted tiles (they override the map file's layers), and a small Tiled-format map
# file next to the room supplies the size and the tileset. Tile ids are Tiled gids
# (first gid 1); 0 is an empty cell.
TILESET_SOURCE = "assets/tilesets/starter.json"
TILE_SIZE = 32
GROUND, WALLS, OVERHEAD = "ground", "walls", "overhead"
# (id, z, collision). WALLS is the collision layer: anything painted there blocks. OVERHEAD
# has z >= 0, so the runtime draws it after characters (roofs, treetops); it never blocks.
MAP_LAYERS = ((GROUND, -20, False), (WALLS, -10, True), (OVERHEAD, 10, False))
STARTER_GRASS, STARTER_FLOOR, STARTER_WALL = 1, 5, 9  # gids in the starter tileset
# Arrival spot relative to its door: far enough that a 64px player doesn't touch a
# walk-in door (which would send them straight back).
ARRIVAL_OFFSET = (0.0, -96.0)


class OpError(ValueError):
    """The operation was rejected; ``str(err)`` is a user-facing reason."""


# --- lookup ---------------------------------------------------------------------------------


def entities(scene: Doc) -> list[Doc]:
    return [e for e in scene.get("entities") or [] if isinstance(e, dict)]


def find_entity(scene: Doc, entity_id: str) -> Doc:
    for entity in entities(scene):
        if entity.get("id") == entity_id:
            return entity
    raise OpError(f"There is no object with id '{entity_id}' in this room.")


def entity_ref(scene: Doc, ref: Any) -> str:
    """The id of the object ``ref`` names: its id, or its name when exactly one object has it."""
    text = str(ref or "").strip()
    if any(e.get("id") == text for e in entities(scene)):
        return text
    named = [e for e in entities(scene) if e.get("name") == text]
    if len(named) == 1 and named[0].get("id"):
        return str(named[0]["id"])
    if len(named) > 1:
        raise OpError(f"{len(named)} objects are called '{text}'; use an id.")
    raise OpError(f"There is no object '{text}' in this room.")


_RETIRED: ContextVar[Collection[str]] = ContextVar("mesh_retired_entity_ids", default=frozenset())
_ROOM: ContextVar[str | None] = ContextVar("mesh_editing_room", default=None)
_PLAYERS: ContextVar[Collection[str]] = ContextVar("mesh_editing_room_players", default=frozenset())
_PROJECT: ContextVar[Path | None] = ContextVar("mesh_editing_project_root", default=None)
_SCOPE = "\x1f"  # (#462 R3: between a scoped id's parts, never in an id Mesh makes)


@contextmanager
def in_project(root: Path) -> Iterator[None]:
    """While editing the project at ``root`` (#391, #623): files its rooms name (a structure's model) are read from it,
    not from whatever project the process's own folder is in (an authoring session started elsewhere, MCP)."""
    token = _PROJECT.set(Path(root))
    try:
        yield
    finally:
        _PROJECT.reset(token)


@contextmanager
def retired_ids(ids: Collection[str]) -> Iterator[None]:
    """While editing, new objects' ids avoid ``ids`` too (#462 S1-ID): Mesh Studio passes every id an object has had
    this session (its live set: ids an edit makes count at once, even later in the same batch), so an object deleted
    and another placed on its spot never share an id, and an AI's proposal about the first can't land on the second."""
    token = _RETIRED.set(ids)
    try:
        yield
    finally:
        _RETIRED.reset(token)


@contextmanager
def in_room(key: str, players: Collection[str] = ()) -> Iterator[None]:
    """While editing the room ``key`` (#462 R3): the structures, rivers and conversation lines made in it avoid the ids
    their kind had there this session (``retired_ids`` holds them as ``scoped_id``s). Mesh Studio's edits (an edit of
    a room, each change of an AI's batch) say which room; an edit that doesn't retires nothing of theirs.
    ``players``: the room's objects that are the shared player, whose conversation is one in every room
    (``player_line_ids``)."""
    token, players_token = _ROOM.set(key), _PLAYERS.set(frozenset(players))
    try:
        yield
    finally:
        _PLAYERS.reset(players_token)
        _ROOM.reset(token)


def scoped_id(kind: str, room: str, *parts: str) -> str:
    """An id with what it is unique among (#462 R3): a structure's or river's in its room, a conversation line's in its
    room and object (its conversation): ``"structure", room, id``; ``"river", room, id``; ``"line", room, object, id``.
    Two conversations both have a ``line_2``; two rooms both have a ``river``."""
    return _SCOPE.join((kind, room, *parts))


def scoped_ids(room_key: str, scene: Doc) -> set[str]:
    """The ids of the structures, rivers and conversation lines in a room, each as ``scoped_id`` (Mesh Studio keeps
    every one it has seen this session, with the objects' ids: ``Project.ids_seen``)."""
    found = {scoped_id("structure", room_key, str(s["id"])) for s in structures(scene)
             if isinstance(s, dict) and s.get("id")}
    found.update(scoped_id("river", room_key, str(r["id"])) for r in rivers(scene) if r.get("id"))
    for entity in entities(scene):
        nodes = (_dialogue_doc(entity) or {}).get("nodes")
        if isinstance(nodes, dict) and entity.get("id"):
            found.update(scoped_id("line", room_key, str(entity["id"]), str(node)) for node in nodes)
    return found


def player_line_ids(definition: Doc | None) -> set[str]:
    """The shared player's conversation lines, as Mesh Studio keeps them (#462 R3): its conversation is one in every
    room (rooms hold only a reference to the player; the definition holds what it says), so its lines are scoped to
    the project, ``"player-line", id``, not to a room and object as another conversation's are."""
    nodes = (_dialogue_doc(definition) or {}).get("nodes") if isinstance(definition, dict) else None
    return {_SCOPE.join(("player-line", str(node))) for node in nodes} if isinstance(nodes, dict) else set()


def _had(prefix: str) -> set[str]:
    return {r[len(prefix):] for r in _RETIRED.get() if isinstance(r, str) and r.startswith(prefix)}


def _retired_here(kind: str, *scope: str) -> set[str]:
    """The ids things of ``kind`` have had this session in the room being edited (and ``scope`` in it: a line's
    object): none, outside Mesh Studio's edits."""
    room = _ROOM.get()
    if room is None:
        return set()
    return _had(scoped_id(kind, room, *scope) + _SCOPE)


def _lines_had(entity_id: str) -> set[str]:
    """The line ids ``entity_id``'s conversation had this session: the shared player's in any room, another object's
    in this room; none, outside Mesh Studio's edits."""
    if _ROOM.get() is None or not entity_id:
        return set()
    if entity_id in _PLAYERS.get():
        return _had("player-line" + _SCOPE)
    return _retired_here("line", entity_id)


def unique_entity_id(scene: Doc, base: str) -> str:
    """``base`` (an id made from the room, type and spot), or ``base_2``, ``base_3``...: the first no object here has,
    nor any id ``retired_ids`` names."""
    taken, retired = {e.get("id") for e in entities(scene)}, _RETIRED.get()
    candidate, n = base, 2
    while candidate in taken or candidate in retired:
        candidate = f"{base}_{n}"
        n += 1
    return candidate


def slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return value or "room"


# --- validation -----------------------------------------------------------------------------

_LOADER = SceneLoader()


def scene_errors(scene: Doc) -> list[str]:
    report = _LOADER.validate_scene(_LOADER.apply_scene_defaults(copy.deepcopy(scene)))
    return list(report.errors)


def _schema_problem(scene: Doc) -> str | None:
    """Why the runtime's strict scene schema would refuse ``scene`` (None if it accepts it)."""
    from engine.schema_validation import SchemaValidationError, validate  # noqa: PLC0415

    try:
        validate(scene, "scene.schema.json", "scene")
    except SchemaValidationError as exc:
        return str(exc)
    return None


def _checked(before: Doc, after: Doc) -> Doc:
    """Reject an edit that introduces validation errors the scene didn't already have.

    Two checks: the scene loader's (lenient, content-aware) and the strict scene schema the
    runtime loads with. Without the second, an edit could save a room that then fails to load.
    """
    new = [e for e in scene_errors(after) if e not in set(scene_errors(before))]
    if new:
        raise OpError(new[0])
    problem = _schema_problem(after)
    if problem and _schema_problem(before) is None:
        raise OpError(f"That would make the room unloadable: {problem}")
    return after


# --- entities -------------------------------------------------------------------------------


def ensure_entity_ids(scene: Doc, scene_key: str) -> Doc:
    """Give every entity a stable id (older scenes may lack them); editing needs one."""
    out = copy.deepcopy(scene)
    for entity in entities(out):
        if not entity.get("id"):
            base = make_entity_id(scene_key, str(entity.get("name") or "object"), entity.get("x", 0), entity.get("y", 0))
            entity["id"] = unique_entity_id(out, base)
    return out


def place_prefab(scene: Doc, scene_key: str, prefab: Doc, x: float, y: float, elevation: float = 0.0) -> tuple[Doc, str]:
    """A new object of a project object type (prefab), at ``(x, y)``; returns its id. In an HD-2D room
    ``elevation`` (px) puts it on a floor that far up (a platform 2 m up is 64): it stands on that floor."""
    prefab_id = str(prefab.get("id") or "object")
    out = copy.deepcopy(scene)
    entity_id = unique_entity_id(out, make_entity_id(scene_key, prefab_id, x, y))
    entity = build_prefab_entity_definition(prefab, prefab_id, x, y, out, entity_id=entity_id)
    if elevation:
        height = _number(elevation, "The height (elevation)", 0, 4000)
        if height:
            entity["elevation"] = round(height, 2)
    out.setdefault("entities", []).append(entity)
    return _checked(scene, out), entity_id


def paste_entity(scene: Doc, scene_key: str, entity: Doc, x: float, y: float) -> tuple[Doc, str]:
    """A copy of ``entity`` (from this or another room) at ``(x, y)``, with a fresh id and name."""
    if is_player_payload(entity):
        raise OpError("A room has one player; the player can't be copied.")
    if entity.get("spawn_id") or entity.get("tag") == "spawn_point":
        raise OpError("Arrival spots belong to their door; copy the door instead.")
    out = copy.deepcopy(scene)
    pasted = copy.deepcopy(entity)
    base = str(entity.get("name") or "Object")
    names, n, name = {e.get("name") for e in entities(out)}, 2, base
    while name in names:
        name, n = f"{base} {n}", n + 1
    pasted.update(name=name, x=round(float(x), 2), y=round(float(y), 2))
    pasted["id"] = unique_entity_id(out, make_entity_id(scene_key, slug(base), x, y))
    out.setdefault("entities", []).append(pasted)
    return _checked(scene, out), pasted["id"]


def set_entity_fields(scene: Doc, entity_id: str, **fields: Any) -> Doc:
    """Set top-level fields of an object (sprite, sprite_sheet, solid, scale...); None removes one.

    The scene schema checks the result, so an unknown field or a wrong type is refused.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    for name, value in fields.items():
        if name in ("id", "behaviours", "behaviour_config"):
            raise OpError(f"'{name}' has its own operations.")
        if value is None:
            entity.pop(name, None)
        else:
            entity[name] = copy.deepcopy(value)
    return _checked(scene, out)


def remove_entity(scene: Doc, entity_id: str) -> Doc:
    """Delete an object from the room."""
    find_entity(scene, entity_id)
    out = copy.deepcopy(scene)
    out["entities"] = [e for e in entities(out) if e.get("id") != entity_id]
    return out


def move_entity(scene: Doc, entity_id: str, x: float, y: float) -> Doc:
    """Move an object to ``(x, y)`` (world pixels; y points up)."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    entity["x"], entity["y"] = round(float(x), 2), round(float(y), 2)
    return out


def rename_entity(scene: Doc, entity_id: str, name: str) -> Doc:
    """Rename an object; a speaker who used the old name follows."""
    name = str(name).strip()
    if not name:
        raise OpError("A name can't be empty.")
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    old = entity.get("name")
    entity["name"] = name
    # A person called "Elder" should introduce themselves as Elder, unless the
    # speaker was deliberately set to something else.
    dialogue = _dialogue_doc(entity)
    if dialogue is not None and dialogue.get("speaker") in (None, "", old):
        dialogue["speaker"] = name
    return _checked(scene, out)


# --- behaviours -----------------------------------------------------------------------------


def behaviour_catalog() -> list[Doc]:
    """Every registered behaviour with its editable fields, for an "Add Behaviour" picker."""
    load_builtin_behaviours()
    return [
        {"name": info.name, "description": info.description, "fields": list(info.config_fields)}
        for info in sorted(list_behaviours(), key=lambda i: i.name)
    ]


def _fields(behaviour: str) -> dict[str, Doc]:
    load_builtin_behaviours()
    info = get_behaviour_info(behaviour)
    if info is None:
        raise OpError(f"Unknown behaviour '{behaviour}'.")
    return {f["name"]: f for f in info.config_fields}


def entity_behaviours(entity: Doc) -> list[str]:
    names = []
    for entry in entity.get("behaviours") or []:
        name = entry if isinstance(entry, str) else (entry.get("type") if isinstance(entry, dict) else None)
        if name:
            names.append(str(name))
    return names


# Settings a behaviour works out itself when they are not set, so add_behaviour never writes their defaults (#651):
# Health starts full (hp), the player's Health and Combat take max_hp and damage from the player's stats.
# A ParticleEmitter's angle_deg: set, it aims the emitter (unset sprays every way).
DERIVED_WHEN_UNSET: dict[str, frozenset[str]] = {"Health": frozenset({"hp", "max_hp"}), "Combat": frozenset({"damage"}),
                                                 "ParticleEmitter": frozenset({"angle_deg"})}


def add_behaviour(scene: Doc, entity_id: str, behaviour: str) -> Doc:
    """Give an object a behaviour (see list_behaviours), with that behaviour's default settings (but none of
    DERIVED_WHEN_UNSET's: those stay unset until the creator sets them)."""
    fields = _fields(behaviour)
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if behaviour in entity_behaviours(entity):
        raise OpError(f"This object already has {behaviour}.")
    entity.setdefault("behaviours", []).append(behaviour)
    config = entity.setdefault("behaviour_config", {}).setdefault(behaviour, {})
    derived = DERIVED_WHEN_UNSET.get(behaviour, frozenset())
    for name, spec in fields.items():
        if name not in config and name not in derived and spec.get("default") is not None:
            config[name] = copy.deepcopy(spec["default"])
    return _checked(scene, out)


def remove_behaviour(scene: Doc, entity_id: str, behaviour: str) -> Doc:
    """Take a behaviour (and its settings) off an object."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if behaviour not in entity_behaviours(entity):
        raise OpError(f"This object doesn't have {behaviour}.")
    entity["behaviours"] = [b for b in entity.get("behaviours") or [] if (b if isinstance(b, str) else b.get("type")) != behaviour]
    (entity.get("behaviour_config") or {}).pop(behaviour, None)
    return out


def coerce_field(spec: Doc, value: Any) -> Any:
    kind = spec.get("type")
    try:
        if kind == "bool":
            return value if isinstance(value, bool) else str(value).strip().lower() in {"1", "true", "yes", "on"}
        if kind == "int":
            return int(float(value))
        if kind == "float":
            return float(value)
        if kind == "string":
            return str(value)
        if kind == "array" and isinstance(value, str):
            text = value.strip()
            if text.startswith(("[", "{")):  # structured (JSON) text
                return json.loads(text)
            if is_point_list(spec):
                return points_from_text(text)
            return [part.strip() for part in text.split(",") if part.strip()]  # "a, b" -> ["a", "b"]
    except (TypeError, ValueError) as exc:
        raise OpError(f"'{spec.get('name')}' needs a {kind}, not '{value}'.") from exc
    return value


def is_point_list(spec: Doc) -> bool:
    """A setting that is a list of {x, y} points (patrol waypoints and the like)."""
    return spec.get("type") == "array" and "{x,y}" in str(spec.get("description", "")).replace(" ", "")


def points_from_text(text: str) -> list[Doc]:
    """``"100,200; 300,200"`` -> ``[{"x": 100, "y": 200}, {"x": 300, "y": 200}]`` (any separators between numbers)."""
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text)]
    if len(numbers) % 2:
        raise OpError("Write points as x,y pairs, like: 100,200; 300,200")
    return [{"x": numbers[i], "y": numbers[i + 1]} for i in range(0, len(numbers), 2)]


def points_text(value: Any) -> str:
    return "; ".join(f"{p.get('x', 0):g},{p.get('y', 0):g}" for p in value or [] if isinstance(p, dict))


def set_behaviour_param(scene: Doc, entity_id: str, behaviour: str, param: str, value: Any) -> Doc:
    """Set one setting of one of the object's behaviours (checked against the behaviour's fields)."""
    fields = _fields(behaviour)
    if param not in fields:
        raise OpError(f"{behaviour} has no setting called '{param}'.")
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if behaviour not in entity_behaviours(entity):
        raise OpError(f"This object doesn't have {behaviour}.")
    was_blocking = behaviour == "WaterSurface" and _water_blocks((entity.get("behaviour_config") or {}).get(behaviour))
    entity.setdefault("behaviour_config", {}).setdefault(behaviour, {})[param] = coerce_field(fields[param], value)
    if behaviour == "SoundEmitter":  # a sound's settings too (Milestone 21B)
        from engine.sound_emitters import EmitterError, parse_emitter  # noqa: PLC0415

        try:
            parse_emitter(entity["behaviour_config"][behaviour])
        except EmitterError as exc:
            raise OpError(str(exc)) from exc
    if behaviour == "SurfaceFX":  # footstep effects: checked as the game reads them
        from engine.surface_fx import SurfaceFxError, parse_settings  # noqa: PLC0415

        try:
            parse_settings(entity["behaviour_config"][behaviour])
        except SurfaceFxError as exc:
            raise OpError(str(exc)) from exc
    if behaviour == "WaterSurface":  # water's settings are checked as the game reads them (Milestone 19A)
        from engine.water import WaterError, parse_water  # noqa: PLC0415

        try:
            water = parse_water(entity["behaviour_config"][behaviour])
        except WaterError as exc:
            raise OpError(str(exc)) from exc
        _sync_water_solid(entity, water, was_blocking)  # (R4B: blocking or not, as set_water makes it)
    return _checked(scene, out)


# --- dialogue -------------------------------------------------------------------------------


def _dialogue_doc(entity: Doc) -> Doc | None:
    config = (entity.get("behaviour_config") or {}).get("Dialogue")
    if not isinstance(config, dict):
        return None
    dialogue = config.get("dialogue")
    return dialogue if isinstance(dialogue, dict) else None


def dialogue_text(entity: Doc) -> str:
    """The first thing a person says (the dialogue's start node)."""
    dialogue = _dialogue_doc(entity) or {}
    nodes = dialogue.get("nodes") or {}
    node = nodes.get(dialogue.get("start") or "root") or {}
    if isinstance(node, dict) and node.get("text") is not None:
        return str(node["text"])
    lines = ((entity.get("behaviour_config") or {}).get("Dialogue") or {}).get("dialogue_lines")
    return "\n".join(str(line) for line in lines) if isinstance(lines, list) else ""


def set_dialogue_text(scene: Doc, entity_id: str, text: str) -> Doc:
    """Set what the object says first (its conversation's opening line), creating the conversation if needed."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if "Dialogue" not in entity_behaviours(entity):
        entity.setdefault("behaviours", []).append("Dialogue")
    config = entity.setdefault("behaviour_config", {}).setdefault("Dialogue", {})
    dialogue: Doc | None = config.get("dialogue") if isinstance(config.get("dialogue"), dict) else None
    if dialogue is None:
        dialogue = config["dialogue"] = {"speaker": entity.get("name") or "", "start": "root", "nodes": {}}
    start = str(dialogue.setdefault("start", "root"))
    nodes = dialogue.setdefault("nodes", {})
    if start not in nodes and start in _lines_had(str(entity_id)):  # (#462 R3: a line made, not one back)
        start = dialogue["start"] = _new_line_id(nodes, str(entity_id))
    nodes.setdefault(start, {})["text"] = str(text)
    config.pop("dialogue_lines", None)  # the node graph is now the source of truth
    return _checked(scene, out)


# --- rooms and doors ------------------------------------------------------------------------


def world_rooms(world: Doc) -> list[tuple[str, str, str]]:
    """``(key, label, path)`` for every room registered in the world, start room first."""
    scenes = world.get("scenes") or {}
    rows = [(k, str(v.get("label") or k), str(v.get("path") or "")) for k, v in scenes.items() if isinstance(v, dict)]
    start = world.get("start_scene")
    return sorted(rows, key=lambda row: (row[0] != start, row[1].lower()))


def start_room(world: Doc) -> str | None:
    """The room a new game starts in, as the game finds it (``engine.world_controller``): the world's
    ``start_scene``, else its older ``initial_scene_key``, else its first room tagged "start"; None when that names no
    room of the world (the game then starts at its ``config.json``'s ``start_scene`` path)."""
    listed = world.get("scenes")
    scenes: Doc = listed if isinstance(listed, dict) else {}
    key = world.get("start_scene") or world.get("initial_scene_key")
    if not key:
        key = next((k for k, v in scenes.items() if isinstance(v, dict) and "start" in (v.get("tags") or [])), None)
    return str(key) if key and isinstance(scenes.get(key), dict) and scenes[key].get("path") else None


def set_start_room(world: Doc, key: Any) -> Doc:
    """The room a new game starts in (Milestone 23D): the world's ``start_scene`` set to ``key``, one of its rooms
    (``world_rooms``' keys). Nothing else changes: the rooms keep their order, keys and files, and a save made in a
    game goes on loading the room it was made in."""
    listed = world.get("scenes")
    scenes: Doc = listed if isinstance(listed, dict) else {}
    if not isinstance(key, str) or not isinstance(scenes.get(key), dict) or not scenes[key].get("path"):
        raise OpError(f"There's no room {key!r} in this world (its rooms: {', '.join(k for k, _l, _p in world_rooms(world))}).")
    out = copy.deepcopy(world)
    out["start_scene"] = key
    return out


# --- a room's music (Milestone 23D; M21A's semantics: docs/audio.md) ------------------------------------------------

MUSIC_MODES = ("continue", "silence", "track")


def room_music(scene: Doc) -> Doc:
    """The room's music as Studio shows it: ``mode`` "continue" (no ``settings.music``: the music playing carries
    on, a track or silence), "silence" (``"music": null`` or ``""``: it stops, or fades out) or "track" (``path``: that
    file plays, or carries on if it is already playing); "continue" also for a setting the game ignores (``error``)."""
    raw = scene.get("settings")
    settings: Doc = raw if isinstance(raw, dict) else {}
    if "music" not in settings:
        return {"mode": "continue", "path": ""}
    music = settings["music"]
    if music is None or music == "":
        return {"mode": "silence", "path": ""}
    if isinstance(music, str):
        return {"mode": "track", "path": music}
    return {"mode": "continue", "path": "", "error": f"its music setting {music!r} isn't a file: the game ignores it"}


def set_room_music(scene: Doc, mode: Any, path: Any = "") -> Doc:
    """The room's music as it is entered: ``mode`` "continue" (the ``music`` setting taken away: the music playing
    carries on), "silence" (``"music": null``) or "track" with ``path``, a project file (.wav, .ogg or .mp3, relative
    to the project, forward slashes). The same file as the room before keeps playing on entry, uninterrupted."""
    from engine.sound_emitters import SOUND_FILES  # noqa: PLC0415

    if mode not in MUSIC_MODES:
        raise OpError(f"A room's music is one of {', '.join(MUSIC_MODES)} (got {mode!r}).")
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if mode == "track":
        rel = str(path or "").strip().replace(chr(92), "/")
        if not rel:
            raise OpError("Choose the track this room plays.")
        if rel.startswith("/") or ":" in rel or ".." in rel.split("/"):
            raise OpError(f"A room's music is a file inside the project, e.g. assets/music/theme.ogg (got {path!r}).")
        if posixpath.splitext(rel)[1].lower() not in SOUND_FILES:
            raise OpError(f"A room's music is a .wav, .ogg or .mp3 file (got {path!r}).")
        out.setdefault("settings", {})["music"] = rel
    elif mode == "silence":
        out.setdefault("settings", {})["music"] = None
    elif settings:
        settings.pop("music", None)
    return _checked(scene, out)


def new_room(world: Doc, label: str, scenes_dir: str, player_template: Doc | None,
             retired: Collection[str] = ()) -> tuple[Doc, Doc, str, str]:
    """Create a room document and register it. Returns ``(world, scene, key, path)``. Its key is none of the world's
    and none of ``retired`` (keys a room had before, which an undo could bring back or a stale proposal still name:
    #462 S4), so a new room is never mistaken for an earlier one with the same name."""
    label = str(label).strip()
    if not label:
        raise OpError("A room needs a name.")
    existing = world.get("scenes") or {}
    if any(str(v.get("label", "")).lower() == label.lower() for v in existing.values() if isinstance(v, dict)):
        raise OpError(f"There is already a room called '{label}'.")
    key, n = slug(label), 2
    while key in existing or key in retired:
        key, n = f"{slug(label)}_{n}", n + 1
    path = f"{scenes_dir.rstrip('/')}/{key}.json"
    scene: Doc = {"name": label, "schema_version": 1, "version": 1, "entities": []}
    if player_template is not None:
        player = copy.deepcopy(player_template)
        player["x"], player["y"] = 128.0, 128.0
        player["id"] = make_entity_id(key, "player", 128, 128)
        scene["entities"].append(player)
    out = copy.deepcopy(world)
    out.setdefault("scenes", {})[key] = {"label": label, "path": path, "tags": []}
    return out, _checked({"entities": []}, scene), key, path


def link_rooms(
    scene_a: Doc, key_a: str, label_a: str, at_a: tuple[float, float],
    scene_b: Doc, key_b: str, label_b: str, at_b: tuple[float, float],
    player: Doc | None = None,
) -> tuple[Doc, Doc]:
    """Add a walk-in door in each room leading to the other, each with an arrival spot beside it where ``player``
    (the game's player definition; by default each room's own player object) stands clear of walls."""
    if key_a == key_b:
        raise OpError("A door has to lead to a different room.")
    out_a, out_b = copy.deepcopy(scene_a), copy.deepcopy(scene_b)
    _add_door(out_a, key_a, at_a, to_key=key_b, to_label=label_b, arrive_as=f"from_{key_b}", player=player)
    _add_door(out_b, key_b, at_b, to_key=key_a, to_label=label_a, arrive_as=f"from_{key_a}", player=player)
    return _checked(scene_a, out_a), _checked(scene_b, out_b)


def _add_door(scene: Doc, key: str, at: tuple[float, float], *, to_key: str, to_label: str, arrive_as: str,
              player: Doc | None = None) -> None:
    x, y = float(at[0]), float(at[1])
    spawn_into_target = f"from_{key}"
    door = {
        "id": unique_entity_id(scene, make_entity_id(key, f"door_to_{to_key}", x, y)),
        "name": f"Door to {to_label}",
        "tag": "door",
        "x": x,
        "y": y,
        "sprite": DOOR_SPRITE,
        "behaviours": ["SceneTransition"],
        "behaviour_config": {
            "SceneTransition": {
                "target_scene": to_key,
                "spawn_id": spawn_into_target,
                "trigger_on_touch": True,
                "target_tag": "player",
                "allow_interact": False,
            }
        },
    }
    scene.setdefault("entities", []).append(door)
    ax, ay = _arrival_spot(scene, x, y, player)
    scene["entities"].append({
        "id": unique_entity_id(scene, make_entity_id(key, f"arrival_{to_key}", ax, ay)),
        "name": f"Arrival from {to_label}",
        "tag": "spawn_point",
        "spawn_id": arrive_as,
        "x": ax,
        "y": ay,
    })



def _arrival_spot(scene: Doc, x: float, y: float, player: Doc | None = None) -> tuple[float, float]:
    """Where a player coming through the door appears: the nearest spot on the map where the player's collider
    is clear of walls and solid objects, below the door first, then above, right and left, 96 px away and then a
    tile further each time (a door near the bottom edge put arrivals in the void; one above a wall put them in it,
    stuck). With no clear spot, the first on the map at 96 px, with a warning. Rooms without a map keep below."""
    info = map_info(scene)
    if info is None:
        return x + ARRIVAL_OFFSET[0], y + ARRIVAL_OFFSET[1]
    w, h = info["width"] * info["tilewidth"], info["height"] * info["tileheight"]
    margin = max(info["tilewidth"], info["tileheight"])  # keep clear of the border walls
    box = player_box(player or primary_player_payload(entities(scene)))
    grid = build_nav_grid_from_scene_payload(scene)  # (once: up to 24 spots are tried)
    first: tuple[float, float] | None = None
    for ring in range(6):
        d = -ARRIVAL_OFFSET[1] + ring * margin
        for dx, dy in ((0.0, -d), (0.0, d), (d, 0.0), (-d, 0.0)):
            ax, ay = x + dx, y + dy
            if not (margin <= ax <= w - margin and margin <= ay <= h - margin):
                continue
            first = first or ((ax, ay) if ring == 0 else None)
            if _clear_for(scene, box, ax, ay, grid):
                return ax, ay
    _LOG.warning("No clear arrival spot near the door at (%s, %s): the player may arrive in a wall.", x, y)
    return first or (x + ARRIVAL_OFFSET[0], y + ARRIVAL_OFFSET[1])


def player_box(player: Doc | None) -> tuple[float, float, float, float]:
    """The player's collider as the game builds it, ``(w, h, offset_x, offset_y)`` from its centre: an automatic
    footprint is the feet of its picture, whose size is its Animator's starting frame times ``scale`` (the game's
    sprite), or 32x32 when the document doesn't say (a plain picture: its file isn't read here)."""
    player = player or {}
    animator: Doc = (player.get("behaviour_config") or {}).get("Animator") or {}
    raw = animator.get("animations")
    clips: Doc = raw if isinstance(raw, dict) else {}
    clip = (clips.get(str(animator.get("animation_state"))) or clips.get(str(animator.get("idle_clip")))
            or next(iter(clips.values()), None))
    try:
        scale = float(player.get("scale") or 1.0)
        size = (float(clip["frame_width"]) * scale, float(clip["frame_height"]) * scale) if clip else None
    except (KeyError, TypeError, ValueError):
        size = None
    return _collider_box(collider_of(player, size), size)


def _collider_box(c: Doc, size: tuple[float, float] | None) -> tuple[float, float, float, float]:
    if c["kind"] == "box":
        return c["w"], c["h"], c["offset_x"], c["offset_y"]
    if c["kind"] == "circle":
        return 2 * c["r"], 2 * c["r"], c["offset_x"], c["offset_y"]
    pw, ph = size or (32.0, 32.0)
    return pw, ph, 0.0, 0.0


def _clear_for(scene: Doc, box: tuple[float, float, float, float], x: float, y: float, grid: NavGrid | None) -> bool:
    """Whether a collider ``box`` (as player_box gives it) standing at ``x, y`` overlaps no wall tile of ``grid`` (the
    room's, build_nav_grid_from_scene_payload) and no solid object (the game's strict overlap: touching is clear).
    Only the room's in-scene wall tiles and solid objects count, not an external map file's tiles or HD-2D structures."""
    me = Aabb(x + box[2], y + box[3], box[0], box[1])
    if grid is not None:
        tw, th = grid.tile_w, grid.tile_h
        for col in range(int(me.left // tw), math.ceil(me.right / tw)):
            for up in range(int(me.bottom // th), math.ceil(me.top / th)):  # rows counted from the bottom
                cell = (col, grid.height - 1 - up)
                if grid.in_bounds(cell) and grid.to_index(cell) in grid.blocked:
                    return False
    for e in entities(scene):
        if e.get("solid") and e.get("tag") != "player":
            # ponytail: a solid object's plain picture counts as 32x32 (its file isn't read here)
            ow, oh, ox, oy = _collider_box(collider_of(e), None)
            if me.intersection(Aabb(float(e.get("x", 0)) + ox, float(e.get("y", 0)) + oy, ow, oh)):
                return False
    return True

# --- maps -----------------------------------------------------------------------------------


def map_info(scene: Doc) -> Doc | None:
    """``{width, height, tilewidth, tileheight, layers: {id: tiles}}`` for a room with a map."""
    tilemap = scene.get("tilemap")
    if not isinstance(tilemap, dict) or not isinstance(tilemap.get("tile_layers"), list):
        return None
    layers = {str(layer.get("id")): list(layer.get("tiles") or []) for layer in tilemap["tile_layers"] if isinstance(layer, dict)}
    return {
        "width": int(tilemap["width"]), "height": int(tilemap["height"]),
        "tilewidth": int(tilemap["tilewidth"]), "tileheight": int(tilemap["tileheight"]), "layers": layers,
    }


def map_file_paths(scene_path: str) -> tuple[str, str]:
    """``(project-relative, scene-relative)`` path of a room's map file: ``<pack>/maps/<room>.json``."""
    scene_path = scene_path.replace("\\", "/")
    scene_dir = posixpath.dirname(scene_path)
    name = posixpath.splitext(posixpath.basename(scene_path))[0]
    project_rel = posixpath.join(posixpath.dirname(scene_dir), "maps", f"{name}.json")
    return project_rel, posixpath.relpath(project_rel, scene_dir)


def map_skeleton(map_project_path: str, width: int, height: int, tile: int = TILE_SIZE,
                 tilesets: list[tuple[str, int]] | None = None) -> Doc:
    """The Tiled-format map file for a room: size, tilesets and empty layers (tiles live in the scene).

    ``tilesets`` is ``[(project-relative tileset file, firstgid)]``; the starter tileset by default.
    """
    here = posixpath.dirname(map_project_path)
    return {
        "type": "map", "orientation": "orthogonal", "renderorder": "right-down", "infinite": False,
        "width": width, "height": height, "tilewidth": tile, "tileheight": tile,
        "tilesets": [{"firstgid": gid, "source": posixpath.relpath(src, here)}
                     for src, gid in (tilesets or [(TILESET_SOURCE, 1)])],
        "layers": [
            {"name": name, "type": "tilelayer", "width": width, "height": height, "x": 0, "y": 0,
             "opacity": 1, "visible": True, "data": [0] * (width * height)}
            for name, _z, _collision in MAP_LAYERS
        ],
    }


def add_map(scene: Doc, scene_path: str, *, width: int, height: int, ground: int = 0, border: int = 0,
            tilesets: list[tuple[str, int]] | None = None) -> tuple[Doc, str, Doc]:
    """Give a room a map. Returns ``(scene, map file path, map file document)``."""
    if map_info(scene) is not None:
        raise OpError("This room already has a map.")
    if width < 4 or height < 4 or width > 256 or height > 256:
        raise OpError("A map must be between 4 and 256 tiles on each side.")
    project_rel, scene_rel = map_file_paths(scene_path)
    walls = [0] * (width * height)
    if border:
        for col in range(width):
            walls[col] = walls[(height - 1) * width + col] = border
        for row in range(height):
            walls[row * width] = walls[row * width + width - 1] = border
    tiles = {GROUND: [ground] * (width * height), WALLS: walls, OVERHEAD: [0] * (width * height)}
    out = copy.deepcopy(scene)
    out["tilemap"] = {
        "path": scene_rel, "width": width, "height": height, "tilewidth": TILE_SIZE, "tileheight": TILE_SIZE,
        "collision_layer_id": WALLS,
        "tile_layers": [
            {"id": name, "z": z, "draw": True, "collision": collision, "tiles": tiles[name]}
            for name, z, collision in MAP_LAYERS
        ],
    }
    return _checked(scene, out), project_rel, map_skeleton(project_rel, width, height, tilesets=tilesets)


def resize_map(scene: Doc, width: int, height: int) -> Doc:
    """The room with its map resized; rows and columns are added or cut at the top and right.

    Everything already painted, and every object, keeps its place in the world (the
    world's origin is the map's bottom-left corner).
    """
    if not (4 <= int(width) <= 256 and 4 <= int(height) <= 256):
        raise OpError("A map must be between 4 and 256 tiles on each side.")
    out = copy.deepcopy(scene)
    tilemap = out.get("tilemap")
    if not isinstance(tilemap, dict) or not isinstance(tilemap.get("tile_layers"), list):
        raise OpError("This room has no map yet.")
    old_w, old_h, new_w, new_h = int(tilemap["width"]), int(tilemap["height"]), int(width), int(height)
    shift = new_h - old_h  # rows gained (or lost) at the top
    for layer in tilemap["tile_layers"]:
        old = list(layer.get("tiles") or [0] * (old_w * old_h))
        new = [0] * (new_w * new_h)
        for row in range(old_h):
            if 0 <= row + shift < new_h:
                for col in range(min(old_w, new_w)):
                    new[(row + shift) * new_w + col] = old[row * old_w + col] if row * old_w + col < len(old) else 0
        layer["tiles"] = new
    tilemap["width"], tilemap["height"] = new_w, new_h
    return _checked(scene, out)


def map_size_for(scene: Doc, minimum: tuple[int, int] = (24, 16)) -> tuple[int, int]:
    """A map size (in tiles) that covers every object in the room, with a margin."""
    xs = [float(e.get("x", 0)) for e in entities(scene)] or [0.0]
    ys = [float(e.get("y", 0)) for e in entities(scene)] or [0.0]
    width = max(minimum[0], int(max(xs) // TILE_SIZE) + 4)
    height = max(minimum[1], int(max(ys) // TILE_SIZE) + 4)
    return width, height


def cell_at(info: Doc, x: float, y: float) -> tuple[int, int] | None:
    """The ``(col, row)`` under a world point, or None outside the map. Row 0 is the top row."""
    col = int(x // info["tilewidth"])
    row = int((info["height"] * info["tileheight"] - y) // info["tileheight"])
    if 0 <= col < info["width"] and 0 <= row < info["height"]:
        return col, row
    return None


def cell_center(info: Doc, col: int, row: int) -> tuple[float, float]:
    return ((col + 0.5) * info["tilewidth"], info["height"] * info["tileheight"] - (row + 0.5) * info["tileheight"])


def _map_layer(out: Doc, layer: str) -> tuple[list[int], TilemapDims]:
    tilemap = out.get("tilemap")
    if not isinstance(tilemap, dict) or not isinstance(tilemap.get("tile_layers"), list):
        raise OpError("This room has no map yet.")
    dims = TilemapDims(int(tilemap["width"]), int(tilemap["height"]))
    known = {name: (z, collision) for name, z, collision in MAP_LAYERS}
    if layer in known and not any(isinstance(e, dict) and e.get("id") == layer for e in tilemap["tile_layers"]):
        z, collision = known[layer]  # e.g. OVERHEAD on a map made before that layer existed
        tilemap["tile_layers"].append({"id": layer, "z": z, "draw": True, "collision": collision,
                                       "tiles": [0] * (dims.width * dims.height)})
    try:
        return ensure_tiles_array(get_layer_by_id(tilemap["tile_layers"], layer), dims=dims), dims
    except KeyError as exc:
        raise OpError(f"This map has no '{layer}' layer.") from exc


def paint_tiles(scene: Doc, layer: str, cells: Iterable[tuple[int, int]], tile: int | list[list[int]],
                anchor: tuple[int, int] = (0, 0)) -> Doc:
    """Set ``cells`` on ``layer`` to ``tile`` (0 clears them). Cells outside the map are ignored.

    ``tile`` may be a stamp, rows of gids: each cell then gets the stamp tile at its offset
    from ``anchor``, repeating, so any shape painted with a stamp tiles it seamlessly.
    """
    stamp = tile if isinstance(tile, list) else [[int(tile)]]
    out = copy.deepcopy(scene)
    tiles, dims = _map_layer(out, layer)
    for col, row in cells:
        if 0 <= col < dims.width and 0 <= row < dims.height:
            line = stamp[(row - anchor[1]) % len(stamp)]
            set_tile(tiles, dims=dims, x=col, y=row, tile=int(line[(col - anchor[0]) % len(line)]))
    return _checked(scene, out)


def rect_cells(a: tuple[int, int], b: tuple[int, int]) -> list[tuple[int, int]]:
    """Every cell of the rectangle with corners ``a`` and ``b`` (inclusive), row by row."""
    (c0, c1), (r0, r1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
    return [(c, r) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]


def fill_cells(scene: Doc, layer: str, start: tuple[int, int]) -> list[tuple[int, int]]:
    """The area a fill at ``start`` covers: connected cells holding the same tile on ``layer``.

    On the ground layer the fill also stops at walls, so filling a walled room's floor
    stays inside the room, as it looks on screen.
    """
    info = map_info(scene)
    if info is None:
        raise OpError("This room has no map yet.")
    width, height = info["width"], info["height"]
    if not (0 <= start[0] < width and 0 <= start[1] < height):
        return []
    empty = [0] * (width * height)
    tiles = info["layers"].get(layer) or empty
    walls = info["layers"].get(WALLS) or empty
    # On the ground layer a cell's key also says whether a wall stands on it.
    keys = [tile * 2 + (bool(wall) if layer == GROUND else 0) for tile, wall in zip(tiles, walls)]
    col, row = start
    found = flood_fill_indices(keys, width, height, col, row, keys[row * width + col], max_tiles=width * height)
    return [(i % width, i // width) for i in sorted(found)]


# --- tilesets (Tiled tileset files that the map files reference) ---------------------------


def tileset_document(name: str, image_file: str, image_width: int, image_height: int, tile: int = TILE_SIZE) -> Doc:
    """A Tiled tileset file for an image of ``tile``-sized tiles next to it."""
    columns, rows = image_width // tile, image_height // tile
    if columns < 1 or rows < 1:
        raise OpError(f"The image is smaller than one {tile} px tile.")
    return {"type": "tileset", "name": name, "image": image_file, "imagewidth": image_width,
            "imageheight": image_height, "tilewidth": tile, "tileheight": tile, "columns": columns,
            "tilecount": columns * rows, "margin": 0, "spacing": 0}


def map_tilesets(map_doc: Doc, map_project_path: str) -> list[tuple[str, int]]:
    """``[(project-relative tileset file, firstgid)]`` a map file references, in order."""
    here = posixpath.dirname(map_project_path)
    return [(posixpath.normpath(posixpath.join(here, str(e["source"]))), int(e.get("firstgid", 1)))
            for e in map_doc.get("tilesets") or [] if isinstance(e, dict) and e.get("source")]


def with_tileset(map_doc: Doc, map_project_path: str, tileset_project_path: str, tile_counts: dict[str, int]) -> Doc:
    """``map_doc`` also referencing a tileset, after the ones it has, so existing tile ids keep their meaning.

    ``tile_counts`` maps a project-relative tileset file to its tile count.
    """
    current = map_tilesets(map_doc, map_project_path)
    out = copy.deepcopy(map_doc)
    if any(src == posixpath.normpath(tileset_project_path) for src, _ in current):
        return out
    next_gid = max([gid + int(tile_counts.get(src, 0)) for src, gid in current] or [1])
    out["tilesets"] = list(out.get("tilesets") or []) + [
        {"firstgid": next_gid, "source": posixpath.relpath(tileset_project_path, posixpath.dirname(map_project_path))}]
    return out


# =============================================================================================
# Visual event authoring (Milestone 5): pictures, animation, collision, conversations,
# conditions and trigger zones. Each maps a plain idea ("Show when", "Requires flag") onto
# the runtime's existing data: Animator clips, the Dialogue graph, ConditionalActivator,
# PictureByFlags, components.collider and TriggerVolume.
# =============================================================================================

_UNSET: Any = object()


# --- environmental particles (Milestone 18A) ---------------------------------------------------------------------

def set_particles(scene: Doc, effects: Any) -> Doc:
    """The room's environmental particles (``settings.particles``; engine.scene_particles): a list of up to 4 effects
    such as ``[{"preset": "rain", "count": 3000, "wind": [1.0, 0.0]}]``. An empty list (or None) removes them.
    HD-2D rooms draw them in their 3D world; 2D rooms over their map. Checked as the game reads them.

    Each effect: ``preset`` ("rain", "snow" or "wind": windborne leaves), and optionally ``count`` (0-20000),
    ``speed`` (0-5, times the preset's fall or drift), ``wind`` ([east, north] m/s, each -30..30), ``gust`` (0-1),
    ``lifetime`` (0.5-60 s, how long a leaf is seen), ``seed`` (a whole number: another pattern), ``area``
    ([across 4-120, along 4-120, high 1-40] m about the camera), ``opacity`` (0-1), ``enabled`` (true/false),
    ``show_when`` (``{"require_flags": [...], "forbid_flags": [...]}``, as a structure's: shown only while the game's
    flags allow, followed live; rain's weather sound with it)."""
    from engine.scene_particles import SceneParticlesError, parse_particles  # noqa: PLC0415

    try:
        parse_particles(effects)
    except SceneParticlesError as exc:
        raise OpError(str(exc)) from exc
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if effects:
        out.setdefault("settings", {})["particles"] = copy.deepcopy(list(effects))
    elif settings:
        settings.pop("particles", None)
    return _checked(scene, out)


def set_weather_exposure(scene: Doc, exposure: Any) -> Doc:
    """Whether the room is out in the weather (``settings.weather_exposure``): "outdoor" (the default: rain and snow
    show, landing on its ground and structures) or "indoor" (no rain or snow, whatever asks; other particles the
    room asks for, such as windborne leaves, still show)."""
    from engine.scene_particles import SceneParticlesError, parse_exposure  # noqa: PLC0415

    try:
        parse_exposure(exposure)
    except SceneParticlesError as exc:
        raise OpError(str(exc)) from exc
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if exposure == "indoor":
        out.setdefault("settings", {})["weather_exposure"] = "indoor"
    elif settings:
        settings.pop("weather_exposure", None)
    return _checked(scene, out)


def set_wet_ground(scene: Doc, wet: bool) -> Doc:
    """Whether the room's ground is wet without rain, after the rain (``settings.wet_ground``): footprints of
    characters with SurfaceFX are wet prints on stone, wood, earth, sand and snow. Rain falling wets it anyway."""
    if not isinstance(wet, bool):
        raise OpError(f"wet must be true or false (got {wet!r})")
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if wet:
        out.setdefault("settings", {})["wet_ground"] = True
    elif settings:
        settings.pop("wet_ground", None)
    return _checked(scene, out)


def set_room_name_card(scene: Doc, enabled: Any = None, text: Any = "") -> Doc:
    """The room-name card on entering this room (``settings.room_name_card``): ``enabled`` true shows it here (with
    ``text``, else the room's world label or file name), false never here, None (the default) as the project config
    ``room_name_card`` says. Its other settings in the room (seconds_in, hold, seconds_out, first_visit_only) are kept
    while it stays on."""
    from engine.room_name_card import KEY, CardError, check  # noqa: PLC0415

    if enabled is not None and not isinstance(enabled, bool):
        raise OpError(f"enabled must be true, false or null (got {enabled!r})")
    if not isinstance(text, str):
        raise OpError(f"text must be a string (got {text!r})")
    if text.strip() and enabled is not True:
        raise OpError("A room's card text needs enabled true.")
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if enabled is None:
        if settings:
            settings.pop(KEY, None)
        return _checked(scene, out)
    card: Any = False
    if enabled:
        old = (settings or {}).get(KEY)
        card = {k: v for k, v in (old if isinstance(old, dict) else {}).items() if k != "text"}
        if text.strip():
            card["text"] = text.strip()
        card = card or True
    try:
        check(card, room=True)
    except CardError as exc:
        raise OpError(str(exc)) from exc
    out.setdefault("settings", {})[KEY] = card
    return _checked(scene, out)


# --- water surfaces (Milestone 19A) -----------------------------------------------------------------------------

def water_of(entity: Doc) -> Doc | None:
    """The object's water (``WaterSurface``) as its settings complete from its preset, colour as "#rrggbb"; None if
    it isn't water."""
    from engine.water import CLASSIC, PRESETS, WaterError, colour_hex, parse_water  # noqa: PLC0415

    config = (entity.get("behaviour_config") or {}).get("WaterSurface")
    if "WaterSurface" not in entity_behaviours(entity):
        return None
    error = None
    try:
        w = parse_water(config if isinstance(config, dict) else {})
    except WaterError as exc:  # hand-edited into something the game can't use: shown as its preset, with the reason
        error = str(exc)
        w = PRESETS.get(str((config or {}).get("preset")), PRESETS["puddle"]) if isinstance(config, dict) else PRESETS["puddle"]
    out: Doc = {"preset": w.preset, "width": w.width, "height": w.height, "colour": colour_hex(w.colour),
                "opacity": w.opacity, "shape": w.shape, "waves": w.waves, "reflection": w.reflection,
                "rain_ripples": w.rain_ripples, "walkable": w.walkable, "step_sound": w.step_sound,
                "rotation": w.rotation, "seed": w.seed, "passable": w.passable, "wade_depth": w.wade_depth}
    if w.preset not in CLASSIC:  # Stage 19B's material
        out.update(shore=w.shore, shore_width=w.shore_width, deep_colour=colour_hex(w.deep_colour), depth=w.depth,
                   ripples=w.ripples)
    if error:
        out["error"] = error
    return out


def set_water(scene: Doc, entity_id: str, *, preset: Any = _UNSET, width: Any = _UNSET, height: Any = _UNSET,
              colour: Any = _UNSET, opacity: Any = _UNSET, shape: Any = _UNSET, waves: Any = _UNSET,
              reflection: Any = _UNSET, rain_ripples: Any = _UNSET, walkable: Any = _UNSET,
              step_sound: Any = _UNSET, rotation: Any = _UNSET, seed: Any = _UNSET, shore: Any = _UNSET,
              shore_width: Any = _UNSET, deep_colour: Any = _UNSET, depth: Any = _UNSET, ripples: Any = _UNSET,
              passable: Any = _UNSET, wade_depth: Any = _UNSET) -> Doc:
    """Make the object a water surface, or change it: ``preset`` "muddy_puddle" (shallow and brown, a ring of wet mud),
    "natural_pond" (an irregular pond, a grassy earth bank, clear shallows and a deep middle), "stone_pool" (lined with
    stones) or Stage 19A's simple "puddle" and "pond" (no bank); ``width``/``height`` (px, 8-8192); ``shape``
    ("ellipse", "rect" or "natural": irregular, ``seed`` 1-9999 picking which); ``rotation`` (degrees); ``colour``
    (its shallow colour, "#rrggbb"); ``opacity`` (0.05-1); ``waves`` and ``reflection`` (0-1); ``rain_ripples`` (true:
    the room's rain rings it); ``walkable`` (false: it blocks movement, made solid with a box round it);
    ``step_sound`` (a sound file played on each step through it, "" none); and, for the three new presets only,
    ``shore`` ("none", "mud", "grass" or "stone"), ``shore_width`` (px, 0-64), ``deep_colour`` ("#rrggbb"), ``depth``
    (0-1: how soon it gets deep away from its edge) and ``ripples`` (0-1: how strongly rain and footsteps ring it).
    ``passable`` (R4B: how characters may go into it, whatever it looks like): "auto" (by ``walkable``, as before),
    "wade" (waded up to ``wade_depth`` m over the floor, 0.1-1.5: with the sculpted ground as its shore, the depth of
    its water there; on flat ground, or in a 2D room, which has no depth, simply walked) or "block" (not entered: in
    an HD-2D room that walks its floors in 3D, exactly where its water is, a bridge over it dry; elsewhere, and for
    other movers, by the box round it).
    Only what is given changes; a preset given anew starts from that preset's look (its size kept unless given). In
    an HD-2D room the object's elevation is the water's level; ``set_water_reflections`` sets how the room's water
    mirrors."""
    from engine.water import LOOK_19B, WaterError, parse_water  # noqa: PLC0415

    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    config = _behaviour_config(entity, "WaterSurface", create=True)
    assert config is not None
    was_blocking = _water_blocks(config)
    if preset is not _UNSET and preset != config.get("preset"):
        from engine.water import PRESETS  # noqa: PLC0415

        for key in ("colour", "opacity", "shape", "waves", "reflection", "seed", *LOOK_19B):  # the new preset's look
            config.pop(key, None)
        old = PRESETS.get(str(config.get("preset", "puddle")))
        if old is not None and (config.get("width"), config.get("height")) in ((old.width, old.height), (None, None)):
            config.pop("width", None)  # still the old preset's own size: the new one's
            config.pop("height", None)
    given = {"preset": preset, "width": width, "height": height, "colour": colour, "opacity": opacity, "shape": shape,
             "waves": waves, "reflection": reflection, "rain_ripples": rain_ripples, "walkable": walkable,
             "step_sound": step_sound, "rotation": rotation, "seed": seed, "shore": shore, "shore_width": shore_width,
             "deep_colour": deep_colour, "depth": depth, "ripples": ripples, "passable": passable,
             "wade_depth": wade_depth}
    for key, value in given.items():
        if value is not _UNSET:
            config[key] = round(float(value), 2) if key in ("width", "height", "rotation", "shore_width") \
                and isinstance(value, (int, float)) and not isinstance(value, bool) else value
    config.setdefault("preset", "puddle")
    try:
        water = parse_water(config)
    except WaterError as exc:
        raise OpError(str(exc)) from exc
    config.setdefault("width", water.width)
    config.setdefault("height", water.height)
    _sync_water_solid(entity, water, was_blocking)
    return _checked(scene, out)


def _water_blocks(config: Any) -> bool:
    """Whether a WaterSurface config blocks characters (engine.water.blocks), as its behaviour reads it; one that
    can't be read: as before R4B, by its ``walkable``."""
    from engine.water import WaterError, blocks, parse_water  # noqa: PLC0415

    if not isinstance(config, dict):
        return False
    try:
        return blocks(parse_water(config))
    except WaterError:
        return config.get("walkable") is False


def _sync_water_solid(entity: Doc, water: Any, was_blocking: bool) -> None:
    """A pond characters can't walk into is solid, with the box round its outline as it is turned (what a 2D room,
    and any mover that doesn't walk an HD-2D room's floors, meets); one that stops blocking loses what blocking
    added (a solid the creator set by hand on water that never blocked is kept)."""
    from engine.water import blocks, extent  # noqa: PLC0415

    components = dict(entity.get("components") or {}) if isinstance(entity.get("components"), dict) else {}
    if not blocks(water):
        if was_blocking:  # it blocked because it was water that couldn't be walked through: not any more
            entity.pop("solid", None)
            components.pop("collider", None)
    else:
        entity["solid"] = True
        w, h = extent(water)
        components["collider"] = {"kind": "box", "offset_x": 0.0, "offset_y": 0.0, "w": w, "h": h}
    if components:
        entity["components"] = components
    else:
        entity.pop("components", None)


# --- sound emitters and weather sounds (Milestone 21B) -----------------------------------------------------------

def _sound_path(value: Any) -> str:
    return str(value or "").strip().replace(chr(92), "/")


def _settings_of(scene: Doc) -> Doc:
    raw = scene.get("settings")
    return raw if isinstance(raw, dict) else {}


def _particles_of(scene: Doc) -> list[Any]:
    raw = _settings_of(scene).get("particles")
    return raw if isinstance(raw, list) else []


def sound_emitter_of(entity: Doc) -> Doc | None:
    """The object's sound (``SoundEmitter``) completed from the defaults (engine.sound_emitters); None if it isn't a
    sound emitter. A setting the game can't use shows the defaults, with ``error`` saying why."""
    from engine.sound_emitters import DEFAULT, EmitterError, parse_emitter  # noqa: PLC0415

    if "SoundEmitter" not in entity_behaviours(entity):
        return None
    config = (entity.get("behaviour_config") or {}).get("SoundEmitter")
    error = None
    try:
        e = parse_emitter(config if isinstance(config, dict) else {})
    except EmitterError as exc:
        error, e = str(exc), DEFAULT
    out: Doc = {"sound": e.sound, "volume": e.volume, "radius": e.radius, "distance": e.distance, "stereo": e.stereo,
                "loop": e.loop, "enabled": e.enabled, "fade_in": e.fade_in, "fade_out": e.fade_out,
                "occlusion": e.occlusion}
    if error:
        out["error"] = error
    return out


def set_sound_emitter(scene: Doc, entity_id: str, *, sound: Any = _UNSET, volume: Any = _UNSET, radius: Any = _UNSET,
                      distance: Any = _UNSET, stereo: Any = _UNSET, loop: Any = _UNSET, enabled: Any = _UNSET,
                      fade_in: Any = _UNSET, fade_out: Any = _UNSET, occlusion: Any = _UNSET) -> Doc:
    """Make the object a sound emitter, or change it (engine.sound_emitters): ``sound`` (a project sound file, .wav
    .ogg or .mp3; "" none yet), ``volume`` (0-1, at full strength), ``radius`` (px: full strength within it),
    ``distance`` (px: heard up to it; more than ``radius``), ``stereo`` (heard from its side), ``loop`` (plays round;
    false: once each time the player comes near), ``enabled``, ``fade_in`` / ``fade_out`` (s, 0-30), ``occlusion``
    (true: quieter while a wall stands between it and the player; a 2D room's wall tiles, an HD-2D room's walls a
    person can't see over). Only what is given changes. It has no picture in the game; in an HD-2D room its
    ``elevation`` is its height."""
    from engine.sound_emitters import EmitterError, parse_emitter  # noqa: PLC0415

    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    config = _behaviour_config(entity, "SoundEmitter", create=True)
    assert config is not None
    given = {"sound": sound, "volume": volume, "radius": radius, "distance": distance, "stereo": stereo, "loop": loop,
             "enabled": enabled, "fade_in": fade_in, "fade_out": fade_out, "occlusion": occlusion}
    for key, value in given.items():
        if value is _UNSET:
            continue
        if key == "occlusion" and value is False:
            config.pop(key, None)  # (off is no setting: the room reads as one made before Milestone 21C1 does)
            continue
        if key == "sound":
            value = _sound_path(value)
        elif key in ("radius", "distance") and isinstance(value, (int, float)) and not isinstance(value, bool):
            value = round(float(value), 1)
        elif key in ("volume", "fade_in", "fade_out") and isinstance(value, (int, float)) and not isinstance(value, bool):
            value = round(float(value), 3)
        config[key] = value
    try:
        parse_emitter(config)
    except EmitterError as exc:
        raise OpError(str(exc)) from exc
    return _checked(scene, out)


def weather_sounds_of(scene: Doc) -> Doc:
    """The room's weather sounds (``settings.weather_sounds``) completed: rain and wind files ("" none), their
    volumes, and ``indoors`` (an indoor room hears them, quietly, as the weather outside)."""
    from engine.sound_emitters import EmitterError, WeatherSounds, parse_weather_sounds  # noqa: PLC0415

    try:
        w = parse_weather_sounds(_settings_of(scene).get("weather_sounds"))
    except EmitterError:
        w = WeatherSounds()
    return {"rain": w.rain, "wind": w.wind, "rain_volume": w.rain_volume, "wind_volume": w.wind_volume,
            "indoors": w.indoors}


def indoor_weather(scene: Doc) -> Doc:
    """What of the weather is heard in the room, for Mesh Studio's Sound panel and AI tools to say: ``indoor`` (its
    ``weather_exposure``), ``enabled`` (its weather sounds' ``indoors``), ``rain`` and ``wind`` (heard from outside:
    the room is indoors, hears outside, and has that weather set with a sound for it), and ``message`` (one
    sentence: what is heard, or why nothing is)."""
    sounds = weather_sounds_of(scene)
    settings = _settings_of(scene)
    indoor = settings.get("weather_exposure") == "indoor"
    rain_set = rain_strength(scene)
    wind = settings.get("wind")
    speed = wind.get("speed") if isinstance(wind, dict) else None
    wind_set = isinstance(speed, (int, float)) and not isinstance(speed, bool) and speed > 0
    rain = indoor and sounds["indoors"] and rain_set != "off" and bool(sounds["rain"])
    wind_heard = indoor and sounds["indoors"] and wind_set and bool(sounds["wind"])
    if not indoor:
        message = "Outdoors: the rain and wind are heard as they fall and blow."
    elif not sounds["indoors"]:
        message = ("Indoors: no rain falls or is heard in here." + (
            " The wind set here is heard at full strength, as outdoors." if wind_set and sounds["wind"] else "")
            + " Turn on Hear outside weather indoors to hear this room's rain and wind quietly, as the weather outside.")
    elif rain or wind_heard:
        heard = [name for name, on in (("rain", rain), ("wind", wind_heard)) if on]
        message = f"Indoors: the {' and '.join(heard)} set here {'is' if len(heard) == 1 else 'are'} heard quietly, as the weather outside."
        missing = [f"the {name} has no sound chosen" for name, is_set, on in (
            ("rain", rain_set != "off", rain), ("wind", wind_set, wind_heard)) if is_set and not on]
        if missing:
            message += f" Not heard: {' and '.join(missing)}."
    else:
        why = [f"the {name} has no sound chosen" for name, is_set in (("rain", rain_set != "off"), ("wind", wind_set))
               if is_set]
        message = ("Nothing will be heard from outside yet: " + (" and ".join(why) if why else
                   "this room has no rain or wind set, so there is no weather outside to hear") + ".")
    return {"indoor": indoor, "enabled": sounds["indoors"], "rain": rain, "wind": wind_heard, "message": message}


def set_weather_sounds(scene: Doc, *, rain: Any = _UNSET, wind: Any = _UNSET, rain_volume: Any = _UNSET,
                       wind_volume: Any = _UNSET, indoors: Any = _UNSET) -> Doc:
    """The sounds of the room's weather (``settings.weather_sounds``): ``rain`` and ``wind`` (sound files, "" none)
    and their volumes (0-1). The rain is heard as loud as the rain falls (its particles), the wind as hard as the
    room's wind blows where the player is. ``indoors`` (true or false; Milestone 21C2), for a room whose
    ``weather_exposure`` is "indoor": hear the room's own rain and wind settings, quietly, as the weather outside it
    (no rain falls in an indoor room, and without this none is heard). Only what is given changes; nothing left: the
    key is removed."""
    from engine.sound_emitters import EmitterError, parse_weather_sounds  # noqa: PLC0415

    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    now = dict(settings.get("weather_sounds") or {}) if isinstance(settings, dict) and isinstance(
        settings.get("weather_sounds"), dict) else {}
    for key, value in {"rain": rain, "wind": wind, "rain_volume": rain_volume, "wind_volume": wind_volume}.items():
        if value is not _UNSET:
            now[key] = _sound_path(value) if key in ("rain", "wind") else value
    if indoors is False:
        now.pop("indoors", None)  # (off is no setting: the room reads as one made before Milestone 21C2 does)
    elif indoors is not _UNSET:
        now["indoors"] = indoors
    try:
        parse_weather_sounds(now)
    except EmitterError as exc:
        raise OpError(str(exc)) from exc
    if any(now.get(k) for k in ("rain", "wind", "indoors")):
        out.setdefault("settings", {})["weather_sounds"] = now
    elif isinstance(settings, dict):
        settings.pop("weather_sounds", None)
    return _checked(scene, out)


RAIN_STRENGTHS = {"off": 0, "light": 1200, "steady": 3000, "heavy": 6000}  # drops (the rain preset's default: 3000)


def rain_strength(scene: Doc) -> str:
    """The room's rain as ``set_rain`` sets it: "off", "light", "steady" or "heavy" (the nearest, for hand-set rain)."""
    rain = next((e for e in _particles_of(scene) if isinstance(e, dict) and e.get("preset") == "rain"
                 and e.get("enabled", True) is not False), None)
    if rain is None:
        return "off"
    count = rain.get("count", 3000)
    count = float(count) if isinstance(count, (int, float)) and not isinstance(count, bool) else 3000.0
    return min((k for k in RAIN_STRENGTHS if k != "off"), key=lambda k: abs(RAIN_STRENGTHS[k] - count))


def set_rain(scene: Doc, strength: Any, show_when: Any = _UNSET) -> Doc:
    """The room's rain: ``strength`` "off", "light", "steady" or "heavy" (its ``rain`` particle effect, shown; snow and
    leaves the room has are kept, and so are its rain's own settings: ``set_weather``). It falls in the room's wind;
    its sound is ``set_weather_sounds``' rain. ``show_when`` (``{"require_flags": [...], "forbid_flags": [...]}``, as a
    structure's; null or ``{}`` clears): it falls, and is heard, only while the game's flags allow, followed live."""
    if strength not in RAIN_STRENGTHS:
        raise OpError(f"Rain must be one of {', '.join(RAIN_STRENGTHS)} (got {strength!r}).")
    if strength == "off":
        if show_when is not _UNSET:
            raise OpError("Rain that is off has no show_when: choose light, steady or heavy.")
        return set_weather(scene, "rain", strength="none")
    return set_weather(scene, "rain", strength=strength, enabled=True, first=True, show_when=show_when)


# --- weather particles in Studio (Milestone 23C): rain, snow and windborne leaves -------------------------------

WEATHER_KINDS = {"rain": "Rain", "snow": "Snow", "wind": "Windborne leaves"}  # preset -> what Studio calls it
WEATHER_STRENGTHS: dict[str, dict[str, int]] = {  # particles in the box about the camera ("steady": the preset's own)
    "rain": {k: v for k, v in RAIN_STRENGTHS.items() if k != "off"},
    "snow": {"light": 800, "steady": 2000, "heavy": 4500},
    "wind": {"light": 150, "steady": 400, "heavy": 900},
}
_PLAIN_WEATHER = {"preset", "count", "enabled"}  # what ``set_weather`` writes; anything else is the room's own
# (``show_when`` too, which set_rain / set_weather also write: Studio names it under "Kept as set", the one sign
# in its weather panel that the effect is shown by flags)


def weather_of(scene: Doc) -> list[Doc]:
    """The room's rain, snow and windborne leaves as Studio shows them, in that order: ``preset``, ``present``,
    ``enabled``, ``strength`` ("none", or the nearest of "light", "steady", "heavy"), ``count``, ``custom`` (its own
    settings beyond those, kept by every change: speed, area, seed...) and ``extra`` (more effects of that kind the
    room has, also kept)."""
    effects = [e for e in _particles_of(scene) if isinstance(e, dict)]
    out = []
    for preset, steps in WEATHER_STRENGTHS.items():
        mine = [e for e in effects if e.get("preset") == preset]
        if not mine:
            out.append({"preset": preset, "present": False, "enabled": False, "strength": "none", "count": 0,
                        "custom": [], "extra": 0})
            continue
        count = mine[0].get("count", steps["steady"])
        count = int(count) if isinstance(count, (int, float)) and not isinstance(count, bool) else steps["steady"]
        out.append({"preset": preset, "present": True, "enabled": mine[0].get("enabled", True) is not False,
                    "strength": min(steps, key=lambda k: abs(steps[k] - count)), "count": count,
                    "custom": sorted(set(mine[0]) - _PLAIN_WEATHER), "extra": len(mine) - 1})
    return out


def set_weather(scene: Doc, preset: Any, *, strength: Any = _UNSET, enabled: Any = _UNSET, first: bool = False,
                show_when: Any = _UNSET) -> Doc:
    """The room's rain (``preset`` "rain"), snow ("snow") or windborne leaves ("wind"; not the room's wind itself,
    ``set_wind``, which they all move in): ``strength`` "none" (taken away: every effect of that kind), or "light",
    "steady" or "heavy" (added if the room has none: at the end, or ``first``); ``enabled`` (false: kept, but not
    shown); ``show_when`` (``{"require_flags": [...], "forbid_flags": [...]}``, as a structure's; null or ``{}``
    clears: shown only while the game's flags allow). Only what is given changes, and only the room's first effect of
    that kind: its other settings (speed, area, seed...), its other effects and its weather sounds are kept. A room
    has at most 4 effects."""
    from engine.scene_particles import MAX_EFFECTS  # noqa: PLC0415

    if preset not in WEATHER_STRENGTHS:
        raise OpError(f"Weather is one of {', '.join(WEATHER_STRENGTHS)} (got {preset!r}).")
    steps = WEATHER_STRENGTHS[preset]
    if strength is not _UNSET and strength != "none" and strength not in steps:
        raise OpError(f"{WEATHER_KINDS[preset]}: none, {', '.join(steps)} (got {strength!r}).")
    if enabled is not _UNSET and not isinstance(enabled, bool):
        raise OpError(f"{WEATHER_KINDS[preset]} is shown or not: true or false (got {enabled!r}).")
    effects = [copy.deepcopy(e) for e in _particles_of(scene)]
    if strength == "none":
        if show_when is not _UNSET:
            raise OpError(f"{WEATHER_KINDS[preset]} taken away has no show_when.")
        return set_particles(scene, [e for e in effects if not (isinstance(e, dict) and e.get("preset") == preset)])
    mine = next((e for e in effects if isinstance(e, dict) and e.get("preset") == preset), None)
    if mine is None:
        if strength is _UNSET:
            raise OpError(f"This room has no {WEATHER_KINDS[preset].lower()}: choose how much first.")
        if len(effects) >= MAX_EFFECTS:
            raise OpError(f"A room has at most {MAX_EFFECTS} weather effects, and this one has {len(effects)}: "
                          "take one away first.")
        mine = {"preset": preset}
        if first:
            effects.insert(0, mine)
        else:
            effects.append(mine)
    if strength is not _UNSET:
        mine["count"] = steps[str(strength)]
    if enabled is True:
        mine.pop("enabled", None)  # (shown: as an effect is by default)
    elif enabled is False:
        mine["enabled"] = False
    if show_when is not _UNSET:
        _put_show_when(mine, show_when)  # (its shape checked as the game reads it: set_particles)
    return set_particles(scene, effects)


# --- campfires (Milestone 23B) ----------------------------------------------------------------------------------

def campfire_of(entity: Doc) -> Doc | None:
    """The object's campfire (``Campfire``) completed from the defaults (engine.fire), with ``sound``: its crackle
    (a ``SoundEmitter`` on the same object; "" none); None if it isn't a campfire. A setting the game can't use shows
    the defaults, with ``error`` saying why."""
    from engine.fire import DEFAULTS, FireError, parse_fire  # noqa: PLC0415

    if "Campfire" not in entity_behaviours(entity):
        return None
    config = (entity.get("behaviour_config") or {}).get("Campfire")
    error = None
    try:
        f = parse_fire(config if isinstance(config, dict) else {})
        out: Doc = {"enabled": f.enabled, "size": f.size, "flame": f.flame, "smoke": f.smoke, "light": f.light,
                    "light_radius": f.light_radius, "logs": f.logs}
    except FireError as exc:
        error, out = str(exc), dict(DEFAULTS)
    emitter = sound_emitter_of(entity)
    out["sound"] = str(emitter.get("sound") or "") if emitter is not None else ""
    if error:
        out["error"] = error
    return out


def set_campfire(scene: Doc, entity_id: str, *, enabled: Any = _UNSET, size: Any = _UNSET, smoke: Any = _UNSET,
                 light: Any = _UNSET, light_radius: Any = _UNSET, flame: Any = _UNSET, sound: Any = _UNSET,
                 logs: Any = _UNSET) -> Doc:
    """Make the object a campfire (HD-2D rooms draw it), or change it: ``enabled`` (false: cold logs, no flame, embers,
    smoke, light or sound), ``size`` (the flames, 0.5-1.5), ``flame`` (false: no logs or flames drawn, its embers, smoke and light stay),
    ``logs`` (false: no logs drawn, its flames stay: a fire in a brazier's bowl),
    ``smoke``, ``light`` (its light's strength, 0-3) and
    ``light_radius`` (px, 32-640); ``sound``: its crackle, a project sound file played from it (a ``SoundEmitter`` on
    the same object, off while the fire is; "" takes it away). Only what is given changes."""
    from engine.fire import FireError, parse_fire  # noqa: PLC0415

    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    config = _behaviour_config(entity, "Campfire", create=True)
    assert config is not None
    given = {"enabled": enabled, "size": size, "flame": flame, "smoke": smoke, "light": light,
             "light_radius": light_radius, "logs": logs}
    for key, value in given.items():
        if value is not _UNSET:
            config[key] = round(float(value), 3) if isinstance(value, (int, float)) and not isinstance(value, bool) \
                else value
    try:
        fire = parse_fire(config)
    except FireError as exc:
        raise OpError(str(exc)) from exc
    if sound is not _UNSET and not _sound_path(sound):
        _drop_behaviour(entity, "SoundEmitter")
    elif sound is not _UNSET:
        crackle = _behaviour_config(entity, "SoundEmitter", create=True)
        assert crackle is not None
        crackle.update({"sound": _sound_path(sound)})
        for key, value in (("volume", 0.6), ("radius", 48.0), ("distance", 256.0)):
            crackle.setdefault(key, value)
    crackle = _behaviour_config(entity, "SoundEmitter", create=False)
    if crackle is not None:  # (heard only while it burns)
        crackle["enabled"] = fire.enabled
    return _checked(scene, out)


def set_water_reflections(scene: Doc, mode: Any) -> Doc:
    """How the room's puddles and ponds mirror what stands above them (HD-2D rooms): "full" (a copy of the frame:
    8 bytes a screen pixel), "half" (a half-size copy, a quarter of that memory, for modest hardware) or "sky" (the
    sky's colour only: no copy, the cheapest)."""
    from engine.water import REFLECTIONS  # noqa: PLC0415

    if mode not in REFLECTIONS:
        raise OpError(f"Water reflections are {', '.join(REFLECTIONS)} (got {mode!r}).")
    out = copy.deepcopy(scene)
    hd2d = (out.get("settings") or {}).get("hd2d") if isinstance(out.get("settings"), dict) else None
    if not isinstance(hd2d, dict):
        raise OpError("Water reflections are an HD-2D room's setting; this room isn't HD-2D.")
    if mode == "full":
        hd2d.pop("water_reflections", None)  # the default: no key, as older rooms have
    else:
        hd2d["water_reflections"] = mode
    return _checked(scene, out)


def remove_water(scene: Doc, entity_id: str) -> Doc:
    """Stop the object being water (and blocking movement because of it)."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    blocking = _water_blocks((entity.get("behaviour_config") or {}).get("WaterSurface"))
    _drop_behaviour(entity, "WaterSurface")
    found = entity.get("components")
    components: Doc = found if isinstance(found, dict) else {}
    if blocking:  # its solidity was the water's
        components.pop("collider", None)
        entity.pop("solid", None)
        if not components:
            entity.pop("components", None)
    return _checked(scene, out)


# --- rivers (#461, R1) ----------------------------------------------------------------------------
# settings.hd2d.rivers (engine.hd2d.river): each checked whole (its banks sound, its level falling downstream, no two
# rivers crossing) before anything is written; stored as river.to_json writes it, so the same river saves the same.
def rivers(scene: Doc) -> list[Doc]:
    """The room's rivers as stored (``settings.hd2d.rivers``)."""
    hd2d = (scene.get("settings") or {}).get("hd2d") if isinstance(scene.get("settings"), dict) else None
    found = hd2d.get("rivers") if isinstance(hd2d, dict) else None
    return [r for r in found if isinstance(r, dict)] if isinstance(found, list) else []


def _with_rivers(scene: Doc, edit: Any, river_id: str | None = None) -> Doc:
    from engine.hd2d.river import RiverError, join, ponds_of, to_json  # noqa: PLC0415
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    out = copy.deepcopy(scene)
    settings: Doc = out["settings"] if isinstance(out.get("settings"), dict) else {}
    hd2d = settings.get("hd2d")
    if not isinstance(hd2d, dict):
        raise OpError("Rivers belong to HD-2D rooms; this room isn't HD-2D.")
    raw = edit(rivers(out))
    w, h = settings.get("world_width"), settings.get("world_height")
    size = (float(w), float(h)) if isinstance(w, (int, float)) and isinstance(h, (int, float)) else None
    try:  # checked as the room loads them: against its ground (its scatter and motion aren't read again here)
        found = parse_hd2d({**{k: v for k, v in hd2d.items() if k not in ("scatter", "motion")}, "rivers": raw},
                           map_size_px=size, lenient=True)
    except Hd2dSettingsError as err:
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
    water, whatever it looks like or how deep its bed is carved): "auto" (waded up to half a metre deep; the
    default, as before), "wade" (waded up to ``wade_depth`` m, 0.1-1.5) or "block" (not entered at all; a bridge's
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
    1.2 m). Water deeper than half a metre can't be waded. The ground only ever goes down: carving again changes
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

# --- how a door shows (Milestone 12.2) ------------------------------------------------------------
# One door behaviour (SceneTransition); three ways to show it. A door picture; an invisible passage (an area the
# player walks into, outlined only in Studio); or an area over a door, stairs or opening painted on the map. The
# hidden styles keep the picture (hidden: picture_hidden) so choosing "door" again brings it back.
DOOR_STYLES = ("door", "passage", "map_art")
DOOR_STYLE_AREA = {"passage": (64.0, 64.0), "map_art": (32.0, 32.0)}  # a new area's size: a walkway, one tile


def door_style(entity: Doc) -> str:
    """How the door shows: "door" (its picture), "passage" or "map_art"."""
    style = entity.get("door_style")
    return style if style in DOOR_STYLES else "door"


def door_settings(entity: Doc) -> Doc:
    """A door's style, its area (when it has one), and how the player goes through: walking in, pressing E."""
    config = (entity.get("behaviour_config") or {}).get("SceneTransition") or {}
    return {"style": door_style(entity), "width": float(config.get("area_width") or 0),
            "height": float(config.get("area_height") or 0),
            "touch": bool(config.get("trigger_on_touch", False)), "interact": bool(config.get("allow_interact", True))}


def set_door(scene: Doc, entity_id: str, *, style: Any = _UNSET, width: Any = _UNSET, height: Any = _UNSET,
             touch: Any = _UNSET, interact: Any = _UNSET) -> Doc:
    """Change how a door shows and works. ``style``: "door" (a picture; the starter door if it has none),
    "passage" or "map_art" (the picture hidden, an area instead). ``width``/``height``: the area (px).
    ``touch``: walking into it goes through; ``interact``: pressing E beside it does. One of them stays on."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    config = _behaviour_config(entity, "SceneTransition", create=False)
    if config is None:
        raise OpError("That object isn't a door (it has no SceneTransition).")
    if style is not _UNSET:
        if style not in DOOR_STYLES:
            raise OpError(f"A door shows as one of: {', '.join(DOOR_STYLES)}.")
        if style == "door":
            entity.pop("door_style", None)
            entity.pop("picture_hidden", None)
            entity.setdefault("sprite", DOOR_SPRITE)
            config.pop("area_width", None)
            config.pop("area_height", None)
        else:
            entity["door_style"], entity["picture_hidden"] = style, True
            if not config.get("area_width") or not config.get("area_height"):
                config["area_width"], config["area_height"] = DOOR_STYLE_AREA[style]
    for key, value in (("area_width", width), ("area_height", height)):
        if value is not _UNSET:
            if door_style(entity) == "door":
                raise OpError("A door picture is its own area; choose Invisible passage or Map artwork to size one.")
            config[key] = round(_number(value, "The area's size", 8, 2048), 1)
    if touch is not _UNSET:
        config["trigger_on_touch"] = bool(touch)
    if interact is not _UNSET:
        config["allow_interact"] = bool(interact)
    if not config.get("trigger_on_touch") and not config.get("allow_interact", True):
        raise OpError("A door needs a way through: walking into it, pressing E, or both.")
    return _checked(scene, out)
_FLAG_NAME = re.compile(r"^[A-Za-z0-9_.:-]+$")
DIRECTIONS = ("down", "left", "right", "up")


def _unique_name(scene: Doc, base: str) -> str:
    names, n, name = {e.get("name") for e in entities(scene)}, 2, base
    while name in names:
        name, n = f"{base} {n}", n + 1
    return name


def flag_names(value: Any) -> list[str]:
    """Flag names from a list or comma-separated text, checked: ``"has_shovel, dug"``."""
    items = value.split(",") if isinstance(value, str) else list(value or [])
    names = [str(item).strip() for item in items if str(item).strip()]
    for name in names:
        if not _FLAG_NAME.match(name):
            raise OpError(f"'{name}' can't be a flag name: use letters, digits and _ (like has_shovel).")
    return list(dict.fromkeys(names))


def counter_steps(value: Any) -> dict[str, float]:
    """Counter changes from ``{"name": n}`` or text like ``"graves_opened, gold+5"`` (+1 if no number)."""
    if isinstance(value, dict):
        items = [(str(k), v) for k, v in value.items()]
    else:
        items = []
        for part in (value.split(",") if isinstance(value, str) else value or []):
            match = re.match(r"^\s*([A-Za-z0-9_.:-]+?)\s*(?:([+-])\s*(\d+(?:\.\d+)?))?\s*$", str(part))
            if not match:
                raise OpError(f"'{str(part).strip()}' isn't a counter change: write a name, or name+2.")
            amount = float(match.group(3) or 1) * (-1 if match.group(2) == "-" else 1)
            items.append((match.group(1), amount))
    out: dict[str, float] = {}
    for name, amount in items:
        flag_names([name])
        try:
            out[name] = float(amount)
        except (TypeError, ValueError) as exc:
            raise OpError(f"The change to '{name}' must be a number.") from exc
    return out


def _number(value: Any, what: str, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise OpError(f"{what} must be a number.") from exc
    if not low <= number <= high:
        raise OpError(f"{what} must be between {low:g} and {high:g}.")
    return number


def _behaviour_config(entity: Doc, behaviour: str, *, create: bool) -> Doc | None:
    """The config of one behaviour on ``entity`` (adding the behaviour if ``create``)."""
    if behaviour not in entity_behaviours(entity):
        if not create:
            return None
        entity.setdefault("behaviours", []).append(behaviour)
    root = entity.setdefault("behaviour_config", {})
    config: Doc = root.get(behaviour) if isinstance(root.get(behaviour), dict) else {}
    root[behaviour] = config
    return config


def _drop_behaviour(entity: Doc, behaviour: str) -> None:
    entity["behaviours"] = [b for b in entity.get("behaviours") or []
                            if (b if isinstance(b, str) else (b or {}).get("type")) != behaviour]
    (entity.get("behaviour_config") or {}).pop(behaviour, None)


# --- objects and pictures ---------------------------------------------------------------------


def place_blank(scene: Doc, scene_key: str, name: str, x: float, y: float) -> tuple[Doc, str]:
    """A new object with no picture or behaviours yet: a shovel, a grave, a trigger zone..."""
    out = copy.deepcopy(scene)
    label = _unique_name(out, str(name).strip() or "Object")
    entity_id = unique_entity_id(out, make_entity_id(scene_key, slug(label), x, y))
    out.setdefault("entities", []).append({"id": entity_id, "name": label, "x": round(float(x), 2), "y": round(float(y), 2)})
    return _checked(scene, out), entity_id


def set_picture(scene: Doc, entity_id: str, sprite: str | None, *, follow: bool = False) -> Doc:
    """Give an object a picture (a project-relative image path), or take it away (None).

    Animation settings are never dropped here: taking the picture away and choosing it again
    gets the animation back. The frame-list animation (``animations``/``sprite_sheet``) always
    cuts its frames from the current picture. ``follow=True`` also moves Animator clips that
    used the old picture onto the new one: right when the new sheet has the same frame layout.
    When it doesn't, see ``animation_fit`` and ``reset_animation``.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    old, new = entity.get("sprite"), str(sprite).strip() if sprite else None
    if new:
        entity["sprite"] = new
    else:
        entity.pop("sprite", None)
    if follow and new and old and new != old:
        for clip in ((entity.get("behaviour_config") or {}).get("Animator") or {}).get("animations", {}).values():
            if isinstance(clip, dict) and clip.get("sheet") == old:
                clip["sheet"] = new
    return _checked(scene, out)


def animation_fit(entity: Doc, image_size: Any) -> str | None:
    """Why the object's animation doesn't fit its picture (``image_size`` is (w, h) or None), else None.

    Pure: the caller measures the image. Checks the frame-list animation's grid against the
    picture, and Animator clips that cut frames from a different picture.
    """
    sprite = entity.get("sprite")
    sheet = entity.get("sprite_sheet") if isinstance(entity.get("sprite_sheet"), dict) else None
    if sheet and entity.get("animations") and image_size and sprite:
        need_w = int(sheet.get("frame_width") or 0) * int(sheet.get("columns") or 1)
        need_h = int(sheet.get("frame_height") or 0) * int(sheet.get("rows") or 1)
        if need_w > image_size[0] or need_h > image_size[1]:
            return (f"Its animation expects a {need_w}x{need_h} sheet of {sheet.get('frame_width')}x"
                    f"{sheet.get('frame_height')} frames; this picture is {image_size[0]}x{image_size[1]}.")
    others = sorted({str(c.get("sheet")) for c in animation_clips(entity).values()
                     if isinstance(c, dict) and c.get("sheet") and c.get("sheet") != sprite})
    if others:
        return f"Its animation still shows frames from {', '.join(others)}."
    return None


def animation_use_picture(scene: Doc, entity_id: str) -> Doc:
    """Point every Animator clip at the object's current picture (same frames, new art)."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if not entity.get("sprite"):
        raise OpError("Give the object a picture first.")
    for clip in ((entity.get("behaviour_config") or {}).get("Animator") or {}).get("animations", {}).values():
        if isinstance(clip, dict):
            clip["sheet"] = entity["sprite"]
    return _checked(scene, out)


def reset_animation(scene: Doc, entity_id: str) -> Doc:
    """Remove all animation from an object (both kinds), so its picture shows as it is."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    entity.pop("animations", None)
    entity.pop("sprite_sheet", None)
    _drop_behaviour(entity, "Animator")
    return _checked(scene, out)


def set_look(scene: Doc, entity_id: str, *, scale: Any = _UNSET, flip_x: Any = _UNSET) -> Doc:
    """Set an object's size (scale) and whether its picture is mirrored."""
    fields: dict[str, Any] = {}
    if scale is not _UNSET:
        fields["scale"] = round(_number(scale, "The size", 0.1, 10), 3)
    if flip_x is not _UNSET:
        fields["flip_x"] = True if flip_x else None
    return set_entity_fields(scene, entity_id, **fields)


CHARACTER_TAGS = ("player", "npc")  # cast shadows from lamps unless told not to (light_compositor.CHARACTER_TAGS)


def casts_shadow(entity: Doc) -> bool:
    """Whether the object casts a shadow from lamps: its own setting, else yes for players and NPCs."""
    value = entity.get("cast_shadow")
    if isinstance(value, bool):
        return value
    if isinstance(value, dict) and isinstance(value.get("enabled"), bool):
        return bool(value["enabled"])
    return entity.get("tag") in CHARACTER_TAGS


def has_ground_shadow(entity: Doc) -> bool:
    """Whether the object has the small shadow under it: its own setting, else the default for what it is
    (yes for things on the floor; no for doors, passages, arrival spots and hidden pictures)."""
    from engine.sprite_shadow_model import ground_shadow_default  # noqa: PLC0415

    value = entity.get("shadow_enabled")
    return bool(value) if isinstance(value, bool) else ground_shadow_default(entity)


def set_shadows(scene: Doc, entity_id: str, *, ground: Any = _UNSET, cast: Any = _UNSET, height: Any = _UNSET,
                strength: Any = _UNSET, length: Any = _UNSET) -> Doc:
    """An object's shadows: ``ground`` (the small shadow under its feet) and ``cast`` (its shadow from lamps).

    ``height`` (px; None: from the picture), ``strength`` (0-1, how much of a lamp's light it blocks) and
    ``length`` (a multiplier) tune the cast shadow. Settings left at their defaults are not stored.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if ground is not _UNSET:
        from engine.sprite_shadow_model import ground_shadow_default  # noqa: PLC0415

        entity.pop("shadow_enabled", None)
        if ground is not None and bool(ground) != ground_shadow_default(entity):
            entity["shadow_enabled"] = bool(ground)  # only what differs from the default is stored
    value = entity.get("cast_shadow")
    settings: Doc = dict(value) if isinstance(value, dict) else ({"enabled": value} if isinstance(value, bool) else {})
    if cast is not _UNSET:
        settings["enabled"] = bool(cast)
    if height is not _UNSET:
        settings["height"] = None if height in (None, "") else round(_number(height, "The height", 4, 1000), 1)
    if strength is not _UNSET:
        settings["strength"] = round(_number(strength, "The strength", 0, 1), 2)
    if length is not _UNSET:
        settings["length"] = round(_number(length, "The length", 0.2, 3), 2)
    default_cast = entity.get("tag") in CHARACTER_TAGS
    if settings.get("enabled") == default_cast:
        settings.pop("enabled")
    for key, default in (("height", None), ("strength", 0.85), ("length", 1.0)):
        if key in settings and settings[key] == default:
            settings.pop(key)
    if settings:
        entity["cast_shadow"] = settings
    else:
        entity.pop("cast_shadow", None)
    return _checked(scene, out)


# --- collision --------------------------------------------------------------------------------

COLLIDER_SHAPES = ("picture", "box", "circle")


def collider_of(entity: Doc, size: tuple[float, float] | None = None) -> Doc:
    """``{"kind": "picture"}``, or a box ``{w, h, offset_x, offset_y}`` or circle ``{r, ...}``.

    An automatic footprint (``auto``) has its numbers for ``size``, the picture's size as shown (32x32 if
    not given), and keeps ``auto: True``.
    """
    raw = (entity.get("components") or {}).get("collider") if isinstance(entity.get("components"), dict) else None
    if not isinstance(raw, dict) or raw.get("kind") not in ("box", "circle"):
        return {"kind": "picture"}
    if raw.get("kind") == "box" and raw.get("auto"):
        return {"kind": "box", "auto": True, **footprint(*(size or (32.0, 32.0)))}
    out: Doc = {"kind": raw["kind"], "offset_x": float(raw.get("offset_x", raw.get("ox", 0)) or 0),
                "offset_y": float(raw.get("offset_y", raw.get("oy", 0)) or 0)}
    if raw["kind"] == "box":
        out.update(w=float(raw.get("w", raw.get("width", 32)) or 32), h=float(raw.get("h", raw.get("height", 32)) or 32))
    else:
        out["r"] = float(raw.get("r", raw.get("radius", 16)) or 16)
    return out


def set_collider(scene: Doc, entity_id: str, kind: str, *, w: Any = 32, h: Any = 16, r: Any = 12,
                 offset_x: Any = 0, offset_y: Any = 0, auto: bool = False) -> Doc:
    """How the object collides: its whole ``picture``, a ``box`` footprint or a ``circle``.

    Footprints let a tall object block where it stands (a tree's trunk, not its canopy). ``auto`` makes a box
    the feet of whatever picture the object has, at whatever size (characters start this way).
    """
    if kind not in COLLIDER_SHAPES:
        raise OpError(f"A collider is one of: {', '.join(COLLIDER_SHAPES)}.")
    entity = find_entity(scene, entity_id)
    components = dict(entity.get("components") or {}) if isinstance(entity.get("components"), dict) else {}
    if kind == "picture":
        components.pop("collider", None)
    elif kind == "box" and auto:
        components["collider"] = {"kind": "box", "auto": True}
    else:
        collider: Doc = {"kind": kind, "offset_x": round(_number(offset_x, "The offset", -4096, 4096), 2),
                         "offset_y": round(_number(offset_y, "The offset", -4096, 4096), 2)}
        if kind == "box":
            collider.update(w=round(_number(w, "The width", 1, 4096), 2), h=round(_number(h, "The height", 1, 4096), 2))
        else:
            collider["r"] = round(_number(r, "The radius", 1, 2048), 2)
        components["collider"] = collider
    return set_entity_fields(scene, entity_id, components=components or None)


def set_solid(scene: Doc, entity_id: str, solid: bool) -> Doc:
    """Whether the object blocks movement (it can still be talked to either way)."""
    return set_entity_fields(scene, entity_id, solid=True if solid else None)


# --- animation (the Animator behaviour) -------------------------------------------------------


def animation_clips(entity: Doc) -> Doc:
    config = (entity.get("behaviour_config") or {}).get("Animator")
    clips = config.get("animations") if isinstance(config, dict) else None
    return copy.deepcopy(clips) if isinstance(clips, dict) else {}


def clip_spec(sheet: str, frame_width: Any, frame_height: Any, columns: int, row: Any, first: Any, count: Any,
              fps: Any, *, flip_x: bool = False, sheet_rows: int | None = None) -> Doc:
    """An Animator clip: ``count`` frames from ``row`` (0 = top), starting at column ``first``."""
    if not str(sheet or "").strip():
        raise OpError("Choose the image the frames come from.")
    fw, fh = int(_number(frame_width, "The frame width", 1, 4096)), int(_number(frame_height, "The frame height", 1, 4096))
    row_n, first_n = int(_number(row, "The row", 0, 4096)), int(_number(first, "The first frame", 0, 4096))
    count_n = int(_number(count, "The number of frames", 1, 4096))
    if sheet_rows is not None and row_n >= sheet_rows:
        raise OpError(f"The image has {sheet_rows} row(s) of frames: rows 0 to {sheet_rows - 1}.")
    if columns >= 1 and first_n + count_n > columns:
        raise OpError(f"That row has {columns} frames: frames {first_n + 1}-{first_n + count_n} don't fit.")
    spec: Doc = {"sheet": str(sheet), "frame_width": fw, "frame_height": fh,
                 "start": row_n * max(1, columns) + first_n, "frames": count_n, "fps": _number(fps, "The speed", 0.1, 120)}
    if flip_x:
        spec["flip_x"] = True
    return spec


def clip_position(clip: Doc, columns: int) -> tuple[int, int]:
    """``(row, first column)`` of a clip's first frame."""
    return divmod(int(clip.get("start", 0) or 0), max(1, int(columns)))


def character_clips(sheet: str, frame_width: Any, frame_height: Any, columns: int, rows: dict[str, Any], *,
                    walk_first: Any = 0, walk_count: Any = 3, idle_first: Any = 0, idle_count: Any = 1,
                    walk_fps: Any = 8, idle_fps: Any = 2, sheet_rows: int | None = None) -> Doc:
    """Idle and walk clips for each of the four directions, from one row per direction.

    A direction without a row (usually ``left``) mirrors ``right``.
    """
    clips: Doc = {}
    for direction in DIRECTIONS:
        row, flip = rows.get(direction), False
        if row in (None, "") and direction == "left":
            row, flip = rows.get("right"), True
        if row in (None, ""):
            raise OpError(f"Which row of frames walks {direction}?")
        clips[f"walk_{direction}"] = clip_spec(sheet, frame_width, frame_height, columns, row, walk_first, walk_count,
                                               walk_fps, flip_x=flip, sheet_rows=sheet_rows)
        clips[f"idle_{direction}"] = clip_spec(sheet, frame_width, frame_height, columns, row, idle_first, idle_count,
                                               idle_fps, flip_x=flip, sheet_rows=sheet_rows)
    return clips


def set_animation(scene: Doc, entity_id: str, clips: Doc) -> Doc:
    """Replace the object's Animator clips (adding the Animator; no clips removes it).

    With idle_ and walk_ clips for all four directions the Animator turns to face the way the
    object moves. The older frame-list animation (entity ``animations``) is dropped: two
    animation systems on one object fight over its picture.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    entity.pop("animations", None)
    if not clips:
        _drop_behaviour(entity, "Animator")
        return _checked(scene, out)
    config = _behaviour_config(entity, "Animator", create=True)
    assert config is not None
    config["animations"] = copy.deepcopy(clips)
    if all(f"{kind}_{d}" in clips for kind in ("idle", "walk") for d in DIRECTIONS):
        facing = config.get("facing_default") if config.get("facing_default") in DIRECTIONS else "down"
        config.update(directional_mode="4-way", enable_auto_state=True, idle_clip="idle_down", walk_clip="walk_down",
                      facing_default=facing, animation_state=f"idle_{facing}", speed_threshold=5.0)
    else:
        config["directional_mode"] = "none"
        if config.get("animation_state") not in clips:
            config["animation_state"] = next(iter(clips))
    return _checked(scene, out)


def set_clip(scene: Doc, entity_id: str, name: str, spec: Doc | None) -> Doc:
    """Add or replace one clip (None removes it)."""
    name = str(name).strip()
    if not name:
        raise OpError("A clip needs a name, like walk_left.")
    clips = animation_clips(find_entity(scene, entity_id))
    if spec is None:
        clips.pop(name, None)
    else:
        clips[name] = copy.deepcopy(spec)
    return set_animation(scene, entity_id, clips)


# --- conversations (the Dialogue behaviour's graph) -------------------------------------------


def conversation(entity: Doc) -> Doc:
    """An object's conversation, ready to show: lines (in order), start rules and options."""
    config = (entity.get("behaviour_config") or {}).get("Dialogue")
    config = config if isinstance(config, dict) else {}
    raw_graph = config.get("dialogue")
    graph: Doc = raw_graph if isinstance(raw_graph, dict) else {}
    raw_nodes = graph.get("nodes")
    nodes: Doc = raw_nodes if isinstance(raw_nodes, dict) else {}
    return {"speaker": str(graph.get("speaker") or entity.get("name") or ""),
            "start": graph.get("start") if graph.get("start") in nodes else next(iter(nodes), None),
            "nodes": copy.deepcopy(nodes), "starts": copy.deepcopy(graph.get("starts") or []),
            "require_flags": list(config.get("require_flags") or []), "forbid_flags": list(config.get("forbid_flags") or []),
            "auto_start": bool(config.get("auto_start")), "once": bool(config.get("once", True)),
            "legacy_lines": [str(x) for x in config.get("dialogue_lines") or [] if isinstance(x, str)] if not nodes else []}


def _graph(entity: Doc) -> tuple[Doc, Doc, Doc]:
    """``(Dialogue config, graph, nodes)`` for editing, creating the Dialogue if needed.

    Old one-list ``dialogue_lines`` become a chain of lines, so nothing typed before is lost.
    """
    fresh = "Dialogue" not in entity_behaviours(entity)
    config = _behaviour_config(entity, "Dialogue", create=True)
    assert config is not None
    if fresh:
        config["once"] = False  # a conversation you can have again; "Only once" turns this on
    graph = config.get("dialogue")
    if not isinstance(graph, dict):
        graph = config["dialogue"] = {"speaker": entity.get("name") or "", "nodes": {}}
    nodes = graph.get("nodes")
    if not isinstance(nodes, dict):
        nodes = graph["nodes"] = {}
    lines = config.pop("dialogue_lines", None)
    if not nodes and isinstance(lines, list):
        previous = None
        for text in [str(x) for x in lines if isinstance(x, (str, int, float)) and str(x).strip()]:
            node_id = _new_line_id(nodes, str(entity.get("id") or ""))
            nodes[node_id] = {"text": text}
            if previous:
                nodes[previous]["next"] = node_id
            previous = node_id
    if nodes and graph.get("start") not in nodes:
        graph["start"] = next(iter(nodes))
    return config, graph, nodes


def line_order(nodes: Doc) -> list[str]:
    """A conversation's lines in the order they were written: "root" (the first line Studio writes) first, then
    ``line_2``, ``line_3`` ... by their number, then any other names alphabetically. Saving writes a conversation's
    lines sorted by name (``json_io.dumps_stable``), so the order they were added in isn't kept in the file; this is the
    same before and after saving, so Studio's line numbers mean the same lines after a room is reopened (Watchfire R4).
    The name itself breaks any tie (``line_02`` before ``line_2``): the order never depends on the file's."""
    def key(node_id: str) -> tuple[int, int, str]:
        number = _line_number(node_id)
        return (0, 0, node_id) if node_id == "root" else (1, number, node_id) if number is not None else (2, 0, node_id)

    return sorted(nodes, key=key)


def _line_number(node_id: str) -> int | None:
    numbered = re.fullmatch(r"line_(\d+)", node_id)
    return int(numbered.group(1)) if numbered else None


def _new_line_id(nodes: Doc, entity_id: str = "") -> str:
    """The next line's id: numbered after every ``line_N`` there and every one its conversation (``entity_id``'s) had
    this session (#462 R3: deleting the last line and adding one used to give the new line the deleted one's id, and a
    proposal about the deleted line then changed the new one), and after the line count (``line_2`` after ``root``).
    Outside Mesh Studio's edits, after the lines there, as always."""
    had = _lines_had(entity_id)
    n = max([len(nodes)] + [k for k in map(_line_number, [*nodes, *had]) if k is not None]) + 1
    while f"line_{n}" in nodes or f"line_{n}" in had:
        n += 1
    return f"line_{n}"


def _node(nodes: Doc, node_id: str) -> Doc:
    node = nodes.get(node_id)
    if not isinstance(node, dict):
        raise OpError(f"This conversation has no line '{node_id}'.")
    return node


def _target(nodes: Doc, value: Any) -> str | None:
    target = str(value or "").strip()
    if target and target not in nodes:
        raise OpError(f"This conversation has no line '{target}' to go to.")
    return target or None


def add_line(scene: Doc, entity_id: str, *, after: str | None = None, text: str = "...",
             speaker: str | None = None, link: bool = True) -> tuple[Doc, str]:
    """A new line, after ``after`` (spliced into its flow) or at the end of the conversation.

    At the end, the last line runs on into it when it can (no next line, no choices); ``link=False`` adds
    it on its own instead, for an opening or a choice to lead to later.
    """
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    _config, graph, nodes = _graph(entity)
    node_id = _new_line_id(nodes, str(entity_id))
    node: Doc = {"text": str(text).strip() or "..."}
    if speaker:
        node["speaker"] = str(speaker)
    if after:
        before = _node(nodes, after)
        if before.get("next"):
            node["next"] = before["next"]
        before["next"] = node_id
    elif nodes and link:
        last = line_order(nodes)[-1]  # (the last line as numbered, not the last one in the file)
        if not nodes[last].get("next") and not nodes[last].get("choices"):
            nodes[last]["next"] = node_id
    nodes[node_id] = node
    graph.setdefault("start", node_id)
    return _checked(scene, out), node_id


def set_line(scene: Doc, entity_id: str, node_id: str, *, text: Any = _UNSET, speaker: Any = _UNSET,
             next_line: Any = _UNSET) -> Doc:
    """Edit a conversation line: its words, speaker, and the line that follows (empty: the conversation ends)."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    node = _node(nodes, node_id)
    if text is not _UNSET:
        if not str(text).strip():
            raise OpError("A line needs some words.")
        node["text"] = str(text).strip()
    if speaker is not _UNSET:
        if str(speaker or "").strip():
            node["speaker"] = str(speaker).strip()
        else:
            node.pop("speaker", None)
    if next_line is not _UNSET:
        target = _target(nodes, next_line)
        if target == node_id:
            raise OpError("A line can't lead to itself.")
        if target:
            node["next"] = target
        else:
            node.pop("next", None)
    return _checked(scene, out)


def remove_line(scene: Doc, entity_id: str, node_id: str) -> Doc:
    """Delete a line; whatever led to it now leads where it led (or ends)."""
    out = copy.deepcopy(scene)
    _config, graph, nodes = _graph(find_entity(out, entity_id))
    removed = _node(nodes, node_id)
    if len(nodes) == 1:
        raise OpError("A conversation needs at least one line. Remove the Dialogue behaviour to remove it.")
    follow = removed.get("next") if removed.get("next") != node_id else None
    del nodes[node_id]
    for node in nodes.values():
        if node.get("next") == node_id:
            if follow:
                node["next"] = follow
            else:
                node.pop("next", None)
        for choice in node.get("choices") or []:
            if isinstance(choice, dict) and choice.get("next") == node_id:
                choice.pop("next", None)
    graph["starts"] = [rule for rule in graph.get("starts") or [] if isinstance(rule, dict) and rule.get("node") != node_id]
    if not graph["starts"]:
        graph.pop("starts")
    if graph.get("start") == node_id:
        graph["start"] = follow if follow in nodes else line_order(nodes)[0]
    return _checked(scene, out)


def add_choice(scene: Doc, entity_id: str, node_id: str, text: str = "Choice") -> Doc:
    """Add a choice to a conversation line (choices replace the line's 'then' link)."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    node = _node(nodes, node_id)
    node.pop("next", None)  # with choices, each choice says where the conversation goes
    node.setdefault("choices", []).append({"text": str(text).strip() or "Choice"})
    return _checked(scene, out)


def set_choice(scene: Doc, entity_id: str, node_id: str, index: int, *, text: Any = _UNSET, next_line: Any = _UNSET,
               require_flags: Any = _UNSET, forbid_flags: Any = _UNSET, set_flags: Any = _UNSET,
               clear_flags: Any = _UNSET, add_counters: Any = _UNSET, once: Any = _UNSET,
               require_counters: Any = _UNSET, give_item: Any = _UNSET, take_item: Any = _UNSET,
               require_items: Any = _UNSET) -> Doc:
    """Edit a choice: its words, where it leads, what it needs and what it changes.

    ``require_counters`` is ``{"gold": 50}``; ``give_item`` / ``take_item`` / ``require_items`` are an item id,
    ``{"id": "rope", "count": 2}`` or a list of these. Empty (or None) removes any of them."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    choices = _node(nodes, node_id).get("choices") or []
    if not 0 <= index < len(choices):
        raise OpError("That choice isn't there any more.")
    choice = choices[index] if isinstance(choices[index], dict) else {"text": str(choices[index])}
    choices[index] = choice
    if text is not _UNSET:
        if not str(text).strip():
            raise OpError("A choice needs some words.")
        choice["text"] = str(text).strip()
    if next_line is not _UNSET:
        target = _target(nodes, next_line)
        if target:
            choice["next"] = target
        else:
            choice.pop("next", None)
    for key, value in (("require_flags", require_flags), ("forbid_flags", forbid_flags), ("clear_flags", clear_flags)):
        if value is not _UNSET:
            names = flag_names(value)
            if names:
                choice[key] = names
            else:
                choice.pop(key, None)
    if set_flags is not _UNSET:
        names = flag_names(set_flags)
        if names:
            choice["set_flags"] = {name: True for name in names}
        else:
            choice.pop("set_flags", None)
    if add_counters is not _UNSET:
        steps = counter_steps(add_counters)
        if steps:
            choice["inc_counters"] = steps
        else:
            choice.pop("inc_counters", None)
    if once is not _UNSET:
        if once:
            choice["once"] = True
        else:
            choice.pop("once", None)
    if require_counters is not _UNSET:
        try:  # (the game's and the scene validator's own rule)
            amounts = parse_counter_amounts(require_counters or None)
        except ValueError as exc:
            raise OpError(f"require_counters: {exc}") from exc
        if amounts:
            choice["require_counters"] = amounts
        else:
            choice.pop("require_counters", None)
    for key, value in (("give_item", give_item), ("take_item", take_item), ("require_items", require_items)):
        if value is not _UNSET:
            try:
                specs = parse_item_specs(value or None)
            except ValueError as exc:
                raise OpError(f"{key}: {exc}") from exc
            if specs:
                choice[key] = [item if count == 1 else {"id": item, "count": count} for item, count in specs]
            else:
                choice.pop(key, None)
    return _checked(scene, out)


def remove_choice(scene: Doc, entity_id: str, node_id: str, index: int) -> Doc:
    """Remove a conversation line's choice ``index`` (0 is the first)."""
    out = copy.deepcopy(scene)
    _config, _graph_doc, nodes = _graph(find_entity(out, entity_id))
    node = _node(nodes, node_id)
    choices = node.get("choices") or []
    if not 0 <= index < len(choices):
        raise OpError("That choice isn't there any more.")
    del choices[index]
    if not choices:
        node.pop("choices", None)
    return _checked(scene, out)


def set_conversation(scene: Doc, entity_id: str, *, speaker: Any = _UNSET, start: Any = _UNSET, once: Any = _UNSET,
                     auto_start: Any = _UNSET, require_flags: Any = _UNSET, forbid_flags: Any = _UNSET) -> Doc:
    """Conversation-wide options: who speaks, the first line, and when it can happen at all."""
    out = copy.deepcopy(scene)
    config, graph, nodes = _graph(find_entity(out, entity_id))
    if speaker is not _UNSET:
        graph["speaker"] = str(speaker or "").strip()
    if start is not _UNSET:
        target = _target(nodes, start)
        if not target:
            raise OpError("Choose the line the conversation starts with.")
        graph["start"] = target
    if once is not _UNSET:
        config["once"] = bool(once)
    if auto_start is not _UNSET:
        config["auto_start"] = bool(auto_start)
    for key, value in (("require_flags", require_flags), ("forbid_flags", forbid_flags)):
        if value is not _UNSET:
            config[key] = flag_names(value)
    return _checked(scene, out)


def set_start_rules(scene: Doc, entity_id: str, rules: list[Doc]) -> Doc:
    """Opening lines by flags, first match wins: ``[{node, require_flags, forbid_flags}]``."""
    out = copy.deepcopy(scene)
    _config, graph, nodes = _graph(find_entity(out, entity_id))
    clean = []
    for rule in rules:
        target = _target(nodes, rule.get("node"))
        if not target:
            raise OpError("Each opening needs the line it starts with.")
        clean.append({"node": target, "require_flags": flag_names(rule.get("require_flags")),
                      "forbid_flags": flag_names(rule.get("forbid_flags"))})
    if clean:
        graph["starts"] = clean
    else:
        graph.pop("starts", None)
    return _checked(scene, out)


# --- conditions and changing state ------------------------------------------------------------


def show_when(entity: Doc) -> tuple[list[str], list[str]]:
    """``(flags that must be set, flags that must be clear)`` for the object to be there."""
    config = (entity.get("behaviour_config") or {}).get("ConditionalActivator")
    if "ConditionalActivator" not in entity_behaviours(entity) or not isinstance(config, dict):
        return [], []
    return list(config.get("require_flags") or config.get("flags") or []), list(config.get("forbid_flags") or [])


def set_show_when(scene: Doc, entity_id: str, require: Any, forbid: Any) -> Doc:
    """Show the object only while flags allow (hidden objects don't block and can't be used)."""
    need, never = flag_names(require), flag_names(forbid)
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if not need and not never:
        _drop_behaviour(entity, "ConditionalActivator")
    else:
        config = _behaviour_config(entity, "ConditionalActivator", create=True)
        assert config is not None
        config.update(require_flags=need, forbid_flags=never)
        config.pop("flags", None)
    return _checked(scene, out)


def picture_rules(entity: Doc) -> list[Doc]:
    config = (entity.get("behaviour_config") or {}).get("PictureByFlags")
    rules = config.get("pictures") if isinstance(config, dict) else None
    return copy.deepcopy(rules) if isinstance(rules, list) else []


def set_picture_rules(scene: Doc, entity_id: str, rules: list[Doc]) -> Doc:
    """Pictures the object switches to while flags allow: ``[{sprite, require_flags, forbid_flags}]``."""
    clean = []
    for rule in rules:
        sprite = str(rule.get("sprite") or "").strip()
        if not sprite:
            raise OpError("Each picture change needs a picture.")
        clean.append({"sprite": sprite, "require_flags": flag_names(rule.get("require_flags")),
                      "forbid_flags": flag_names(rule.get("forbid_flags"))})
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    if not clean:
        _drop_behaviour(entity, "PictureByFlags")
    else:
        config = _behaviour_config(entity, "PictureByFlags", create=True)
        assert config is not None
        config["pictures"] = clean
    return _checked(scene, out)


# --- trigger zones ----------------------------------------------------------------------------


def zone_event(entity_id: str) -> str:
    return f"zone_entered:{entity_id}"


def trigger_zone(entity: Doc) -> Doc | None:
    """The object's enter-zone trigger: size, once, and what entering does; None if it has none."""
    if "TriggerVolume" not in entity_behaviours(entity):
        return None
    configs = entity.get("behaviour_config") or {}
    volume = configs.get("TriggerVolume") or {}
    event = zone_event(str(entity.get("id")))
    dialogue = configs.get("Dialogue") or {}
    state = configs.get("SetGameStateOnEvent") or {}
    sets = list((state.get("set_flags") or {}).keys()) if state.get("event_type") == event else []
    return {"width": float(volume.get("width", 64) or 64), "height": float(volume.get("height", 64) or 64),
            "once": bool(volume.get("one_shot", False)), "set_flags": sets,
            "start_conversation": "Dialogue" in entity_behaviours(entity) and dialogue.get("start_event") == event}


def set_trigger_zone(scene: Doc, entity_id: str, *, width: Any, height: Any, once: bool = True,
                     start_conversation: bool = False, set_flags: Any = ()) -> Doc:
    """Make the object a zone the player walks into: it can start the object's conversation
    and set flags. Uses TriggerVolume (it announces the entry), Dialogue's start_event and
    SetGameStateOnEvent; nothing new runs."""
    w, h = _number(width, "The zone's width", 4, 8192), _number(height, "The zone's height", 4, 8192)
    flags = flag_names(set_flags)
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    event = zone_event(entity_id)
    state = (entity.get("behaviour_config") or {}).get("SetGameStateOnEvent")
    if "SetGameStateOnEvent" in entity_behaviours(entity) and isinstance(state, dict) and state.get("event_type") not in (None, "", event):
        raise OpError("This object already changes flags on another event; use a separate object for the zone.")
    volume = _behaviour_config(entity, "TriggerVolume", create=True)
    assert volume is not None
    volume.update(volume_type="rect", width=round(w, 2), height=round(h, 2), target_tags=["player"],
                  on_enter_event=event, on_exit_event=f"zone_left:{entity_id}", one_shot=bool(once), enabled=True)
    dialogue = _behaviour_config(entity, "Dialogue", create=False)
    if start_conversation:
        if dialogue is None:
            raise OpError("Write the conversation first (Dialogue tab), then let the zone start it.")
        dialogue["start_event"] = event
    elif dialogue is not None and dialogue.get("start_event") == event:
        dialogue.pop("start_event", None)
    if flags:
        config = _behaviour_config(entity, "SetGameStateOnEvent", create=True)
        assert config is not None
        config.update(event_type=event, set_flags={name: True for name in flags}, once=bool(once))
    elif "SetGameStateOnEvent" in entity_behaviours(entity):
        _drop_behaviour(entity, "SetGameStateOnEvent")
    return _checked(scene, out)


def remove_trigger_zone(scene: Doc, entity_id: str) -> Doc:
    """Stop the object being a trigger zone (its conversation stays)."""
    out = copy.deepcopy(scene)
    entity = find_entity(out, entity_id)
    event = zone_event(entity_id)
    _drop_behaviour(entity, "TriggerVolume")
    state = (entity.get("behaviour_config") or {}).get("SetGameStateOnEvent") or {}
    if state.get("event_type") == event:
        _drop_behaviour(entity, "SetGameStateOnEvent")
    dialogue = (entity.get("behaviour_config") or {}).get("Dialogue")
    if isinstance(dialogue, dict) and dialogue.get("start_event") == event:
        dialogue.pop("start_event", None)
    return _checked(scene, out)


# --- flags ------------------------------------------------------------------------------------


def flag_uses(rooms: dict[str, tuple[str, Doc]]) -> dict[str, list[str]]:
    """Every flag the project mentions, with where: ``{flag: ["Cemetery: Shovel sets it", ...]}``.

    ``rooms`` maps a room key to ``(label, scene)``. Flags have no separate list: a flag
    exists because something sets or checks it.
    """
    found: dict[str, list[str]] = {}

    def note(flag: Any, where: str) -> None:
        name = str(flag).strip()
        if name and where not in found.setdefault(name, []):
            found[name].append(where)

    def walk(value: Any, where: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("require_flags", "forbid_flags", "flags", "forbidden_flags"):
                    for flag in flag_list(item):
                        note(flag, f"{where} checks it")
                elif key in ("set_flags", "clear_flags"):
                    for flag in (item.keys() if isinstance(item, dict) else flag_list(item)):
                        note(flag, f"{where} {'sets' if key == 'set_flags' else 'clears'} it")
                else:
                    walk(item, where)
        elif isinstance(value, list):
            for item in value:
                walk(item, where)

    def flag_list(item: Any) -> list[str]:
        if isinstance(item, str):
            return [part.strip() for part in item.split(",") if part.strip()]
        return [str(x) for x in item] if isinstance(item, list) else []

    for _key, (label, scene) in rooms.items():
        for entity in entities(scene):
            walk({k: v for k, v in entity.items() if k not in ("x", "y")}, f"{label}: {entity.get('name') or 'object'}")
    return dict(sorted(found.items()))


# --- lighting -------------------------------------------------------------------------------
# Room lighting lives in the scene: ``lights`` (point lights the LightManager draws) and three room settings,
# each of which falls back to the project's when the room doesn't set it: ``lighting_enabled``,
# ``lighting_ambient_color`` (how light the room is away from the lamps) and ``lighting_shadows_mode``.

LIGHT_COLOURS: dict[str, str] = {"Warm": "#ffcc88", "White": "#ffffff", "Cold": "#88bbff",
                                 "Red": "#ff5555", "Green": "#66ff77", "Purple": "#bb77ff"}
AMBIENT_PRESETS: dict[str, list[int]] = {"Day": [255, 255, 255, 255], "Dusk": [150, 120, 140, 255],
                                         "Night": [60, 70, 110, 255], "Cave": [30, 30, 40, 255],
                                         "Black": [6, 6, 10, 255]}
FLICKER_DEFAULTS: Doc = {"flicker_amount": 0.2, "flicker_speed": 5.0}  # a torch; amount 0 would not move at all


def lights(scene: Doc) -> list[Doc]:
    value = scene.get("lights")
    return value if isinstance(value, list) else []


def _light(scene: Doc, index: int) -> Doc:
    items = lights(scene)
    if not 0 <= index < len(items) or not isinstance(items[index], dict):
        raise OpError("That light is no longer in this room.")
    return items[index]


def rgb(value: Any) -> list[int]:
    """A colour as ``[r, g, b]``: from ``"#rrggbb"`` or a list (anything else reads as white)."""
    if isinstance(value, str) and len(value.strip().lstrip("#")) == 6:
        try:
            text = value.strip().lstrip("#")
            return [int(text[i:i + 2], 16) for i in (0, 2, 4)]
        except ValueError:
            pass
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        try:
            return [max(0, min(255, int(c))) for c in value[:3]]
        except (TypeError, ValueError):
            pass
    return [255, 255, 255]


def _colour(value: Any) -> str | list[int]:
    if isinstance(value, str) and value in LIGHT_COLOURS:
        return LIGHT_COLOURS[value]
    if isinstance(value, (list, tuple)):
        if len(value) not in (3, 4):
            raise OpError("A colour needs red, green and blue.")
        return [int(_number(c, "Each colour part", 0, 255)) for c in value]
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
        return value.strip().lower()
    raise OpError(f"Unknown colour: {value!r}.")


SHADOW_SOFTNESS = ("sharp", "soft", "softer")  # shadow edges (engine/lighting/light_compositor.SOFTNESS)


SHADOW_QUALITY = ("low", "normal", "high")  # soft-edge smoothness against cost (light_compositor.QUALITY_SAMPLES)


def set_room_lighting(scene: Doc, *, enabled: Any = _UNSET, ambient: Any = _UNSET, shadows: Any = _UNSET,
                      softness: Any = _UNSET, edge: Any = _UNSET, shadow_strength: Any = _UNSET, quality: Any = _UNSET,
                      character_shadows: Any = _UNSET) -> Doc:
    """Change the room's lighting settings; ``None`` removes one, so the room follows the project again.

    ``softness`` is how soft shadow edges are: ``"sharp"``, ``"soft"`` or ``"softer"``. Fine-tuning:
    ``edge`` (the soft edge's width, 0-48 px, instead of the preset's), ``shadow_strength`` (0-1: how much
    of a lamp a wall blocks), ``quality`` (``"low"``, ``"normal"``, ``"high"``: smoother soft edges cost
    more) and ``character_shadows`` (whether characters cast shadows from lamps in this room).
    """
    out = copy.deepcopy(scene)
    settings = out.setdefault("settings", {})
    if not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    if enabled is not _UNSET:
        if enabled is None:
            settings.pop("lighting_enabled", None)
        else:
            settings["lighting_enabled"] = bool(enabled)
    if ambient is not _UNSET:
        if ambient is None:
            settings.pop("lighting_ambient_color", None)
        else:
            value = AMBIENT_PRESETS.get(ambient) if isinstance(ambient, str) else ambient
            if not isinstance(value, (list, tuple)) or len(value) not in (3, 4):
                raise OpError(f"Unknown room light: {ambient!r}.")
            settings["lighting_ambient_color"] = [int(_number(c, "Each colour part", 0, 255)) for c in value[:3]] + [255]
    if shadows is not _UNSET:
        if shadows is None:
            settings.pop("lighting_shadows_mode", None)
        elif shadows in ("hard", "none"):
            settings["lighting_shadows_mode"] = shadows
        else:
            raise OpError("Shadows are either 'hard' or 'none'.")
    if softness is not _UNSET:
        if softness is None:
            settings.pop("lighting_shadow_softness", None)
        elif softness in SHADOW_SOFTNESS:
            settings["lighting_shadow_softness"] = softness
            settings.pop("lighting_shadow_edge", None)  # a preset chosen: its own edge again
        else:
            raise OpError("Shadow edges are 'sharp', 'soft' or 'softer'.")
    if edge is not _UNSET:
        if edge is None or edge == "":
            settings.pop("lighting_shadow_edge", None)
        else:
            settings["lighting_shadow_edge"] = round(_number(edge, "The shadow edge", 0, 48), 1)
    if shadow_strength is not _UNSET:
        value = None if shadow_strength in (None, "") else round(_number(shadow_strength, "The shadow strength", 0, 1), 2)
        if value is None or value == 1.0:
            settings.pop("lighting_shadow_strength", None)  # full strength is the default
        else:
            settings["lighting_shadow_strength"] = value
    if quality is not _UNSET:
        if quality is None or quality == "normal":
            settings.pop("lighting_shadow_quality", None)  # normal is the default
        elif quality in SHADOW_QUALITY:
            settings["lighting_shadow_quality"] = quality
        else:
            raise OpError("Shadow quality is 'low', 'normal' or 'high'.")
    if character_shadows is not _UNSET:
        if character_shadows is None or character_shadows is True:
            settings.pop("lighting_character_shadows", None)  # on is the default
        else:
            settings["lighting_character_shadows"] = False
    return _checked(scene, out)


def add_light(scene: Doc, x: float, y: float, *, color: Any = "Warm", radius: Any = 160) -> tuple[Doc, int]:
    """Place a point light; returns the scene and the new light's index."""
    out = copy.deepcopy(scene)
    if not isinstance(out.get("lights"), list):
        out["lights"] = []
    out["lights"].append({"x": float(round(x)), "y": float(round(y)), "radius": _number(radius, "Size", 8, 4000),
                          "color": _colour(color), "mode": "soft"})
    return _checked(scene, out), len(out["lights"]) - 1


def set_light(scene: Doc, index: int, *, x: Any = _UNSET, y: Any = _UNSET, radius: Any = _UNSET, color: Any = _UNSET,
              flicker_enabled: Any = _UNSET, flicker_amount: Any = _UNSET, flicker_speed: Any = _UNSET,
              enabled: Any = _UNSET, shadows: Any = _UNSET, flicker: Any = _UNSET, flicker_strength: Any = _UNSET,
              flicker_brightness: Any = _UNSET, flicker_reach: Any = _UNSET, flicker_irregularity: Any = _UNSET,
              mode: Any = _UNSET, elevation: Any = _UNSET, intensity: Any = _UNSET) -> Doc:
    """Change a light: position, size (radius), colour (a name, "#rrggbb" or [r, g, b]), flicker, on/off,
    whether walls block it (``shadows``; on unless set off, when the room has shadows on), and its falloff
    (``mode``: "soft" or "hard"). In an HD-2D room a lamp hangs ``elevation`` px above the ground (1.5 m when
    unset) and shines with ``intensity`` (1 = normal).

    ``flicker`` is a preset: "steady" (none), "candle", "torch", "fire", "faulty" or "custom";
    ``flicker_strength`` scales it (1 = as the preset). Custom flicker: ``flicker_speed`` (wavers a
    second), ``flicker_brightness`` (0-1), ``flicker_reach`` (0-0.5), ``flicker_irregularity`` (0-1).
    Changing one of those on a named preset makes a custom copy of it. ``flicker_enabled`` alone (from before
    presets) still works: on fills in a torch-like amount and speed if the light has none. Anything else the
    light carries (keys from older editors) is kept.
    """
    from engine.lighting.flicker import FLICKER_NAMES, FLICKER_PRESETS, FLICKER_RANGES  # noqa: PLC0415

    fields = {"x": x, "y": y, "radius": radius, "color": color, "flicker_enabled": flicker_enabled,
              "flicker_amount": flicker_amount, "enabled": enabled, "shadows": shadows, "elevation": elevation,
              "intensity": intensity}
    out = copy.deepcopy(scene)
    light = _light(out, index)
    if mode is not _UNSET:
        if mode not in ("soft", "hard"):
            raise OpError("A light's mode is 'soft' or 'hard'.")
        light["mode"] = mode
    if flicker is not _UNSET:
        if flicker not in FLICKER_NAMES:
            raise OpError(f"Flicker is one of: {', '.join(FLICKER_NAMES)}.")
        light["flicker_enabled"] = flicker != "steady"
        if flicker != "steady":
            if (flicker == "custom" and light.get("flicker_preset") in FLICKER_PRESETS
                    and "flicker_brightness" not in light):  # a custom of the owner's own is kept
                _custom_from(light, FLICKER_PRESETS[light["flicker_preset"]])
            light["flicker_preset"] = flicker
    custom = {"speed": flicker_speed, "brightness": flicker_brightness, "reach": flicker_reach,
              "irregularity": flicker_irregularity}
    if any(value is not _UNSET for value in custom.values()):
        if light.get("flicker_preset") in FLICKER_PRESETS:  # tuning a preset: a custom copy of it
            _custom_from(light, FLICKER_PRESETS[light["flicker_preset"]])
            light["flicker_preset"] = "custom"
        for name, value in custom.items():
            if value is not _UNSET:
                low, high = FLICKER_RANGES[name]
                light[f"flicker_{name}"] = round(_number(value, f"Flicker {name}", low, high), 3)
    if flicker_strength is not _UNSET:
        light["flicker_strength"] = round(_number(flicker_strength, "Flicker strength", 0, 3), 2)
        if light["flicker_strength"] == 1.0:
            light.pop("flicker_strength")
    for key, value in fields.items():
        if value is _UNSET:
            continue
        if key in ("x", "y"):
            light[key] = float(round(_number(value, key, -100000, 100000)))
        elif key == "radius":
            light[key] = float(round(_number(value, "Size", 8, 4000)))
        elif key == "elevation":
            light[key] = round(_number(value, "Height", 0, 4000), 2)
        elif key == "intensity":
            light[key] = round(_number(value, "Brightness", 0, 10), 2)
        elif key == "color":
            light["color"] = _colour(value)
            light.pop("color_rgba", None)  # an older editor's override would hide the new colour
        elif key == "shadows":
            if value:
                light.pop("shadows", None)  # the default: no key, as older lights have
            else:
                light["shadows"] = False
        elif key in ("flicker_enabled", "enabled"):
            light[key] = bool(value)
            if key == "flicker_enabled" and value:
                for name, default in FLICKER_DEFAULTS.items():
                    if not light.get(name):
                        light[name] = default
        elif key == "flicker_amount":
            light[key] = _number(value, "Flicker amount", 0, 1)
    return _checked(scene, out)


def _custom_from(light: Doc, profile: Any) -> None:
    """Write a preset's values into the light's custom flicker settings (so "custom" starts from it)."""
    light["flicker_speed"] = profile.speed
    light["flicker_brightness"] = profile.brightness
    light["flicker_reach"] = profile.reach
    light["flicker_irregularity"] = profile.irregularity


def flicker_name(light: Doc) -> str:
    """The light's flicker as the Lighting panel names it: a preset, "custom", or "steady"."""
    if not light.get("flicker_enabled"):
        return "steady"
    preset = light.get("flicker_preset")
    return preset if isinstance(preset, str) and preset not in ("", "steady") else "custom"


def duplicate_light(scene: Doc, index: int, *, dx: float = 32, dy: float = -32) -> tuple[Doc, int]:
    """Copy a light a little to the side; returns the scene and the copy's index."""
    out = copy.deepcopy(scene)
    copied = copy.deepcopy(_light(out, index))
    copied.pop("id", None)
    copied["x"], copied["y"] = float(copied.get("x", 0)) + dx, float(copied.get("y", 0)) + dy
    out["lights"].append(copied)
    return _checked(scene, out), len(out["lights"]) - 1


def remove_light(scene: Doc, index: int) -> Doc:
    """Delete a light (later lights move down one index; a batch refuses a remove that would move or drop a light it added earlier)."""
    out = copy.deepcopy(scene)
    _light(out, index)
    del out["lights"][index]
    return _checked(scene, out)


# --- the shared player ----------------------------------------------------------------------
# A game has one player. Each room keeps only where its player starts (a thin ``{"id", "x", "y",
# "prefab_id": "player"}`` entity) and the definition (picture, size, collision, behaviours, animation)
# is the project's ``player`` prefab in ``assets/prefabs.json``, which the runtime already resolves.
# Rooms are expanded for editing (the player looks like any object to the ops) and split again when stored.

PLAYER_PREFAB = "player"
ROOM_PLAYER_FIELDS = ("id", "x", "y", "elevation")  # what a room decides about its player (where it starts, how
# high: Milestone 20A, its floor or ground there); everything else is shared


def shared_player_ids(scene: Doc) -> list[str]:
    """Ids of the room's entities that are the shared player."""
    return [str(e["id"]) for e in entities(scene) if e.get("prefab_id") == PLAYER_PREFAB and e.get("id")]


def thin_player(entity: Doc, shared: Doc | None = None) -> Doc:
    """A room's reference to the shared player: where it starts, nothing else. Its elevation is kept only when it
    differs from the one the shared definition carries (``shared``), if that carries one."""
    out: Doc = {key: copy.deepcopy(entity[key]) for key in ROOM_PLAYER_FIELDS if key in entity}
    if isinstance(shared, dict) and "elevation" in shared and out.get("elevation") == shared["elevation"]:
        out.pop("elevation")
    out["prefab_id"] = PLAYER_PREFAB
    return out


def player_definition(entity: Doc) -> Doc:
    """What every room's player shares: the entity without its room-specific fields."""
    return {k: copy.deepcopy(v) for k, v in entity.items() if k not in ROOM_PLAYER_FIELDS and k != "prefab_id"}


def expand_players(scene: Doc, definition: Doc | None) -> Doc:
    """The room as an editor sees it: each shared-player reference filled in from ``definition``."""
    ids = shared_player_ids(scene)
    if not ids or definition is None:
        return scene
    out = copy.deepcopy(scene)
    out["entities"] = [{**copy.deepcopy(definition), **{k: e[k] for k in ROOM_PLAYER_FIELDS if k in e}}
                       if e.get("id") in ids and e.get("prefab_id") == PLAYER_PREFAB else e for e in entities(out)]
    return out


def split_players(scene: Doc, ids: Iterable[str], shared: Doc | None = None) -> tuple[Doc, Doc | None]:
    """Undo ``expand_players`` after an edit: ``(room with thin references, the player's definition or None)``.

    The definition comes back as the edited player has it, so changing the player's picture in any room
    changes the one definition every room uses.
    """
    wanted = set(ids)
    definition: Doc | None = None
    out = copy.deepcopy(scene)
    rebuilt = []
    for entity in entities(out):
        if entity.get("id") in wanted and entity.get("prefab_id") != PLAYER_PREFAB:
            definition = player_definition(entity)
            if isinstance(shared, dict) and "elevation" in shared:  # (a hand-made definition's: left where it is)
                definition["elevation"] = copy.deepcopy(shared["elevation"])
            entity = thin_player(entity, shared)
        rebuilt.append(entity)
    out["entities"] = rebuilt
    return out, definition


def legacy_player(scene: Doc) -> Doc | None:
    """A room's own full player entity (the pre-sharing layout), or None: the room's player (in the runtime finder's
    order), unless that is the shared player's thin reference."""
    player = primary_player_payload(entities(scene))
    return None if player is None or player.get("prefab_id") else player


_FIELD_LABELS = {"sprite": "picture", "scale": "size", "flip_x": "mirroring", "components": "collision",
                 "solid": "collision", "sprite_sheet": "animation", "animations": "animation", "behaviours": "behaviours",
                 "behaviour_config": "behaviour settings", "name": "name", "tag": "tag"}


def player_differences(players: dict[str, Doc], reference: str) -> dict[str, list[str]]:
    """For each room whose player differs from ``reference``'s: what differs, in words (picture, size...)."""
    base = player_definition(players[reference])
    out: dict[str, list[str]] = {}
    for key, entity in players.items():
        if key == reference:
            continue
        other = player_definition(entity)
        labels = sorted({_FIELD_LABELS.get(k, k) for k in set(base) | set(other) if base.get(k) != other.get(k)})
        if labels:
            out[key] = labels
    return out


def player_prefab_entry(definition: Doc) -> Doc:
    """The ``assets/prefabs.json`` entry that holds the shared player."""
    return {"id": PLAYER_PREFAB, "display_name": str(definition.get("name") or "Player"), "tags": ["player"],
            "metadata": {"shared_player": True, "note": "the game's player: every room uses it"},
            "entity": copy.deepcopy(definition)}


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


# --- the room's wind and its decoration's motion (Milestone 20E) ----------------------------------------------------

def set_wind(scene: Doc, speed: Any = _UNSET, direction: Any = _UNSET, gust: Any = _UNSET) -> Doc:
    """The room's wind (``settings.wind``; engine.wind): only what is given changes. ``speed`` m/s (0-30; 0 calm:
    the key removed), ``direction`` degrees it blows toward (0 east, 90 north), ``gust`` 0-1 (how much it swells
    and drops). Its rain, snow and leaves fall in it (an effect with its own ``wind`` keeps that), its plants sway in
    it. (A room's wind that can't be read counts as calm here.)"""
    from engine.wind import WindError, parse_wind, stored  # noqa: PLC0415

    try:
        now = parse_wind((scene.get("settings") or {}).get("wind") if isinstance(scene.get("settings"), dict) else None)
    except WindError:
        now = parse_wind(None)
    given = {"speed": speed, "direction": direction, "gust": gust}
    try:
        wind = parse_wind({"speed": now.speed, "direction": now.direction, "gust": now.gust,
                           **{k: v for k, v in given.items() if v is not _UNSET}})
    except WindError as exc:
        raise OpError(str(exc)) from exc
    out = copy.deepcopy(scene)
    settings = out.get("settings")
    if settings is not None and not isinstance(settings, dict):
        raise OpError("This room's settings aren't readable.")
    saved = stored(wind)
    if saved:
        out.setdefault("settings", {})["wind"] = saved
    elif settings:
        settings.pop("wind", None)
    return _checked(scene, out)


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


# --- an HD-2D room made in Studio, its camera, sun and sky (Milestone 22A) -------------------------------------

HD2D_SIZE_M = (8.0, 256.0)  # a new HD-2D room's width and depth, metres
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


def make_hd2d_room(scene: Doc, scene_path: str, width_m: Any, depth_m: Any, *, outdoor: bool = True,
                   tilesets: list[tuple[str, int]] | None = None) -> tuple[Doc, str, Doc]:
    """Make the room an HD-2D room ``width_m`` x ``depth_m`` metres (8-256 each), as the HD-2D template makes its
    village (``engine.hd2d.starter_village``): a plain map of that size (Mesh Studio paints on it; HD-2D draws the
    models and the ground), the starter kit's grass over it, a gameplay camera framed for it (outdoor, or indoor:
    steeper and closer, a darker sky), Mesh's default sun; its player starts in its middle. Its 2D map and
    settings are replaced. Returns ``(scene,
    map_path, map_skeleton)``; the caller writes the map file (as for ``add_map``). The project needs the starter kit
    (``engine.hd2d.catalog.install_kit``) for its grass and models."""
    from engine.hd2d.starter_village import GRASS, INDOOR_VIEW, OUTDOOR_VIEW, SUN  # noqa: PLC0415

    size = []
    for name, value in (("width", width_m), ("depth", depth_m)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not HD2D_SIZE_M[0] <= float(value) <= HD2D_SIZE_M[1]:
            raise OpError(f"An HD-2D room's {name} must be {HD2D_SIZE_M[0]:g} to {HD2D_SIZE_M[1]:g} m (got {value!r}).")
        size.append(int(round(float(value))))
    w, d = size
    out = copy.deepcopy(scene)
    out.pop("tilemap", None)
    out, map_path, skeleton = add_map(out, scene_path, width=w, height=d, ground=STARTER_GRASS, tilesets=tilesets)
    view, pitch = (OUTDOOR_VIEW, 30.0) if outdoor else (INDOOR_VIEW, 55.0)
    camera = {"pitch": pitch, "fov": 12.0, "distance": round(view / 2 / math.tan(math.radians(12.0 / 2)), 3),
              "follow": "player", "bounds": [0.0, 0.0, w * 32.0, d * 32.0]}
    hd2d: Doc = {"structures": [], "camera": camera, "sun": {"direction": list(SUN), "color": "#fff0d8", "intensity": 1.0},
                 "ambient": 0.45 if outdoor else 0.55,
                 "ground": {"texture": GRASS, "from": [0, 0], "to": [w * 32.0, d * 32.0]}}
    if not outdoor:
        hd2d["sky"] = "#120e0b"  # dark around the room, as the template's cottage
    settings = out.setdefault("settings", {})
    settings["hd2d"] = hd2d
    settings["world_width"], settings["world_height"] = w * 32.0, d * 32.0
    for entity in entities(out):  # the player starts in the middle (a 2D room's corner start: squeezed into the
        if is_player_payload(entity):  # picture by the edge)
            entity["x"], entity["y"] = w * 16.0, d * 16.0
    return _checked_structures(_checked(scene, out)), map_path, skeleton


def hd2d_camera_of(scene: Doc) -> Doc:
    """The room's gameplay camera as Studio shows it: ``view`` (m of the world top to bottom at the player), ``pitch``
    and ``fov`` (degrees), ``height`` (m above the player's feet), ``bounded`` (it never shows past the room),
    ``ortho`` (flat, no perspective) and ``view_scale`` (what a bigger window shows: "fixed" or "window")."""
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    try:
        c = parse_hd2d((scene.get("settings") or {}).get("hd2d"), lenient=True).camera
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
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no 3D camera.")
    hd2d = _hd2d_block(out)
    now = hd2d_camera_of(scene)
    if preset is not _UNSET:
        if preset not in CAMERA_PRESETS:
            raise OpError(f"Camera preset must be one of {', '.join(CAMERA_PRESETS)} (got {preset!r}).")
        now.update(CAMERA_PRESETS[str(preset)])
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
    camera = dict(hd2d.get("camera") or {}) if isinstance(hd2d.get("camera"), dict) else {}
    camera.update(pitch=round(now["pitch"], 2), fov=round(now["fov"], 2), height=round(now["height"], 2),
                  ortho=bool(now["ortho"]),
                  distance=round(now["view"] / 2 / math.tan(math.radians(max(1e-3, now["fov"]) / 2)), 3))
    camera.setdefault("follow", "player")
    if view_scale is not _UNSET:
        from engine.hd2d.settings import VIEW_SCALES  # noqa: PLC0415

        if view_scale not in VIEW_SCALES:
            raise OpError(f"The camera's view_scale must be fixed or window (got {view_scale!r}).")
        camera["view_scale"] = view_scale
    ground = hd2d.get("ground") if isinstance(hd2d.get("ground"), dict) else None
    if now["bounded"]:
        if not camera.get("bounds"):
            if ground is None:
                raise OpError("This room has no ground for the camera to keep inside; set its edges by hand.")
            camera["bounds"] = [*map(float, ground.get("from", [0, 0])), *map(float, ground.get("to", [0, 0]))]
    else:
        camera.pop("bounds", None)
    hd2d["camera"] = camera
    return _checked_structures(_checked(scene, out))


def _expandable_size(scene: Doc) -> tuple[int, int]:
    """An HD-2D room's size in whole metres (= tiles), if its ground can be grown: flat (no sculpted heights, no
    paint), from the room's south-west corner, and its ground, map and world the same size. OpError says why not."""
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    settings = scene.get("settings") or {}
    hd2d = settings.get("hd2d")
    if not isinstance(hd2d, dict):
        raise OpError("This room isn't an HD-2D room; a 2D room's map is resized with Map: Resize....")
    if not isinstance(hd2d.get("ground"), dict):
        raise OpError("This room has no HD-2D ground to grow (its floor is all models).")
    try:
        ground = parse_hd2d({"ground": hd2d["ground"]}).ground
    except Hd2dSettingsError as err:
        raise OpError(f"This room's ground can't be read, so it isn't grown: {err}") from err
    if ground is None or ground.terrain is not None:
        raise OpError("This room's ground is sculpted or painted; only flat, unpainted ground can be grown for now.")
    if tuple(ground.lo) != (0.0, 0.0):
        raise OpError(f"This room's ground starts at {ground.lo[0]:g}, {ground.lo[1]:g} px, not at the room's "
                      "south-west corner, so it isn't grown.")
    w_px, d_px = ground.hi
    if w_px % TILE_SIZE or d_px % TILE_SIZE:
        raise OpError(f"This room's ground ({w_px / TILE_SIZE:g} x {d_px / TILE_SIZE:g} m) isn't whole metres, so it "
                      "isn't grown.")
    w, d = int(w_px // TILE_SIZE), int(d_px // TILE_SIZE)
    info = map_info(scene)
    if info is None or (info["width"], info["height"], info["tilewidth"], info["tileheight"]) != (w, d, TILE_SIZE, TILE_SIZE):
        size = "none" if info is None else f"{info['width']} x {info['height']} tiles"
        raise OpError(f"This room's map ({size}) doesn't match its ground ({w} x {d} m), so it isn't grown.")
    if (settings.get("world_width"), settings.get("world_height")) != (w_px, d_px):
        raise OpError(f"This room's world size ({settings.get('world_width')} x {settings.get('world_height')} px) "
                      f"doesn't match its ground ({w_px:g} x {d_px:g} px), so it isn't grown.")
    return w, d


def hd2d_room_size(scene: Doc) -> Doc:
    """``{width, depth}`` (m) of an HD-2D room's ground, and ``expandable`` with ``why`` not (``expand_hd2d_room``)."""
    try:
        w, d = _expandable_size(scene)
        return {"width": w, "depth": d, "expandable": True, "why": None}
    except OpError as err:
        hd2d = (scene.get("settings") or {}).get("hd2d") or {}
        to = (hd2d.get("ground") or {}).get("to") if isinstance(hd2d, dict) else None
        size = (to[0] / TILE_SIZE, to[1] / TILE_SIZE) if isinstance(to, list) and len(to) == 2 else (None, None)
        return {"width": size[0], "depth": size[1], "expandable": False, "why": str(err)}


def expand_hd2d_room(scene: Doc, width_m: Any, depth_m: Any) -> Doc:
    """Grow a flat HD-2D room to ``width_m`` x ``depth_m`` metres (each at least what it is, up to 256), east and
    north: its south-west corner, and so everything in it, stays where it is. Its ground, map (the new ground tiles
    the one tile along the edges it grows from; mixed edges are refused), world size and, where they were the room's
    edges, the camera's bounds grow together; bounds set otherwise are kept. Sculpted or painted ground, shrinking
    and mismatched room data are refused (OpError)."""
    old_w, old_d = _expandable_size(scene)
    size = []
    for name, value, now in (("width", width_m, old_w), ("depth", depth_m, old_d)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or float(value) != int(value) or not HD2D_SIZE_M[0] <= float(value) <= HD2D_SIZE_M[1]:
            raise OpError(f"The room's new {name} must be a whole number of metres, {HD2D_SIZE_M[0]:g} to "
                          f"{HD2D_SIZE_M[1]:g} (got {value!r}).")
        if int(value) < now:
            raise OpError(f"The room's {name} can only grow ({now} m now, {int(value)} m asked): shrinking isn't "
                          "supported.")
        size.append(int(value))
    w, d = size
    if (w, d) == (old_w, old_d):
        raise OpError(f"The room is already {w} x {d} m.")
    layer = next((lay for lay in scene["tilemap"]["tile_layers"] if lay.get("id") == GROUND), None)
    tile = 0
    if layer is not None:  # the new ground continues what is along the edges it grows from: one tile, or refused
        old = list(layer.get("tiles") or [])

        def at(row: int, col: int) -> int:
            i = row * old_w + col
            return int(old[i]) if i < len(old) else 0

        edge = ([at(row, old_w - 1) for row in range(old_d)] if w > old_w else []) \
            + ([at(0, col) for col in range(old_w)] if d > old_d else [])
        kinds = sorted(set(edge))
        if len(kinds) > 1:
            counts = ", ".join(f"tile {k}: {edge.count(k)}" for k in kinds)
            sides = " and ".join(s for s, grows in (("east", w > old_w), ("north", d > old_d)) if grows)
            both = " and " in sides
            raise OpError(f"The ground tiles along the room's {sides} edge{'s' if both else ''} aren't all one tile "
                          f"({counts}), so which tile the new ground should be can't be told; nothing was changed. Grow "
                          f"the room only {'one way' if both else 'the other way'}, or first make "
                          f"{'those edges' if both else 'that edge'} of its 2D map one ground tile.")
        tile = kinds[0]
    out = resize_map(scene, w, d)  # rows added at the top (north), columns at the right (east): nothing moves
    if layer is not None:
        shift = d - old_d
        for lay in out["tilemap"]["tile_layers"]:
            if lay.get("id") == GROUND:
                tiles = lay["tiles"]
                for row in range(d):
                    for col in range(w):
                        if row < shift or col >= old_w:  # only the new ground
                            tiles[row * w + col] = tile
    settings = out["settings"]
    hd2d = settings["hd2d"]
    hd2d["ground"]["to"] = [w * float(TILE_SIZE), d * float(TILE_SIZE)]
    camera = hd2d.get("camera")
    if isinstance(camera, dict) and isinstance(camera.get("bounds"), list) \
            and [float(v) for v in camera["bounds"]] == [0.0, 0.0, old_w * float(TILE_SIZE), old_d * float(TILE_SIZE)]:
        camera["bounds"] = [0.0, 0.0, w * float(TILE_SIZE), d * float(TILE_SIZE)]  # the room's edges: grown with it
    settings["world_width"], settings["world_height"] = w * float(TILE_SIZE), d * float(TILE_SIZE)
    return _checked_structures(_checked(scene, out))


def _sun_angles(direction: Any) -> tuple[float, float]:
    x, y, z = (float(v) for v in direction)
    length = math.sqrt(x * x + y * y + z * z) or 1.0
    return (math.degrees(math.atan2(x, y)) % 360.0, math.degrees(math.asin(max(-1.0, min(1.0, z / length)))))


def hd2d_sun_of(scene: Doc) -> Doc:
    """The room's sun and sky as Studio shows them: ``azimuth`` (the compass bearing the sun is in: 0 north, 90
    east), ``elevation`` (degrees above the horizon), ``color`` ("#rrggbb"), ``intensity``, ``ambient`` (0-1) and
    ``sky`` ("#rrggbb")."""
    from engine.hd2d.settings import Hd2dSettings, Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    try:
        hd = parse_hd2d((scene.get("settings") or {}).get("hd2d"), lenient=True)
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
    out = copy.deepcopy(scene)
    if not isinstance((out.get("settings") or {}).get("hd2d"), dict):
        raise OpError("This room isn't an HD-2D room, so it has no sun.")
    hd2d = _hd2d_block(out)
    now = hd2d_sun_of(scene)
    if preset is not _UNSET:
        if preset not in SUN_PRESETS:
            raise OpError(f"Sun preset must be one of {', '.join(SUN_PRESETS)} (got {preset!r}).")
        now.update(SUN_PRESETS[str(preset)])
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
    return _checked_structures(_checked(scene, out))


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


def _hd2d_block(out: Doc) -> Doc:
    hd2d = (out.get("settings") or {}).get("hd2d")
    if not isinstance(hd2d, dict):
        raise OpError("This room isn't an HD-2D room (it has no settings.hd2d), so it has no structures.")
    return hd2d


def _checked_structures(after: Doc) -> Doc:
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    settings = after.get("settings") or {}
    w, h = settings.get("world_width"), settings.get("world_height")
    size = (float(w), float(h)) if isinstance(w, (int, float)) and isinstance(h, (int, float)) else None
    try:
        parsed = parse_hd2d(settings.get("hd2d"), map_size_px=size, lenient=True)  # (its other parts: set aside)
    except Hd2dSettingsError as err:
        raise OpError(str(err)) from err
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
    taken = {s.get("id") for s in structures(scene) if isinstance(s, dict)} | _retired_here("structure")
    for i, st in enumerate(structures(scene)):
        if isinstance(st, dict) and not st.get("id"):
            taken.add(f"structure{i}")  # an id-less structure is known by its position
    base = slug(base) or "structure"
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}_{n}"
        n += 1
    return candidate


def _put_show_when(entry: Doc, show_when: Any) -> None:
    """Set (or, for None / ``{}``, clear) a structure's ``show_when``; its shape is checked by ``parse_hd2d`` after."""
    if show_when is None or show_when == {}:
        entry.pop("show_when", None)
    else:
        entry["show_when"] = copy.deepcopy(show_when)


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
    hd2d.setdefault("structures", []).append(entry)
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
    if find_structure(out, structure_id) is None:
        raise OpError(f"There is no structure '{structure_id}' in this room.")
    hd2d["structures"] = [s for s in structures(out) if not (isinstance(s, dict) and s.get("id") == structure_id)]
    return _checked_structures(out)


# --- sculpted ground (Milestone 20A, feasibility) ---------------------------------------------------------------

def _parsed_ground(scene: Doc) -> Any:
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415

    settings = scene.get("settings") or {}
    w, h = settings.get("world_width"), settings.get("world_height")
    size = (float(w), float(h)) if isinstance(w, (int, float)) and isinstance(h, (int, float)) else None
    raw = settings.get("hd2d")
    if isinstance(raw, dict):  # (the ground alone: not its scatter, up to 50,000 rows, nor its motion, read each time,
        raw = {k: v for k, v in raw.items() if k not in ("scatter", "motion", "rivers")}  # nor its rivers: one broken
        # river doesn't stop the ground being sculpted, painted or scattered on)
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
        root = _PROJECT.get()
        path = root / model if root is not None and not Path(model).is_absolute() else resolve_path(model)
        key = (str(path), path.stat().st_mtime)
        if key not in _MODELS_READ:
            _MODELS_READ[key] = load_glb(path)
        return _MODELS_READ[key]
    except (OSError, GlbError, ValueError):
        return None


def scatter_context(scene: Doc, models: Any = None) -> tuple[Any, list[tuple[str, tuple[float, float]]],
                                                              list[tuple[str, list[tuple[float, float]]]]]:
    """What scattering needs of an HD-2D room: its ``Ground`` (heights, materials, water, structures' footprints),
    and where people need to pass: spots (doors, arrivals, the player's start, the feet of walkable structures) and
    NPC routes (their waypoints). ``models``: already-read models by path (Mesh Studio's), else read from disk."""
    from engine.hd2d.scatter import ground_for  # noqa: PLC0415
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
    for s in structures(scene):
        if not isinstance(s, dict) or not isinstance(s.get("x"), (int, float)) or not isinstance(s.get("y"), (int, float)):
            continue
        model = (models or {}).get(s.get("model")) or _model_read(str(s.get("model")))
        scale, turn = float(s.get("scale") or 1.0), float(s.get("rotation") or 0.0)
        a = math.radians(turn)
        boxes, drawn = _ground_footprint(model)
        for x0, y0, x1, y1 in boxes:
            mx, my = (x0 + x1) / 2 * scale * PX_PER_M, (y0 + y1) / 2 * scale * PX_PER_M
            cx, cy = float(s["x"]) + mx * math.cos(a) - my * math.sin(a), float(s["y"]) + mx * math.sin(a) + my * math.cos(a)
            hw, hd = (x1 - x0) / 2 * scale * PX_PER_M, (y1 - y0) / 2 * scale * PX_PER_M
            footprints.append((cx, cy, hw, hd, turn))
        if drawn is not None:
            shapes.append((float(s["x"]), float(s["y"]), turn, scale * PX_PER_M, drawn))
        for col in model.colliders if model is not None else ():  # where a raised floor comes down to the ground:
            if col.kind not in ("floor", "solid") or not col.triangles:  # the foot of stairs or a ramp (not every
                continue  # side of a crate, a wall or a bridge's railing)
            corners = [p for tri in col.triangles for p in tri]
            low = [p for p in corners if p[2] < 0.2]
            if not low or max(p[2] for p in corners) < 0.3:
                continue
            fx, fy = sum(p[0] for p in low) / len(low) * scale * PX_PER_M, sum(p[1] for p in low) / len(low) * scale * PX_PER_M
            spots.append((f"the way onto '{s.get('id')}'",
                          (float(s["x"]) + fx * math.cos(a) - fy * math.sin(a), float(s["y"]) + fx * math.sin(a) + fy * math.cos(a))))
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
    be; else those that can be, each on its own (one broken river doesn't hide the others' water from scatter)."""
    from engine.hd2d.river import RiverError, parse_rivers  # noqa: PLC0415

    try:
        return parse_rivers(rivers(scene))
    except RiverError as err:
        if strict:
            raise OpError(str(err)) from err
    kept: list[Any] = []
    for raw in rivers(scene):
        try:
            kept.extend(parse_rivers([raw]))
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
    height = _ground_heights(scene)
    if height is None:
        return {}
    out: dict[str, tuple[str, str, str]] = {}
    for s in structures(scene):
        if not isinstance(s, dict) or not isinstance(s.get("x"), (int, float)) or not isinstance(s.get("y"), (int, float)):
            continue
        x, y, z = float(s["x"]), float(s["y"]), float(s.get("elevation") or 0.0)
        centre = height(x, y)
        if centre is None:
            continue
        around = [h for dx in (-48, 0, 48) for dy in (-48, 0, 48) if (h := height(x + dx, y + dy)) is not None]
        name = str(s.get("id"))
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
        here = height(float(st.get("x", 0.0)), float(st.get("y", 0.0)))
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
