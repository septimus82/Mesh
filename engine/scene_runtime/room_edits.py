"""Edits made on a running room's live objects, brought to the room a save writes, and checked there.

The room as its file has it (``SceneController.get_authored_scene_payload``) is what every room save writes; the scene
that runs is filled in from prefabs and changed by play. The room tools of ``mesh play`` edit both. The legacy editor
and the console's ``entity set``, ``entity beh set``, ``spawn`` and ``spawn_like`` edit what runs: this module puts just the
edit in the room, never what the prefab gives or play changed.

- ``record`` / ``add``: one edit, by the console, which knows what was typed.
- ``RoomEdits``: the legacy editor's. **What is an edit:** the game is paused while the editor is open, so what changed since
  it opened (or the room loaded, or a play-test ended) is one, and everything else must be as the room had it.

**What the file must hold** is checked, not assumed: the room to write is filled in by the loader, as the game would, and
compared with what the editor shows. Each difference is named in ``unsaved``, and nobody may say that it is saved.
"""
from __future__ import annotations

import copy
import json
from typing import Any, Callable

from engine.behaviours.utils import build_behaviour_config_map, prepare_behaviour_configs
from engine.paths import resolve_path
from engine.prefabs import with_prefab
from engine.scene_loader import DEFAULT_ENTITY
from engine.scene_runtime.persistence import live_objects
from engine.schema_validation import schema_errors

_MISSING: Any = object()
_PLACE = {"x", "y", "scale", "rotation"}  # (an object is where its sprite is: the running scene's entry only follows)
MADE_IN_PLAY = "it was made during play: the room has no such object"
NO_ID = "it has no id, so after loading a save it can't be told from others like it"
TWO = "more than one object has this id or name, so it can't be told whose it is"
OTHER = "the object itself was changed to another value, which is saved"
NOT_KEPT = "can't be saved with the room"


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


def _label(entity: dict[str, Any]) -> str:
    return next((str(entity[key]) for key in ("id", "mesh_name", "name", "prefab_id") if entity.get(key)), "an object")


# ------------------------------------------------------------------------------ an object, as it can be compared


def _nothing(value: Any) -> bool:
    """No value and an empty one are the same: a behaviour gives itself the settings it wasn't given."""
    return value is _MISSING or value is None or value in ("", [], {})


def _plain(value: Any) -> Any:
    """``value`` as a file would give it back."""
    return json.loads(json.dumps(value, default=str))


def _as_shown(entity: dict[str, Any]) -> dict[str, Any]:
    """``entity`` (filled in, or a live object's data) in the one form both are compared in: its name is the one the game
    calls it by, a behaviour's settings are those it gets (``create_sprite``), a default or empty value is left out."""
    shown: dict[str, Any] = _plain({key: value for key, value in entity.items() if key[:1] != "_"})
    rows = prepare_behaviour_configs(shown.get("behaviours") or [])
    names = [shown.pop(key, None) for key in ("mesh_name", "name")] + [shown.get("prefab_id")]
    shown["name"] = next((name for name in names if name), None)
    shown["behaviours"] = [row["type"] for row in rows]
    shown["behaviour_config"] = {key: value for key, value in build_behaviour_config_map(shown, rows).items() if value}
    if isinstance(shown.get("components"), dict):
        shown["components"].pop("transform", None)  # (the Inspector's copy of x, y and rotation)
    shown.pop("default_animation", None)  # (the animator's note)
    return {key: value for key, value in shown.items()
            if not _nothing(value) and value != DEFAULT_ENTITY.get(key, _MISSING)}


def _live(sprite: Any, entity: dict[str, Any]) -> dict[str, Any]:
    """The live object as it is now: its own data, with its place, name and behaviours as the game has them."""
    data = getattr(sprite, "mesh_entity_data", None)
    return {**(data if isinstance(data, dict) else {}), "mesh_name": getattr(sprite, "mesh_name", None),
            **{key: entity[key] for key in ("x", "y", "scale", "rotation", "layer", "behaviours") if key in entity}}


