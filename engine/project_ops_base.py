"""The op contract every project op shares (T3c S1): what an edit may refuse (``OpError``, ``_checked``), the "not
given" default, entity lookup, id allocation (``make_entity_id``) and its #462 R3 scoping, an object built from a prefab,
the project being edited, and reading an entity's behaviour config and show-when rule.

``engine.project_ops`` is the op namespace (``authoring``, Studio, tools and tests read ``ops.<name>``): it
re-exports every name here as the same object, permanently. Op modules import this module, never
``engine.project_ops`` (that would put them in its import cycle). It imports nothing else of the engine but
``project_context`` and ``scene_loader`` (and ``schema_validation``, lazily).
"""

from __future__ import annotations

import copy
import math
import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Iterator

from engine import project_context
from engine.scene_loader import SceneLoader, copy_json

Doc = dict[str, Any]


class OpError(ValueError):
    """The operation was rejected; ``str(err)`` is a user-facing reason."""


# The "not given" default of an op's optional settings (authoring.describe compares defaults with it by identity).
_UNSET: Any = object()


# --- lookup ---------------------------------------------------------------------------------


def entities(scene: Doc) -> list[Doc]:
    return [e for e in scene.get("entities") or [] if isinstance(e, dict)]


def both(shown: str, found: str) -> str:
    """One name, or both where they differ: "Beast (found as Wolf)"."""
    return shown if found == shown else f"{shown} (found as {found})"


def both_names(data: Any, default: Any) -> str:
    """How an object is listed for a creator or an AI: what it is called (``default``: where it has no name), and what the
    game finds it by where that is another name (``engine.entity_naming``: the two names)."""
    shown = str(data.get("name") or data.get("mesh_name") or default)
    return both(shown, str(data.get("mesh_name") or shown))


def way_out_of_a_shared_id(places: list[int]) -> str:
    """What to do about objects that share an id (``places``: where each is in the room's list of objects, first is 0)."""
    return (f"Nothing is changed, because a change by that id would reach all {len(places)} of them (or the wrong one). "
            f"One step on: give one of them an id of its own with the change {{\"op\": \"give_entity_new_id\", \"index\": "
            f"{places[-1]}}} (apply_changes; its place in the room's list of objects: they are at {places}), or change that "
            "object's \"id\" in the room's file. Then each can be read, changed and deleted by its own id.")


def find_entity(scene: Doc, entity_id: str) -> Doc:
    """The one object with this id. Two with it (an older room) are refused, never settled by order: a change would reach
    both, or the first (Studio's Delete, Copy and drag come here too)."""
    found = [(i, e) for i, e in enumerate(entities(scene)) if e.get("id") == entity_id]
    if len(found) > 1:
        who = ", ".join(f"'{e.get('name')}' (place {i})" for i, e in found)
        raise OpError(f"{len(found)} objects have the id '{entity_id}': {who}. " + way_out_of_a_shared_id([i for i, _e in found]))
    if found:
        return found[0][1]
    raise OpError(f"There is no object with id '{entity_id}' in this room.")


def find_by_ref(items: Iterable[Any], ref: Any, *, id_of: Callable[[Any], Any] = lambda e: e.get("id"),
                name_of: Callable[[Any], Any] = lambda e: e.get("name")) -> Any:
    """The one object ``ref`` means, the way every tool that reads, edits, debugs or deletes an object resolves it (one
    rule, here): its id first, then its name when exactly one object has it. An id that two objects have (an older room),
    or a name that several do, is refused with those objects named, never settled by order. An object whose name is
    another's id is still reached by its own id; the id of the first wins that text."""
    text = str(ref or "").strip()
    items = list(items)

    def who(found: list[Any]) -> str:
        return ", ".join(f"id '{id_of(e)}' (called '{name_of(e)}')" for e in found)

    def one_with_id(found: Any) -> Any:
        twins = [i for i, e in enumerate(items) if id_of(e) and id_of(e) == id_of(found)]
        if len(twins) > 1:  # (a name that finds one of two objects with one id would reach both: refused like the id)
            raise OpError(f"{len(twins)} objects have the id '{id_of(found)}': {who([items[i] for i in twins])}. "
                          + way_out_of_a_shared_id(twins))
        return found

    by_id = [e for e in items if id_of(e) == text]
    if by_id:
        return one_with_id(by_id[0])
    named = [e for e in items if name_of(e) == text]
    if len(named) > 1:
        raise OpError(f"{len(named)} objects are called '{text}'; use an id. They are {who(named)}.")
    if not named:
        raise OpError(f"There is no object '{text}' in this room.")
    return one_with_id(named[0])


