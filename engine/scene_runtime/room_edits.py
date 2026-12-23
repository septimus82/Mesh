"""Edits made on a running room's live objects, brought to the room a save writes.

The room as its file has it (``SceneController.get_authored_scene_payload``) is what every room save writes; the scene
that runs is filled in from prefabs and changed by play. The room tools of ``mesh play`` edit both. The legacy editor
and the console's ``entity set``, ``spawn`` and ``spawn_like`` edit the live objects only: this module finds the room's
own entry for a live object and puts just the edit there, never what the prefab gives or play changed.

- ``record`` / ``add``: one edit, by the console, which knows what was typed.
- ``RoomEdits``: the legacy editor's. The game is paused while it is open, so what differs between ``start`` (it opened,
  or a room loaded while it was open) and ``absorb`` (it saves, closes or starts a play-test) was edited there.
"""
from __future__ import annotations

import copy
from typing import Any, Iterable

from engine.behaviours.utils import prepare_behaviour_configs
from engine.paths import resolve_path
from engine.prefabs import with_prefab
from engine.scene_runtime.persistence import _remove_runtime_only_entity_fields, live_objects

_MISSING = object()
MADE_IN_PLAY = "it was made during play: the room has no such object"
NO_ID = "it has no id, so after loading a save it can't be told from others like it"
NOT_KEPT = "the editor can't save this change"


def has_room(sc: Any) -> bool:
    """Whether ``sc`` runs a room that can be edited (not a stand-in, nor the empty state)."""
    return isinstance(getattr(sc, "_loaded_scene_source_data", None), dict) and callable(getattr(sc, "filled_in_room", None))


def _rooms(sc: Any) -> list[dict[str, Any]]:
    """The scenes an edit goes to: the authored room and, after loading a save, the scene its next save starts from."""
    from_save = sc._loaded_from_save
    rooms = [sc._loaded_scene_source_data]
    return [*rooms, from_save] if isinstance(from_save, dict) and from_save is not rooms[0] else rooms


def _entries(room: dict[str, Any]) -> list[Any]:
    entries = room.get("entities")
    if not isinstance(entries, list):
        entries = room["entities"] = []
    return entries


def _live(sc: Any, known: Iterable[tuple[Any, dict[str, Any] | None, Any]] = ()) -> list[
        tuple[Any, dict[str, Any] | None, dict[str, Any]]]:
    """Each live object that a save would hold: ``(sprite, its entry in the room or None, the object as it is now)``.
    ``known``: what this returned before; an object keeps its entry, whatever its name is now."""
    filled = sc.filled_in_room()
    source = _rooms(sc)[-1]  # (what ``filled_in_room`` fills in; an entry that isn't valid is left out there)
    valid = [e for e in _entries(source) if isinstance(e, dict) and sc.window.scene_loader.validate_entity(e).ok]
    places = {id(e): place for place, e in enumerate(valid)}
    found = []
    for sprite, index, entity in live_objects(
            sc, filled.get("entities"), known={id(sprite): places.get(id(entry)) for sprite, entry, _was in known}):
        name = getattr(sprite, "mesh_entity_data", {}).get("name")
        if isinstance(name, str) and name:
            entity["name"] = name  # (a save leaves it to the room)
        found.append((sprite, valid[index] if index is not None and index < len(valid) else None, entity))
    return found


def _label(entity: dict[str, Any]) -> str:
    return next((str(entity[key]) for key in ("id", "name", "mesh_name", "prefab_id") if entity.get(key)), "an object")


def _in_room(sc: Any, entry: dict[str, Any]) -> dict[str, Any] | None:
    """The authored room's own entry for ``entry``, which after loading a save is that save's. Of several with its id the
    one in its place, as ``saved_world.compose`` pairs them. None: the room has none, or it can't be told (no id)."""
    room, source = _entries(_rooms(sc)[0]), _entries(_rooms(sc)[-1])
    if any(e is entry for e in room):
        return entry
    if not entry.get("id"):
        return None
    room, source = ([e for e in entries if isinstance(e, dict) and e.get("id") == entry["id"]] for entries in (room, source))
    place = next((i for i, e in enumerate(source) if e is entry), len(room))
    return room[place] if place < len(room) else None