def _filled(sc: Any, room: dict[str, Any]) -> tuple[dict[str, Any], dict[int, dict[str, Any]]]:
    """``room`` as the game would build it, and its objects as shown, by their place in it (one that isn't valid has none)."""
    scene = sc.window.scene_loader.filled_in(room, str(sc.current_scene_path or ""))
    valid = [at for at, e in enumerate(_entries(room)) if isinstance(e, dict) and sc.window.scene_loader.validate_entity(e).ok]
    return scene, {at: _as_shown(entity) for at, entity in zip(valid, scene["entities"])}


def _differences(was: Any, now: Any, had: Any, has: Any) -> list[str]:
    """Where a filled-in file (it ``had`` a value, now it ``has`` one) isn't what is shown (it ``was``, and is ``now``).
    What didn't change must be as it was in the file: play and the game's own additions make the two differ."""
    if now == has or (was == now and had == has) or (has is _MISSING and _nothing(now)):
        return []
    if isinstance(now, dict) and isinstance(has, dict):
        parts = [part if isinstance(part, dict) else {} for part in (was, now, had, has)]
        return [f"{key}{'.' if rest else ''}{rest}" for key in sorted({key for part in parts for key in part})
                for rest in _differences(*(part.get(key, _MISSING) for part in parts))]
    if isinstance(now, list) and isinstance(was, list) and isinstance(had, list):
        added = [item for item in was if item not in had]  # (by the game: a theme's light)
        if [item for item in now if item not in added] == has:
            return []
    return [""]


# ----------------------------------------------------------------------------------------- an edit, put on an entry


def _put(entry: dict[str, Any], key: str, was: Any, value: Any) -> None:
    """Give ``entry`` the shown ``value`` of ``key``, which ``was`` another, unless the room format doesn't take it (then the check names it)."""
    before, faults = copy.deepcopy(entry), len(schema_errors(entry, "entity.schema.json"))
    if key == "behaviour_config":
        _put_settings(entry, *(part if isinstance(part, dict) else {} for part in (was, value)))
    elif key == "behaviours":
        given = prepare_behaviour_configs(with_prefab(entry).get(key) or [])
        entry[key] = [next((copy.deepcopy(row) for row in given if row["type"] == name), name)
                      for name in (value if isinstance(value, list) else [])]
    elif key == "name":
        entry["mesh_name" if entry.get("prefab_id") or "mesh_name" in entry else key] = value  # (a prefab owns the name)
    else:
        kept = entry.get(key)
        entry.pop(key, None)
        if value is not _MISSING:
            entry[key] = copy.deepcopy(value)
            if key == "components" and isinstance(kept, dict) and "transform" in kept:
                entry[key]["transform"] = kept["transform"]
        elif key in with_prefab(entry):  # (over the prefab's own)
            entry[key] = copy.deepcopy(DEFAULT_ENTITY.get(key, ""))
    if len(schema_errors(entry, "entity.schema.json")) > faults:
        entry.clear()
        entry.update(before)


def _put_settings(entry: dict[str, Any], was: dict[str, Any], now: dict[str, Any]) -> None:
    """The settings that differ, behaviour by behaviour: the others still follow the prefab. (The room format replaces a
    behaviour's settings as a whole, so its other ones go along.) A setting in the list of behaviours, the room's or the
    prefab's, wins over ``behaviour_config``: where one is in the way, the room needs the list."""
    given = _as_shown(with_prefab(entry)).get("behaviour_config", {})
    for name in sorted(name for name in was.keys() | now.keys() if was.get(name, {}) != now.get(name, {})):
        before, after, settings = was.get(name, {}), now.get(name, {}), dict(given.get(name, {}))
        for key in before.keys() | after.keys():
            if after.get(key, _MISSING) == before.get(key, _MISSING):
                continue
            if key not in after:
                settings.pop(key, None)
            elif key in settings or not _nothing(after[key]):
                settings[key] = copy.deepcopy(after[key])
        if settings == given.get(name, {}):
            continue
        entry.setdefault("behaviour_config", {})[name] = settings
        rows = copy.deepcopy(prepare_behaviour_configs(with_prefab(entry).get("behaviours") or []))
        mine = [row for row in rows if row["type"] == name]
        if any(settings.get(key, _MISSING) != value for row in mine for key, value in row["params"].items()):
            for row in mine:
                row["params"] = copy.deepcopy(settings)
            entry["behaviours"] = rows


