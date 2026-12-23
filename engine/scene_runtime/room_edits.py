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
from typing import Any

from engine.behaviours.utils import prepare_behaviour_configs
from engine.paths import resolve_path
from engine.prefabs import with_prefab
from engine.scene_runtime.persistence import _remove_runtime_only_entity_fields, live_objects

_MISSING = object()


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


def _live(sc: Any) -> list[tuple[Any, dict[str, Any] | None, dict[str, Any]]]:
    """Each live object that a save would hold: ``(sprite, its entry in the room or None, the object as it is now)``."""
    filled = sc.filled_in_room()
    source = _rooms(sc)[-1]  # (what ``filled_in_room`` fills in; an entry that isn't valid is left out there)
    valid = [e for e in _entries(source) if isinstance(e, dict) and sc.window.scene_loader.validate_entity(e).ok]
    return [(sprite, valid[index] if index is not None and index < len(valid) else None, entity)
            for sprite, index, entity in live_objects(sc, filled.get("entities"))]


def _targets(sc: Any, entry: dict[str, Any]) -> list[dict[str, Any]]:
    """``entry`` and, after loading a save, the authored room's own entry with its id."""
    rooms = _rooms(sc)
    if len(rooms) == 1 or not entry.get("id"):
        return [entry]
    return [entry, *[e for e in _entries(rooms[0]) if isinstance(e, dict) and e.get("id") == entry["id"]][:1]]


def _apply(entry: dict[str, Any], was: dict[str, Any], now: dict[str, Any]) -> None:
    """Put on ``entry`` what differs between the object as it ``was`` and is ``now``."""
    for key in was.keys() - now.keys():
        entry.pop(key, None)
    for key, value in now.items():
        before = was.get(key, _MISSING)
        if before == value:
            continue
        if key == "behaviour_config" and isinstance(before, dict) and isinstance(value, dict):
            own = entry.setdefault(key, {})
            _apply(own, before, value)  # (behaviour by behaviour: the others still follow the prefab)
        else:
            entry[key] = copy.deepcopy(value)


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


def record(sc: Any, sprite: Any, **fields: Any) -> bool:
    """Set ``fields`` on the room's entry for ``sprite``. False: play made it, so the room has none."""
    entry = entry_of(sc, sprite)
    if entry is None:
        return False
    for target in _targets(sc, entry):
        target.update(fields)
    return True


def add(sc: Any, entry: dict[str, Any]) -> None:
    """Add an object to the room."""
    for room in _rooms(sc) if has_room(sc) else []:
        _entries(room).append(copy.deepcopy(entry))


class RoomEdits:
    def __init__(self) -> None:
        self._scene: Any = None  # the running scene ``start`` saw: another one (a room loaded, a rebuild) starts again
        self._objects: list[tuple[Any, dict[str, Any] | None, dict[str, Any]]] = []
        self._tiles: dict[str, list[int]] = {}
        self._file: bytes | None = None  # the room's file before the first save of these edits
        self._deleted: list[tuple[int, dict[str, Any], dict[str, Any]]] = []  # (place, entry, object): for an undo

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
        self._file = None
        if not has_room(sc):
            self._scene = None
            return
        self._scene, self._deleted = sc.loaded_scene_data, []
        self._remember(sc)

    def _remember(self, sc: Any) -> None:
        self._objects = _live(sc)
        self._tiles = {name: list(data) for name, data in _layer_data(sc).items()}

    def absorb(self, sc: Any) -> None:
        if self._scene is None or self._scene is not sc.loaded_scene_data:
            return  # (nothing started on this scene: nothing was edited on its live objects)
        by_sprite = {id(sprite): (entry, entity) for sprite, entry, entity in self._objects}
        by_entry = {id(entry): entity for _sprite, entry, entity in self._objects if entry is not None}
        here: set[int] = set()
        for sprite, entry, now in _live(sc):
            if entry is None and id(sprite) not in by_sprite:
                entry = self._restored(sc, now)
                if entry is None:
                    add(sc, new_entry(now))
                    continue
                by_entry[id(entry)] = next(was for _at, deleted, was in self._deleted if deleted is entry)
                self._deleted = [item for item in self._deleted if item[1] is not entry]
            if entry is None:
                continue  # (play made it: not the room's)
            here.add(id(entry))
            was = by_entry.get(id(entry))
            if was is not None:
                for target in _targets(sc, entry):
                    _apply(target, was, now)
        for _sprite, entry, was in self._objects:
            if entry is not None and id(entry) not in here:
                self._delete(sc, entry, was)
        self._absorb_tiles(sc)
        self._remember(sc)

    def _delete(self, sc: Any, entry: dict[str, Any], was: dict[str, Any]) -> None:
        entries = _entries(_rooms(sc)[-1])
        self._deleted.append((next(i for i, e in enumerate(entries) if e is entry), entry, was))
        for target in _targets(sc, entry):
            for room in _rooms(sc):
                room["entities"] = [e for e in _entries(room) if e is not target]

    def _restored(self, sc: Any, now: dict[str, Any]) -> dict[str, Any] | None:
        """An undone delete: the room's own entry again, where it was."""
        for key in ("id", "name"):
            for at, entry, was in self._deleted:
                if now.get(key) and was.get(key) == now[key]:
                    for room in _rooms(sc):
                        _entries(room).insert(at, entry)
                    return entry
        return None

    def _absorb_tiles(self, sc: Any) -> None:
        painted = {name: list(data) for name, data in _layer_data(sc).items() if self._tiles.get(name) != list(data)}
        for room in _rooms(sc) if painted else []:
            tilemap = room.get("tilemap")
            if not isinstance(tilemap, dict):
                continue
            if isinstance(tilemap.get("tile_layers"), list):  # (its tiles are in the room; else the map file's, overridden)
                for layer in tilemap["tile_layers"]:
                    if isinstance(layer, dict) and layer.get("id") in painted:
                        layer["tiles"] = painted[layer["id"]]
            else:
                tilemap.setdefault("overrides", {}).setdefault("layers", {}).update(painted)


def _layer_data(sc: Any) -> dict[str, list[int]]:
    data = getattr(sc.tilemap_instance, "layer_data", None)
    return data if isinstance(data, dict) else {}