def entity_ref(scene: Doc, ref: Any) -> str:
    """The id of the object ``ref`` names: its id, or its name when exactly one object has it (``find_by_ref``)."""
    found = find_by_ref(entities(scene), ref)
    if not found.get("id"):
        raise OpError(f"There is no object '{str(ref or '').strip()}' in this room.")
    return str(found["id"])


# --- id allocation and its #462 R3 scoping; the project being edited -----------------------

_RETIRED: ContextVar[Collection[str]] = ContextVar("mesh_retired_entity_ids", default=frozenset())
_ROOM: ContextVar[str | None] = ContextVar("mesh_editing_room", default=None)
_PLAYERS: ContextVar[Collection[str]] = ContextVar("mesh_editing_room_players", default=frozenset())
_SCOPE = "\x1f"  # (#462 R3: between a scoped id's parts, never in an id Mesh makes)


@contextmanager
def in_project(root: Path) -> Iterator[None]:
    """Alias of ``project_context.editing``: while editing the project at ``root`` (#391, #623), files its rooms name
    (a structure's model) are read from it, not from whatever project the process's own folder is in."""
    with project_context.editing(root):
        yield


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


def _had(prefix: str) -> set[str]:
    return {r[len(prefix):] for r in _RETIRED.get() if isinstance(r, str) and r.startswith(prefix)}


def _retired_here(kind: str, *scope: str) -> set[str]:
    """The ids things of ``kind`` have had this session in the room being edited (and ``scope`` in it: a line's
    object): none, outside Mesh Studio's edits."""
    room = _ROOM.get()
    if room is None:
        return set()
    return _had(scoped_id(kind, room, *scope) + _SCOPE)