def _targets(sc: Any, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """``entry`` and, after loading a save, the authored room's own."""
    own = _in_room(sc, entry)
    return [entry] if own is None or own is entry else [entry, own]


def _why_not(entry: dict[str, Any]) -> str:
    return MADE_IN_PLAY if entry.get("id") else NO_ID


def _apply(entry: dict[str, Any], was: dict[str, Any], now: dict[str, Any],
           first: dict[str, Any], kept: dict[str, Any]) -> None:
    """Put on ``entry`` what differs between the object as it ``was`` and is ``now``. What is again as it was at ``first``
    is as the entry had it then (``kept``): an undone edit leaves nothing behind."""
    for key in sorted(was.keys() | now.keys()):
        before, value = was.get(key, _MISSING), now.get(key, _MISSING)
        if value == before:
            continue
        if value == first.get(key, _MISSING):
            value = kept.get(key, _MISSING)
        elif key == "behaviours" and _same_kinds(before, value):
            _apply_params(entry, before, value)
            continue
        elif key == "behaviour_config" and isinstance(before, dict) and isinstance(value, dict):
            _apply(entry.setdefault(key, {}), before, value, first.get(key) or {}, kept.get(key) or {})
            continue  # (behaviour by behaviour: the others still follow the prefab)
        if value is _MISSING:
            entry.pop(key, None)
        else:
            entry[key] = copy.deepcopy(value)


def _same_kinds(was: Any, now: Any) -> bool:
    return isinstance(was, list) and isinstance(now, list) and [b["type"] for b in was] == [b["type"] for b in now]


def _apply_params(entry: dict[str, Any], was: list[dict[str, Any]], now: list[dict[str, Any]]) -> None:
    """A behaviour's setting changed. The live object has it in ``behaviour_config`` too, and there is where the room gets
    it, unless the list it comes from sets it: that one wins, so then the room gets the list."""
    given = prepare_behaviour_configs(with_prefab(entry).get("behaviours") or [])
    for at, (before, after) in enumerate(zip(was, now)):
        params = given[at]["params"] if at < len(given) and given[at]["type"] == after["type"] else {}
        if any(key in params and value != before["params"].get(key, _MISSING) for key, value in after["params"].items()):
            own = entry.get("behaviours")
            if not isinstance(own, list) or len(own) != len(given):
                own = entry["behaviours"] = copy.deepcopy(given)
            own[at] = copy.deepcopy(after)


def new_entry(entity: dict[str, Any]) -> dict[str, Any]:
    """The room's entry for a new object: what its prefab doesn't give it already."""
    entity = dict(entity)
    _remove_runtime_only_entity_fields(entity)
    thin = {key: entity[key] for key in ("prefab_id", "variant_id") if key in entity}
    given = dict(with_prefab(thin)) if thin else {}
    if "behaviours" in given:
        given["behaviours"] = prepare_behaviour_configs(given["behaviours"])
    given = {key: value for key, value in given.items() if key not in thin}
    return {key: copy.deepcopy(value) for key, value in entity.items() if given.get(key, _MISSING) != value}


def entry_of(sc: Any, sprite: Any) -> dict[str, Any] | None:
    """The room's own entry for ``sprite``; None for an object play made."""
    return next((entry for live, entry, _entity in _live(sc) if live is sprite), None) if has_room(sc) else None


def record(sc: Any, sprite: Any, **fields: Any) -> str:
    """Set ``fields`` on the room's entry for ``sprite``. Returns why the room doesn't get them, or ""."""
    entry = entry_of(sc, sprite)
    if entry is None:
        return MADE_IN_PLAY
    for target in _targets(sc, entry):
        target.update(fields)
    return "" if _in_room(sc, entry) is not None else _why_not(entry)


def add(sc: Any, entry: dict[str, Any]) -> None:
    """Add an object to the room."""
    entry = copy.deepcopy(entry)
    for room in _rooms(sc) if has_room(sc) else []:
        _entries(room).append(entry)  # (the same one in both: it is one object, with an id or without)


def _fields(sc: Any) -> dict[str, list[dict[str, Any]]]:
    """Every object's data where the editor's tools leave edits that ``live_objects`` doesn't read: its entry in the scene
    that runs and its sprite's own data."""
    scene = sc.loaded_scene_data.get("entities") if isinstance(sc.loaded_scene_data, dict) else None
    found: dict[str, list[dict[str, Any]]] = {}
    for data in [*(scene if isinstance(scene, list) else []), *(getattr(s, "mesh_entity_data", None) for s in sc.all_sprites)]:
        if isinstance(data, dict):
            found.setdefault(_label(data), []).append(copy.deepcopy(
                {key: value for key, value in data.items() if key[:1] != "_" and key not in ("behaviours", "behaviour_config")}))
    return found


def _other_parts(sc: Any) -> dict[str, Any]:
    """The rest of the scene that runs, and of the room: lights, planes, .. (Not ``settings``: an edit of those reaches the
    room as it is made (``authored_settings_edit``), and a look that is only previewed is in the running scene alone.)"""
    scene, room = sc.loaded_scene_data, sc._loaded_scene_source_data
    return {key: copy.deepcopy((scene[key], room.get(key))) for key in scene.keys() - {"entities", "settings"}}


class RoomEdits:
    def __init__(self) -> None:
        self.unsaved: list[str] = []  # the edits that the room couldn't be given: nobody may say that they are saved
        self._lasting: list[str] = []  # (those of them that are only seen once)
        self._room: Any = None  # the authored room ``start`` saw. (Not the scene that runs: tools put a new dict there)
        self._objects: list[tuple[Any, dict[str, Any] | None, dict[str, Any]]] = []
        # each object as it was at first and its entry in each room then; by its entry, or its sprite when play made it
        self._first: dict[int, tuple[Any, dict[str, Any], list[dict[str, Any]]]] = {}
        self._fields: dict[str, list[dict[str, Any]]] = {}
        self._parts: dict[str, Any] = {}
        self._tiles: dict[str, list[int]] = {}
        self._file: bytes | None = None  # the room's file before the first save of these edits
        # for an undo: the object, and (room, place, entry) for each room that had it
        self._deleted: list[tuple[dict[str, Any], list[tuple[dict[str, Any], int, dict[str, Any]]]]] = []

    def file_before(self, path: str) -> bytes | None:
        """The room's file as it was before its first save since ``start``: when every edit is undone, a save writes these
        bytes again, not the same data in another layout."""
        if self._file is None:
            try:
                self._file = resolve_path(path).read_bytes()
            except OSError:
                return None  # (a room that isn't on disk yet)
        return self._file

    def start(self, sc: Any) -> None:
        room = sc._loaded_scene_source_data if has_room(sc) else None
        self._lasting = self.unsaved if room is not None and room is self._room else []  # (closed and opened again)
        self.unsaved, self._file, self._room = self._lasting, None, room
        self._objects, self._deleted, self._first = [], [], {}
        if room is not None:
            self._remember(sc)
            self._fields, self._parts = _fields(sc), _other_parts(sc)

    def _remember(self, sc: Any) -> None:
        self._objects = _live(sc, self._objects)
        self._tiles = {name: list(data) for name, data in _layer_data(sc).items()}
        for sprite, entry, now in self._objects:
            thing = sprite if entry is None else entry
            if id(thing) not in self._first:
                self._first[id(thing)] = thing, now, copy.deepcopy([] if entry is None else _targets(sc, entry))

    def absorb(self, sc: Any) -> None:
        """Bring what was edited to the room. ``unsaved`` names what it couldn't be given."""
        if not has_room(sc):
            return
        entries = {id(e) for e in _entries(_rooms(sc)[-1])}
        if self._room is not sc._loaded_scene_source_data or any(
                entry is not None and id(entry) not in entries for _sprite, entry, _was in self._objects):
            self.unsaved = ["what was edited since the editor lost sight of the room (load the room again)"]
            return
        self._restore_deleted(sc)
        by_entry = {id(entry): was for _sprite, entry, was in self._objects if entry is not None}
        known = {id(sprite) for sprite, _entry, _was in self._objects}
        here: set[int] = set()
        unsaved: list[str] = []
        for sprite, entry, now in _live(sc, self._objects):
            if entry is None and id(sprite) not in known:
                add(sc, new_entry(now))
            elif entry is None:
                if now != self._first[id(sprite)][1]:
                    unsaved.append(f"{_label(now)} ({MADE_IN_PLAY})")
            elif id(entry) in by_entry:
                here.add(id(entry))
                _entry, first, kept = self._first[id(entry)]
                for target, held in zip(_targets(sc, entry), kept):
                    _apply(target, by_entry[id(entry)], now, first, held)
                if now != first and _in_room(sc, entry) is None:
                    unsaved.append(f"{_label(now)} ({_why_not(entry)})")
        for _sprite, entry, was in self._objects:
            if entry is not None and id(entry) not in here:
                self._delete(sc, entry, was)
        unsaved += [f"{_label(was)}, deleted ({_why_not(places[-1][2])})" for was, places in self._deleted
                    if not any(room is self._room for room, _at, _entry in places)]
        self._lasting += self._absorb_tiles(sc)
        self._remember(sc)
        self.unsaved = list(dict.fromkeys([*self._lasting, *unsaved, *self._unseen(sc)]))

    def _unseen(self, sc: Any) -> list[str]:
        """What a tool changed where only the scene that runs has it: the room neither has it nor gets it."""
        held: dict[str, list[dict[str, Any]]] = {}
        for entity in [*(e for e in _entries(self._room) if isinstance(e, dict)), *(now for _s, _e, now in self._objects)]:
            held.setdefault(_label(entity), []).append(entity)
        unseen = []
        for label, all_now in _fields(sc).items():
            all_was = self._fields.get(label, [])
            for now in all_now if all_was else []:  # (else it is new)
                if now in all_was:
                    continue
                was = next((w for w in all_was if w not in all_now), all_was[0])
                keys = [key for key in sorted(was.keys() | now.keys())
                        if (value := now.get(key, _MISSING)) != was.get(key, _MISSING)
                        and not any(entity.get(key, _MISSING) == value for entity in held.get(label, []))]
                if keys:
                    unseen.append(f"{label}: {', '.join(keys)} ({NOT_KEPT})")
        for key, (now, in_room) in _other_parts(sc).items():
            was, was_in_room = self._parts.get(key, (None, None))
            if now != was and in_room == was_in_room and now != in_room:
                unseen.append(f"{key} ({NOT_KEPT})")
        return unseen

    def _delete(self, sc: Any, entry: dict[str, Any], was: dict[str, Any]) -> None:
        places = []
        targets = _targets(sc, entry)
        for room in _rooms(sc):
            entries = _entries(room)
            places += [(room, at, e) for at, e in enumerate(entries) if any(e is target for target in targets)]
            room["entities"] = [e for e in entries if not any(e is target for target in targets)]
        self._deleted.append((was, places))

    def _restore_deleted(self, sc: Any) -> None:
        """An undone delete: the room's own entry again, where it was."""
        if not self._deleted:
            return
        known = {id(sprite) for sprite, _entry, _was in self._objects}
        new = [(sprite, now) for sprite, entry, now in _live(sc, self._objects) if entry is None and id(sprite) not in known]
        for deleted in reversed(self._deleted):
            was, places = deleted
            back = next((sprite for key in ("id", "name") for sprite, now in new if now.get(key) and now[key] == was.get(key)), None)
            if back is None:
                continue
            for room, at, entry in places:
                _entries(room).insert(at, entry)
            self._objects.append((back, places[-1][2], was))
            new = [(sprite, now) for sprite, now in new if sprite is not back]
            self._deleted = [item for item in self._deleted if item is not deleted]

    def _absorb_tiles(self, sc: Any) -> list[str]:
        painted = {name: list(data) for name, data in _layer_data(sc).items() if self._tiles.get(name) != list(data)}
        placed: set[str] = set()
        for room in reversed(_rooms(sc)) if painted else []:  # (the authored room last: what is ``placed`` there counts)
            tilemap, placed = room.get("tilemap"), set()
            if not isinstance(tilemap, dict):
                continue
            if isinstance(tilemap.get("tile_layers"), list):  # (its tiles are in the room; else the map file's, overridden)
                for layer in tilemap["tile_layers"]:
                    if isinstance(layer, dict) and layer.get("id") in painted:
                        layer["tiles"] = painted[layer["id"]]
                        placed.add(layer["id"])
            else:
                tilemap.setdefault("overrides", {}).setdefault("layers", {}).update(painted)
                placed = set(painted)
        return [f"tiles of layer {name} ({NOT_KEPT})" for name in sorted(painted.keys() - placed)]


def _layer_data(sc: Any) -> dict[str, list[int]]:
    data = getattr(sc.tilemap_instance, "layer_data", None)
    return data if isinstance(data, dict) else {}