def _put_all(sc: Any, entry: dict[str, Any], was: dict[str, Any], now: dict[str, Any]) -> dict[str, Any]:
    """Give ``entry`` what differs between two shown forms of its object."""
    for key in sorted(was.keys() | now.keys(), key=lambda name: (name == "behaviour_config", name)):
        if was.get(key, _MISSING) != now.get(key, _MISSING):
            _put(entry, key, was.get(key, _MISSING), now.get(key, _MISSING))
    return entry


def new_entry(sc: Any, entity: dict[str, Any]) -> dict[str, Any]:
    """The room's entry for a new object: what its prefab doesn't give it already."""
    entry = {key: entity[key] for key in ("id", "prefab_id", "variant_id", "x", "y") if entity.get(key) is not None}
    return _put_all(sc, entry, _filled(sc, {"entities": [entry]})[1].get(0, {}), _as_shown(entity))


# ----------------------------------------------------------------------------------------------------- the console


def _found(sc: Any, sprite: Any) -> int | None:
    """The place in the room (after loading a save, in that save's) of the entry ``sprite`` is; None: play made it."""
    return next((index for live, index, _entity in _objects(sc) if live is sprite), None)


def _objects(sc: Any) -> list[tuple[Any, int | None, dict[str, Any]]]:
    """Each live object that a save would hold: ``(sprite, the place of its entry in the room or None, as it is now)``."""
    scene, had = _filled(sc, _rooms(sc)[-1])
    places = list(had)
    return [(sprite, places[index] if index is not None and index < len(places) else None, _as_shown(_live(sprite, entity)))
            for sprite, index, entity in live_objects(sc, scene["entities"])]


def _place_in(room: dict[str, Any], source: dict[str, Any], place: int) -> int | None:
    """Where ``room`` has the object at ``place`` in ``source``, which after loading a save is that save's. Of several with
    its id the one in its turn, as ``saved_world.compose`` pairs them. None: it has none, or it can't be told (no id)."""
    if room is source:
        return place
    entry = _entries(source)[place]
    for at, other in enumerate(_entries(room)):
        if other is entry:
            return at
    if not entry.get("id"):
        return None
    mine, others = ([at for at, e in enumerate(_entries(r)) if isinstance(e, dict) and e.get("id") == entry["id"]]
                    for r in (source, room))
    turn = mine.index(place)
    return others[turn] if turn < len(others) else None


def entry_of(sc: Any, sprite: Any) -> dict[str, Any] | None:
    """The room's own entry for ``sprite``; None for an object play made."""
    place = _found(sc, sprite) if has_room(sc) else None
    return _entries(_rooms(sc)[-1])[place] if place is not None else None


def record(sc: Any, sprite: Any, fields: dict[str, Any], settings_of: str = "") -> str:
    """Put what was typed on the room's entry for ``sprite``: ``fields``, or with ``settings_of`` those settings of that
    behaviour. Returns why the room doesn't have it now, or ""."""
    if not has_room(sc) or sc.open_edits is not None:
        return ""  # (the open editor saves what runs)
    why = _record(sc, sprite, settings_of, fields)
    if why:
        sc.unsaved_edits.append(f"{_label(getattr(sprite, 'mesh_entity_data', {}))}: {', '.join(fields)} ({why})")
    return why