def _sanitize_entity_id_token(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return "x"
    out: list[str] = []
    for ch in text:
        if ch.isalnum() or ch in {"_"}:
            out.append(ch)
        elif ch in {".", "-", ":", "/", "\\", " "}:
            out.append("_")
        else:
            out.append("_")
    collapsed = "".join(out)
    while "__" in collapsed:
        collapsed = collapsed.replace("__", "_")
    return collapsed.strip("_") or "x"


def _format_id_number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    text = f"{float(value):g}"
    text = text.replace("-", "m").replace(".", "p")
    return text


def make_entity_id(scene_path: str, prefab_id: str, x: float, y: float) -> str:
    stem = Path(str(scene_path)).stem
    stem = _sanitize_entity_id_token(stem)
    pid = _sanitize_entity_id_token(prefab_id)
    return f"{stem}_{pid}_{_format_id_number(x)}_{_format_id_number(y)}_0_0"


def unique_entity_id(scene: Doc, base: str) -> str:
    """``base`` (an id made from the room, type and spot), or ``base_2``, ``base_3``...: the first no object here has,
    nor any id ``retired_ids`` names."""
    taken, retired = {e.get("id") for e in entities(scene)}, _RETIRED.get()
    candidate, n = base, 2
    while candidate in taken or candidate in retired:
        candidate = f"{base}_{n}"
        n += 1
    return candidate


def build_prefab_entity_definition(
    match: dict[str, Any],
    prefab_name: str,
    x: float,
    y: float,
    scene: dict[str, Any],
    *,
    name: str | None = None,
    entity_id: str | None = None,
) -> dict[str, Any]:
    """Build a uniquely named entity definition from a prefab palette entry."""
    entity_def = copy.deepcopy(match.get("entity") or {})
    entity_def["x"] = float(x)
    entity_def["y"] = float(y)
    if entity_id:
        entity_def["id"] = str(entity_id)
    if name:
        entity_def["name"] = str(name)
    if "name" not in entity_def or not entity_def.get("name"):
        entity_def["name"] = f"{prefab_name}_{len(scene.get('entities', [])) + 1}"
    # (a renamed one keeps its old name as ``mesh_name``: the game counts by it)
    existing_names = {e.get(key) for e in scene.get("entities", []) if isinstance(e, dict) for key in ("name", "mesh_name")}
    base_name = str(entity_def["name"])
    counter = 1
    while entity_def["name"] in existing_names:
        entity_def["name"] = f"{base_name}_{counter}"
        counter += 1
    return entity_def


def slug(text: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return value or "room"


# --- validation -----------------------------------------------------------------------------

_LOADER = SceneLoader()


def scene_errors(scene: Doc) -> list[str]:
    report = _LOADER.validate_scene(_LOADER.apply_scene_defaults(copy_json(scene)))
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

    Three checks: the scene loader's (lenient, content-aware), the strict scene schema the
    runtime loads with, and that no number is NaN or infinite (any place or size an edit was given). Without the second,
    an edit could save a room that then fails to load.
    """
    def nonfinite(doc: Any) -> bool:  # (a number JSON can't write: a room saved with it is unreadable)
        stack = [doc]
        while stack:
            item = stack.pop()
            if isinstance(item, float):
                if not math.isfinite(item):
                    return True
            elif isinstance(item, dict):
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                stack.extend(v for v in item if not isinstance(v, (int, str)) or isinstance(v, bool))
        return False

    if nonfinite(after) and not nonfinite(before):
        raise OpError("A number in that edit is not finite (NaN or infinity).")
    new = [e for e in scene_errors(after) if e not in set(scene_errors(before))]
    if new:
        raise OpError(new[0])
    problem = _schema_problem(after)
    if problem and _schema_problem(before) is None:
        raise OpError(f"That would make the room unloadable: {problem}")
    return after


# --- an entity's behaviour config and show-when rule --------------------------------------


def entity_behaviours(entity: Doc) -> list[str]:
    names = []
    for entry in entity.get("behaviours") or []:
        name = entry if isinstance(entry, str) else (entry.get("type") if isinstance(entry, dict) else None)
        if name:
            names.append(str(name))
    return names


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
    # (what the game gives the object goes into it first, the one place an operation takes an object to change: an object that
    # only names its prefab gets the prefab's behaviours list and this behaviour's settings, so the edit adds to them instead
    # of replacing them; a conversation kept on the object itself (``dialogue``) becomes the Dialogue's own setting, which the
    # game reads first, so a change to it keeps the rest)
    if entity.get("prefab_id"):
        from engine.prefabs import config_to_edit, value_to_edit  # noqa: PLC0415

        has = value_to_edit(entity, "behaviours")
        if isinstance(has, list) and has:
            entity["behaviours"] = has
        from_prefab = config_to_edit(entity, behaviour)
        if from_prefab:
            entity.setdefault("behaviour_config", {})[behaviour] = from_prefab
    own = entity.get("dialogue")
    root = entity.get("behaviour_config")
    kept = (root.get("Dialogue") or {}).get("dialogue") if isinstance(root, dict) and isinstance(root.get("Dialogue"), dict) else None
    if behaviour == "Dialogue" and isinstance(own, dict) and not isinstance(kept, dict):
        entity.setdefault("behaviour_config", {}).setdefault("Dialogue", {})["dialogue"] = entity.pop("dialogue")
    if behaviour not in entity_behaviours(entity):
        if not create:
            return None
        entity.setdefault("behaviours", []).append(behaviour)
    root = entity.setdefault("behaviour_config", {})
    config: Doc = root.get(behaviour) if isinstance(root.get(behaviour), dict) else {}
    root[behaviour] = config
    return config


def _drop_behaviour(entity: Doc, behaviour: str) -> None:
    """Take ``behaviour`` away from ``entity``: from what the game gives it (an object that only names its prefab has the
    prefab's list, which stays but for this one), and nothing is written when it isn't there."""
    from engine.prefabs import value_to_edit  # noqa: PLC0415

    has = value_to_edit(entity, "behaviours") if entity.get("prefab_id") else entity.get("behaviours")
    has = has if isinstance(has, list) else []
    if behaviour not in entity_behaviours({"behaviours": has}):
        return
    entity["behaviours"] = [b for b in has if (b if isinstance(b, str) else (b or {}).get("type")) != behaviour]
    (entity.get("behaviour_config") or {}).pop(behaviour, None)


def show_when(entity: Doc) -> tuple[list[str], list[str]]:
    """``(flags that must be set, flags that must be clear)`` for the object to be there."""
    config = (entity.get("behaviour_config") or {}).get("ConditionalActivator")
    if "ConditionalActivator" not in entity_behaviours(entity) or not isinstance(config, dict):
        return [], []

    def names(value: Any) -> list[str]:  # (as the game reads it: scene_entity_gating.flag_names, which this module may not import)
        value = value.replace(";", ",").split(",") if isinstance(value, str) else value if isinstance(value, list) else []
        return [str(name).strip() for name in value if name and str(name).strip()]

    return names(config.get("require_flags") or config.get("flags")), names(config.get("forbid_flags"))


def _put_show_when(entry: Doc, show_when: Any) -> None:
    """Set (or, for None / ``{}``, clear) a structure's ``show_when``; its shape is checked by ``parse_hd2d`` after."""
    if show_when is None or show_when == {}:
        entry.pop("show_when", None)
    else:
        entry["show_when"] = copy.deepcopy(show_when)

def _merge_objects(current: Doc, patch: Doc) -> Doc:
    merged = dict(current)
    for key, value in patch.items():
        merged[key] = _merge_objects(merged[key], value) if isinstance(value, dict) and isinstance(merged.get(key), dict) \
            else copy.deepcopy(value)
    return merged


def _null_inside(value: Any) -> bool:
    return isinstance(value, dict) and any(v is None or _null_inside(v) for v in value.values())


def _put_move(entry: Doc, move: Any) -> None:
    """Set a structure's ``move``, or for None / ``{}`` clear it. An object is MERGED into the one it has, at every depth
    (``{"seconds": 2}`` keeps its ``to`` and ``when``; a list replaces whole), as a behaviour's settings are; to take a part
    out, clear it and give the whole again. Its shape is checked by ``parse_hd2d`` after (the settings' own words, in metres)."""
    if move is None or move == {}:
        entry.pop("move", None)
        return
    if not isinstance(move, dict):
        raise OpError("A structure's move must be an object like {\"to\": {\"up\": 3}, \"seconds\": 2, \"when\": "
                      "{\"require_flags\": [\"gate_open\"]}}; its offsets are in METRES (got " + repr(move) + ").")
    if _null_inside(move):
        raise OpError("A structure's move has a null inside it, and a patch can't take a part out that way. To take something "
                      "out, clear the move (null or {}) and give the whole again.")
    current = entry.get("move")
    entry["move"] = _merge_objects(current, move) if isinstance(current, dict) else copy.deepcopy(move)


# --- rooms, and the shared player (moved here from engine.project_ops, which loads arcade: this module doesn't) ------
def world_rooms(world: Doc) -> list[tuple[str, str, str]]:
    """``(key, label, path)`` for every room registered in the world, start room first."""
    listed = world.get("scenes")
    scenes: Doc = listed if isinstance(listed, dict) else {}  # (the game reads no rooms from any other shape)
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


PLAYER_PREFAB = "player"
ROOM_PLAYER_FIELDS = ("id", "x", "y", "elevation")  # what a room decides about its player (where it starts, how
# high: Milestone 20A, its floor or ground there); everything else is shared


def thin_player(entity: Doc, shared: Doc | None = None) -> Doc:
    """A room's reference to the shared player: where it starts, nothing else. Its elevation is kept only when it
    differs from the one the shared definition carries (``shared``), if that carries one."""
    out: Doc = {key: copy.deepcopy(entity[key]) for key in ROOM_PLAYER_FIELDS if key in entity}
    if isinstance(shared, dict) and "elevation" in shared and out.get("elevation") == shared["elevation"]:
        out.pop("elevation")
    out["prefab_id"] = PLAYER_PREFAB
    return out


def room_player(entity: Doc | None) -> Doc | None:
    """What a new room gets of the start room's player ``entity``: a reference to the shared player where it is one,
    else the copy itself."""
    return thin_player(entity) if entity is not None and entity.get("prefab_id") == PLAYER_PREFAB else entity