def _record(sc: Any, sprite: Any, settings_of: str, fields: dict[str, Any]) -> str:
    place = _found(sc, sprite)
    if place is None:
        return MADE_IN_PLAY
    source, why = _rooms(sc)[-1], ""
    for room in reversed(_rooms(sc)):
        at = _place_in(room, source, place)
        if at is None:
            return NO_ID if not _entries(source)[place].get("id") else MADE_IN_PLAY
        entry = _entries(room)[at]
        before, was, shown = copy.deepcopy(entry), _as_shown(with_prefab(entry)), dict(fields)
        if settings_of:
            config = was.get("behaviour_config", {})
            shown = {"behaviour_config": {**config, settings_of: {**config.get(settings_of, {}), **fields}}}
        shown = _plain(shown)
        for key, value in shown.items():
            _put(entry, key, was.get(key, _MISSING), value)
        has = _filled(sc, room)[1].get(at, {})
        wanted = _as_shown({**has, **shown})
        why = NOT_KEPT if any(_differences(_MISSING, wanted.get(key, _MISSING), _MISSING, has.get(key, _MISSING)) for key in shown) else ""
        if why:
            entry.clear()
            entry.update(before)
    return why


def add(sc: Any, entry: dict[str, Any]) -> None:
    """Add an object to the room."""
    entry = copy.deepcopy(entry)
    for room in _rooms(sc) if has_room(sc) and sc.open_edits is None else []:
        _entries(room).append(entry)  # (the same one in both: it is one object, with an id or without)


# ----------------------------------------------------------------------------------------------- the legacy editor


def _in_scene(sc: Any) -> list[dict[str, Any]]:
    """The objects' entries in the scene that runs: some of the editor's tools edit only those."""
    entries = sc.loaded_scene_data.get("entities") if isinstance(sc.loaded_scene_data, dict) else None
    return [_as_shown(e) for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def _flat(shown: dict[str, Any]) -> dict[str, Any]:
    """``shown`` with each setting of a behaviour as a field of its own ("behaviour_config/LightSource/offset_x"), without the
    object's place: two tools may each have changed one of them."""
    flat = {key: value for key, value in shown.items() if key not in _PLACE and key != "behaviour_config"}
    for name, settings in shown.get("behaviour_config", {}).items():
        flat.update({f"behaviour_config/{name}/{key}": value for key, value in settings.items()})
    return flat


def _with(shown: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """``shown`` with some of its ``_flat`` fields changed."""
    out = copy.deepcopy(shown)
    for key, value in changes.items():
        where, *path = out, *key.split("/", 2)
        for part in path[:-1]:
            where = where.setdefault(part, {})
        where.pop(path[-1], None)
        if value is not _MISSING:
            where[path[-1]] = value
    return out


def _turns(shown: list[dict[str, Any]]) -> list[tuple[str, int]]:
    """Who each of ``shown`` is: its label, and which of those with it."""
    seen: dict[str, int] = {}
    out = []
    for label in map(_label, shown):
        out.append((label, seen.get(label, 0)))
        seen[label] = seen.get(label, 0) + 1
    return out


def _other_parts(sc: Any) -> dict[str, Any]:
    """The rest of the scene that runs: settings, lights, planes, .. (Its map's tiles: ``_tiles``.)"""
    parts: dict[str, Any] = _plain({key: value for key, value in sc.loaded_scene_data.items() if key not in ("entities", "tilemap")})
    return parts


def _tiles(sc: Any) -> dict[str, list[int]]:
    data = getattr(sc.tilemap_instance, "layer_data", None)
    return {name: list(tiles) for name, tiles in data.items()} if isinstance(data, dict) else {}


class _Object:
    """An object in the editor: as it was when the editor opened (or made it), and as it is."""

    def __init__(self, sprite: Any, place: int | None, was: dict[str, Any], *, new: bool = False) -> None:
        self.sprite, self.place, self.new = sprite, place, new
        self.was, self.now = was, was
        self.in_scene_was: dict[str, Any] = {}  # its entry in the scene that runs (``_flat``)
        self.in_scene: dict[str, Any] = {}
        self.unsure: dict[str, str] = {}  # what a tool changed there that isn't written, and why

    def shown(self) -> dict[str, Any]:
        """What the editor shows: the live object, and what a tool changed only in the running scene."""
        return _with(self.now, {key: value for key, value in self.changed_in_scene().items() if key not in self.unsure})

    def changed_in_scene(self) -> dict[str, Any]:
        if not self.in_scene:
            return {}  # (the scene that runs has no entry for it)
        keys = self.in_scene.keys() if self.new else self.in_scene_was.keys() | self.in_scene.keys()
        return {key: self.in_scene.get(key, _MISSING) for key in keys
                if self.in_scene.get(key, _MISSING) != self.in_scene_was.get(key, _MISSING)}


class RoomEdits:
    """The edits since the editor opened. Nothing is carried from one save to the next: each builds the room anew from the
    authored one, which stays as it is until the editor closes, so what is undone was never there."""

    def __init__(self, end_preview: Callable[[], Any]) -> None:
        self._end_preview = end_preview  # (a look that is only tried on is not the room's)
        self.unsaved: list[str] = []  # what ``room`` couldn't give the file of what is shown
        self._objects: list[_Object] = []
        self._made: dict[int, tuple[Any, dict[str, Any]]] = {}
        self._file: bytes | None = None  # the room's file before the first save of these edits

    def start(self, sc: Any) -> None:
        """The editor opened, or shows a room anew: what changes from here is an edit."""
        self._file, self.unsaved, self._made, self._objects = None, [], {}, []
        if not has_room(sc):
            return
        sc.open_edits = self
        self._entries = _turns([e if isinstance(e, dict) else {} for e in _entries(_rooms(sc)[-1])])
        self._scene_had, self._had = _filled(sc, sc._loaded_scene_source_data)
        self._objects = [_Object(sprite, place, shown) for sprite, place, shown in _objects(sc)]
        self._scene = _in_scene(sc)
        entries = dict(zip(_turns(self._scene), self._scene))
        for thing, who in zip(self._objects, _turns([thing.was for thing in self._objects])):
            thing.in_scene_was = _flat(entries.get(who, {}))
        self._parts, self._tiles = _other_parts(sc), _tiles(sc)
        self._had_settings = "settings" in sc._loaded_scene_source_data

    def made(self, sprite: Any) -> None:
        """The editor made ``sprite``."""
        self._made[id(sprite)] = sprite, _as_shown(_live(sprite, _transform(sprite)))

    def file_before(self, path: str) -> bytes | None:
        """The room's file as it was before its first save since ``start``: when every edit is undone, a save writes these
        bytes again, not the same data in another layout."""
        if self._file is None:
            try:
                self._file = resolve_path(path).read_bytes()
            except OSError:
                return None  # (a room that isn't on disk yet)
        return self._file

    def room(self, sc: Any) -> dict[str, Any]:
        """The room to write: the authored one and what was edited. ``unsaved`` says what of that it couldn't be given."""
        objects = self._look(sc)
        news = self._new_entries(sc, objects)
        self.unsaved = [*sc.unsaved_edits]
        return self._built(sc, 0, objects, news)

    def close(self, sc: Any) -> None:
        """The editor closed, or a play-test starts: the edits are the room's from here, and what changes now is play."""
        if getattr(sc, "open_edits", None) is not self:
            return
        self.unsaved, objects = [], self._look(sc)
        news = self._new_entries(sc, objects)
        built = [self._built(sc, at, objects, news) for at in reversed(range(len(_rooms(sc))))]
        for room, new in zip(reversed(_rooms(sc)), built):
            room.clear()
            room.update(new)
        sc.unsaved_edits = list(dict.fromkeys([*sc.unsaved_edits, *self.unsaved]))
        sc.open_edits = None

    # ---- what is shown now

    def _look(self, sc: Any) -> list[_Object]:
        """Every object there is, or was: ``sprite`` None when it is gone."""
        self._end_preview()
        live = {id(sprite): (sprite, shown) for sprite, _place, shown in _objects(sc)}
        objects = [_Object(thing.sprite, thing.place, thing.was) for thing in self._objects]
        gone = []
        for thing, before in zip(objects, self._objects):
            thing.in_scene_was = before.in_scene_was
            if id(thing.sprite) in live:
                thing.now = live.pop(id(thing.sprite))[1]
            else:
                thing.sprite = None
                gone.append(thing)
        same = [thing.was for thing in gone]
        for sprite, shown in sorted(live.values(), key=lambda item: item[1] not in same):
            # (an undone delete makes the object again: it is that one)
            alike = [thing for thing in gone if thing.was.get("id") == shown.get("id") and (
                shown.get("id") or thing.was.get("name") == shown.get("name"))]
            back = next((thing for thing in alike if thing.was == shown), alike[0] if alike else None)
            if back is not None:
                gone.remove(back)
                back.sprite, back.now = sprite, shown
            else:
                new = _Object(sprite, None, self._made.get(id(sprite), (None, shown))[1], new=True)
                new.now = shown
                objects.append(new)
        scene = _in_scene(sc)
        who_was, who_is = _turns(self._scene), _turns(scene)
        if len(scene) >= len(self._scene) and sum(a != b for a, b in zip(who_was, who_is)) <= 1:
            who_is = [*who_was, *who_is[len(who_was):]]  # (in its place it is the same one, whatever its name is now)
        entries = dict(zip(who_is, scene))
        for thing, who in zip(objects, _turns([thing.was for thing in objects])):
            thing.in_scene = _flat(entries.get(who, {}))
            if thing.new:
                thing.in_scene_was = _flat(thing.was)
        flat = {id(thing): (_flat(thing.was), _flat(thing.now)) for thing in objects}
        for thing in objects:
            alike = [other for other in objects if other is not thing and _label(other.was) == _label(thing.was)]
            if any(other.new and flat[id(other)][0] == thing.in_scene for other in alike):
                thing.in_scene = {}  # (a redone copy takes the entry of the object whose id it has: this is all the copy's)
            was, now = flat[id(thing)]
            shared = any(other.sprite is not None for other in alike)
            for key, value in thing.changed_in_scene().items():
                if now.get(key, _MISSING) == value or any(
                        flat[id(other)][0].get(key, _MISSING) != flat[id(other)][1].get(key, _MISSING) == value for other in alike):
                    thing.unsure[key] = ""  # (the object itself has it, or another with this id was changed to it)
                elif shared:  # (a tool given an id that two have edits the first one's entry, whichever was meant)
                    thing.unsure[key] = TWO
                elif now.get(key, _MISSING) != was.get(key, _MISSING):
                    thing.unsure[key] = OTHER
        return objects

    def _new_entries(self, sc: Any, objects: list[_Object]) -> list[dict[str, Any]]:
        return [new_entry(sc, thing.shown()) for thing in objects if thing.new]

    # ---- the room, and what it doesn't hold

    def _built(self, sc: Any, which: int, objects: list[_Object], news: list[dict[str, Any]]) -> dict[str, Any]:
        authored, source = _rooms(sc)[which], _rooms(sc)[-1]
        out: dict[str, Any] = copy.deepcopy(authored)
        entries = _entries(out)
        places: dict[int, int | None] = {}
        here = {who: at for at, who in enumerate(_turns([e if isinstance(e, dict) else {} for e in _entries(source)]))}
        for number, thing in enumerate(objects):
            if thing.place is not None:
                now_at = here.get(self._entries[thing.place])  # (another tool may have changed the list)
                places[number] = _place_in(authored, source, now_at) if now_at is not None else None
        deleted = set()
        for number, thing in enumerate(objects):
            at = places.get(number)
            if at is None:
                continue
            if thing.sprite is None:
                deleted.add(at)
            else:
                _put_all(sc, entries[at], thing.was, thing.shown())
        kept = [at for at in range(len(entries)) if at not in deleted]
        out["entities"] = [entries[at] for at in kept] + news
        if out.get("settings") == {} and not self._had_settings:
            del out["settings"]
        painted = self._paint(sc, out)
        if which == 0:
            filled, shown = _filled(sc, out)
            place_now = {at: place for place, at in enumerate(kept)}
            self.unsaved += self._missing(objects, places, place_now, shown, len(kept)) + painted + [
                f"{path} ({NOT_KEPT})" for path in _differences(self._parts, _other_parts(sc), *(
                    _plain({key: value for key, value in scene.items() if key not in ("entities", "tilemap")})
                    for scene in (self._scene_had, filled)))]
        return out

    def _missing(self, objects: list[_Object], places: dict[int, int | None], now_at: dict[int, int],
                 has: dict[int, dict[str, Any]], first_new: int) -> list[str]:
        """What the built room, filled in, doesn't have of the objects."""
        out = []
        new = first_new
        for number, thing in enumerate(objects):
            shown = thing.shown()
            for why in sorted({*thing.unsure.values()} - {""}) if thing.sprite is not None or TWO in thing.unsure.values() else []:
                keys = sorted(key.replace("/", ".") for key, reason in thing.unsure.items() if reason == why)
                out.append(f"{_label(thing.now)}: {', '.join(keys)} ({why})")
            if thing.new:
                paths, why = _differences({}, shown, {}, has.get(new, {})), NOT_KEPT
                new += 1
            elif thing.place is None or places[number] is None:  # (not this room's, or it can't be told)
                edited = thing.sprite is None or shown != thing.was
                why = MADE_IN_PLAY if thing.place is None or thing.was.get("id") else NO_ID
                paths = ["deleted" if thing.sprite is None else ""] if edited and not (
                    thing.place is None and thing.sprite is None) else []
            elif thing.sprite is None:
                continue
            else:
                at = places[number]
                assert at is not None
                paths, why = _differences(thing.was, shown, self._had.get(at, {}), has.get(now_at[at], {})), NOT_KEPT
            if paths:
                what, name, before = ", ".join(path for path in paths if path), _label(thing.now), _label(thing.was)
                out.append(f"{name}{f', once {before},' if name != before else ''}{': ' if what else ''}{what} ({why})")
        return out

    def _paint(self, sc: Any, room: dict[str, Any]) -> list[str]:
        """Give ``room`` the painted tiles. Returns the layers it has no place for."""
        painted = {name: tiles for name, tiles in _tiles(sc).items() if self._tiles.get(name) != tiles}
        placed: set[str] = set()
        tilemap = room.get("tilemap")
        if painted and isinstance(tilemap, dict):
            if isinstance(tilemap.get("tile_layers"), list):  # (its tiles are in the room; else the map file's, overridden)
                for layer in tilemap["tile_layers"]:
                    if isinstance(layer, dict) and layer.get("id") in painted:
                        layer["tiles"] = painted[layer["id"]]
                        placed.add(layer["id"])
            else:
                tilemap.setdefault("overrides", {}).setdefault("layers", {}).update(painted)
                placed = set(painted)
        return [f"tiles of layer {name} ({NOT_KEPT})" for name in sorted(painted.keys() - placed)]


def _transform(sprite: Any) -> dict[str, Any]:
    scale = getattr(sprite, "scale", 1.0)
    return {"x": getattr(sprite, "center_x", 0.0), "y": getattr(sprite, "center_y", 0.0), "rotation": getattr(sprite, "angle", 0.0),
            "scale": scale[0] if isinstance(scale, tuple) else scale}
