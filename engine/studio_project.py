"""The project the Studio edits: the world file plus open scene documents, with undo.

Documents are plain dicts and every change goes through engine.project_ops, so this
module never draws, never touches a running game, and can be tested headless. Undo
stores whole-document snapshots: scenes are small, and snapshots cannot drift out of
sync the way per-command inverse logic did in the old editor.

The game has one player. Rooms hold only where it starts (``prefab_id: "player"``); its
definition is the project's ``player`` prefab. ``scene()`` hands rooms out with the player
filled in, so every operation edits it like any object, and storing a room splits it again:
a change to the player in one room is a change to the player in every room.
"""

from __future__ import annotations

import copy
import functools
import json
import os
import pickle
import posixpath
import secrets
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from engine import project_data, project_name_uses
from engine import project_ops as ops
from engine.entity_naming import game_name, shown_name
from engine.json_io import copy_json, json_bytes, publish_new, read_json, write_bytes_new, write_json_atomic, write_json_new
from engine.log_utils import get_logger
from engine.paths import project_content_roots
from engine.player_identity import is_player_payload, primary_player_payload
from engine.prefabs import with_prefab
from engine.project_save import SaveError, refused, save_documents
from engine.project_scaffold import ensure_starter_files

Doc = dict[str, Any]
UNDO_LIMIT = 100
_LOG = get_logger(__name__)


def _leads_to(door: Doc, room: tuple[str, str]) -> bool:
    """Whether ``door`` is one that takes the player to the room with this key or file."""
    settings = door.get("behaviour_config")
    config = settings.get("SceneTransition") if isinstance(settings, dict) else None  # (made by hand: anything else leads nowhere)
    return isinstance(config, dict) and config.get("target_scene") in room


def _ids(key: str, room: Doc) -> set[str]:
    """Its objects' ids, and its structures', rivers' and conversation lines' with what they are unique among (#462 R3:
    ``project_ops.scoped_ids``): every id a room's thing has had this session is kept, never given to another."""
    return {str(e["id"]) for e in ops.entities(room) if e.get("id")} | ops.scoped_ids(key, room)


def _norm(rel: str) -> str:
    """A project-relative path compared as the file system does (Windows: case-insensitive, either slash)."""
    return posixpath.normpath(str(rel).replace("\\", "/")).casefold()


def _remove_if_unchanged(root: Path, rel: str, data: bytes) -> str | None:
    """Remove the project's file ``rel`` if it is still the plain file Mesh wrote, ``data`` (#462 S4); else leave it
    and say why. It is moved aside first and checked there, so whatever another tool puts at ``rel`` meanwhile is never
    what is removed: anything that isn't Mesh's file is put back, or left beside ``rel`` if something new is there by
    then. A file reached through a link to outside its folder is never touched."""
    target = root / rel
    try:
        if not os.path.lexists(target):
            return None  # (gone already)
        if target.parent.resolve() != (root.resolve() / rel).parent:
            return "it is reached through a link, so Mesh leaves it alone"
        if target.is_symlink() or not target.is_file():
            return "it is a link or a folder now, not the file Mesh made"
        aside = target.with_name(f".{target.name}.mesh-release-{uuid.uuid4().hex}")
        os.rename(target, aside)
    except OSError as exc:
        return f"it couldn't be removed ({exc})"
    try:
        if not aside.is_symlink() and aside.is_file() and aside.read_bytes() == data:
            aside.unlink()
            return None
    except OSError:
        pass  # (unreadable: not known to be Mesh's, so put back)
    try:
        publish_new(aside, target)
    except OSError:
        return f"it was changed after Mesh made it, and something new is at {rel} now: it is kept as {aside.name}"
    return "it was changed after Mesh made it"


def _older_sheet(target: Path, source: Path) -> bool:
    """Whether the project's ``target`` is an older copy of Mesh's sheet ``source``: narrower, and pixel for pixel
    Mesh's as far as it goes (Milestone 23B's campfire added cells after 20E's: a sheet a creator changed is kept)."""
    if target.suffix != ".png":
        return False
    from PIL import Image, ImageChops  # noqa: PLC0415

    try:
        with Image.open(target) as old, Image.open(source) as new:
            if old.width >= new.width or old.height != new.height:
                return False
            box = (0, 0, old.width, old.height)
            return ImageChops.difference(old.convert("RGBA"), new.convert("RGBA").crop(box)).getbbox() is None
    except OSError:
        return False


@dataclass(frozen=True)
class _State:
    world: Doc
    scenes: dict[str, Doc]
    current: str
    dirty: frozenset[str]
    world_dirty: bool
    player: Doc | None
    player_dirty: bool
    data: dict[str, Any]


def _apply_spots(scene: Doc, *, spots: list[ops.Spot], names: frozenset[str]) -> Doc:
    """A room with a template's change applied to its copies, checked like any other edit."""
    return ops._checked(scene, ops._apply_to_scene(scene, spots, names))


class Project:
    def __init__(self, root: Path, world_file: str) -> None:
        self.root = Path(root)
        self.world_file = world_file
        self.world: Doc = json.loads((self.root / world_file).read_text(encoding="utf-8"))
        self._seen_on_disk: dict[str, float] = {world_file: (self.root / world_file).stat().st_mtime}
        self.last_save_backups: list[str] = []
        self.last_save_report: Doc | None = None  # (the last save's outcome: engine.project_save.report)
        self.scenes: dict[str, Doc] = {}
        self.dirty: set[str] = set()
        self.world_dirty = False
        rooms = ops.world_rooms(self.world)
        if not rooms:
            raise ValueError(f"{world_file} lists no rooms")
        self.current: str = ops.start_room(self.world) or rooms[0][0]  # (a world naming no room of its own: its first)
        self._undo: list[_State] = []
        self._redo: list[_State] = []
        self.revision = 0  # goes up with every change, undo and redo: what an AI's view is "as of"
        # (#462 R1) this opening of the project, new each time it is opened: revision counts from 0 again then, so a
        # revision is "revision N of this session" (an AI's ``revision_id``: engine.studio_ai), never a bare N
        self.session = secrets.token_hex(8)
        self.writes_files = True  # False for a dry run: nothing touches the disk
        self._tx_depth = 0
        self._files_read: tuple[str, list[str], list[str]] | None = None  # (``still_found_as``: a name, the files using it, the unread)
        self._still: tuple[int, str, str] | None = None  # (and what it said of a name, at a revision)
        self.notices: list[str] = []  # what an operation says about what it did (``link_answer``), for ``authoring.apply`` to pass on
        self._views: dict[str, tuple[Doc, Doc | None, Doc]] = {}  # room -> (stored, player, expanded) cache
        self.player: Doc | None = self._read_player()  # the shared player's definition (None: rooms have their own)
        self.player_dirty = False
        # The data documents (``engine.project_data``: the items today), each read when first needed (``data_document``):
        # path -> document. ``_data_base`` is each as last read or saved (what a save compares with), ``_data_first`` as
        # first read (what a state from before it was read comes back to).
        self.data: dict[str, Any] = {}
        self._data_base: dict[str, Any] = {}
        self._data_first: dict[str, Any] = {}
        self.ids_seen: set[str] = set()  # every object id this session (#462 S1-ID): a new object never gets one
        self._as_read: dict[str, Doc] = {}  # each room as first read (#462 S2): what every state before that holds
        # The newest copy the undo history holds of each room, with its pickle: the next undo step holds the same
        # copy if the room is byte for byte what it was (``_freeze``). Never the room being edited itself.
        self._frozen: dict[str, tuple[bytes, Doc]] = {}
        # #462 S4: every room key this session (a new room never gets one: a stale proposal or redo may name it), the
        # map files it made (_norm -> (path, bytes as made): the only files it ever removes, and only unchanged) and
        # those of them a save has used (part of the person's saved project then: never removed). Map files Mesh made
        # but left alone: kept_files.
        self.keys_seen: set[str] = set(self.world.get("scenes") or {})
        self._made: dict[str, tuple[str, bytes]] = {}
        self._saved_maps: set[str] = set()
        self._disk_uncertain = False  # a save needed recovery: what the files on disk use isn't known, so this
        # session removes nothing from then on (a later save writes only what changed since, not the whole world)
        self.kept_files: list[Doc] = []
        self.scene(self.current)

    @classmethod
    def open(cls, root: Path, world_file: str | None) -> "Project | None":
        """The project at ``root``, or None if it has no world file (not a Studio project)."""
        if not world_file or not (Path(root) / world_file).is_file():
            return None
        return cls(Path(root), world_file)

    # --- reading ----------------------------------------------------------------------------
    def rooms(self) -> list[tuple[str, str, str]]:
        return ops.world_rooms(self.world)

    def path(self, key: str) -> str:
        return str(self.world["scenes"][key]["path"])

    def label(self, key: str) -> str:
        return str(self.world["scenes"][key].get("label") or key)

    def scenes_dir(self) -> str:
        return str(Path(self.path(self.start_key())).parent.as_posix())

    def start_key(self) -> str:
        """The room a new game starts in (``ops.start_room``), else the first room (a world naming none of its own)."""
        return ops.start_room(self.world) or self.rooms()[0][0]

    def set_start_room(self, key: str) -> None:
        """A new game starts in room ``key`` (Milestone 23D): the world's ``start_scene``, one undo step; the room being
        edited stays the one being edited. An OpError (no such room) changes nothing."""
        world = ops.set_start_room(self.world, key)
        if world == self.world:
            return
        before = self._snapshot()
        self._record(before)
        self.world, self.world_dirty = world, True

    def rename_room(self, key: str, label: Any, doors: bool = True) -> None:
        """Call room ``key`` ``label``: the world's name for it and the room's own ``name`` (unless that was set to
        something else). Its key, file and saves don't change. ``doors``: the doors that lead to it (named by its key or its
        file) and the arrival spots named after it ("Door to <old>", "Arrival from <old>", in every room) are renamed as any
        object is (what uses the old name keeps it, said). A room that can't be read is skipped, said. One undo step; an
        OpError changes nothing."""
        own = self._room(key)  # (first: a room that can't be read is named as it is called now)
        world = ops.relabel_room(self.world, key, label)
        new, old, path = str(label).strip(), self.label(key), self.path(key)
        if new == old:
            return
        counted, others, asked = [0, 0], 0, dict[tuple[str, str, bool], list[str]]()
        with self.transaction():
            self.world, self.world_dirty = world, True
            if own.get("name") == old:
                self.edit_scene(lambda s: {**s, "name": new}, key)
            for there in [k for k, _l, _p in self.rooms()] if doors else ():
                try:
                    here = self._room(there)
                except ops.OpError:
                    self.notices.append(f"The room {self.label(there)} could not be read: its doors to '{old}' were not renamed.")
                    continue
                found = {str(e["id"]): (f"Door to {new}" if e.get("name") == f"Door to {old}" else f"Arrival from {new}")
                         for e in here.get("entities", []) if isinstance(e, dict) and e.get("id") and (
                             (e.get("name") == f"Door to {old}" and _leads_to(e, (key, path))) or e.get("name") == f"Arrival from {old}")}
                others += sum(str(e.get("name")).startswith("Door to ") and e.get("name") not in (f"Door to {old}", f"Door to {new}")
                              for e in here.get("entities", []) if isinstance(e, dict) and _leads_to(e, (key, path)))
                if found:
                    counted[0] += sum(n.startswith("Door") for n in found.values())
                    counted[1] += sum(n.startswith("Arrival") for n in found.values())
                    self.edit_scene(functools.partial(self._rename_each, names=found, asked=asked), there)
        said = f"The room is now called '{new}'."
        made = [f"{n} {word}{'' if n == 1 else 's'}" for n, word in zip(counted, ("door", "arrival spot"), strict=True) if n]
        if made:
            said += f" {' and '.join(made)} {'was' if sum(counted) == 1 else 'were'} renamed with it."
        if others:  # (left alone when the room was renamed before: they are named after what it was called then)
            said += f" {others} {'door keeps its' if others == 1 else 'doors keep their'} old name."
        self.notices.append(said)

    def _rename_each(self, scene: Doc, names: dict[str, str], asked: dict[tuple[str, str, bool], list[str]]) -> Doc:
        """``scene`` with each object (``names``: its id and its new name) renamed as any rename is. ``asked``: who uses a name
        is looked up once for all that go from one name to another (each time reads every file of the project)."""
        for entity_id, name in names.items():
            key = (ops.game_name_of(scene, entity_id), name, bool(ops.find_entity(scene, entity_id).get("mesh_name")))
            if key not in asked:
                asked[key] = self.rename_users(scene, entity_id, name)
            scene = ops.rename_entity(scene, entity_id, name, asked[key])
        return scene

    def scene(self, key: str | None = None) -> Doc:
        """A room as editors see it: the shared player filled in (don't change it in place)."""
        key = key or self.current
        stored = self._room(key)
        view = self._views.get(key)
        if view is None or view[0] is not stored or view[1] is not self.player:
            view = (stored, self.player, ops.expand_players(stored, self.player))
            self._views[key] = view
        return view[2]

    def _room(self, key: str) -> Doc:
        """A room as stored: the shared player is a reference."""
        if key not in self.scenes:
            if key not in (self.world.get("scenes") or {}):  # (undone, or never there: a page that remembers it says so)
                raise ops.OpError(f"There is no room '{key}'.")
            path = self.root / self.path(key)
            try:
                raw = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"name": self.label(key), "entities": []}
                with ops.retired_ids(()):  # (an older room's missing ids are filled in as always, whenever it is read)
                    room = ops.ensure_entity_ids(raw, key)
                ids = _ids(key, room)
            except (AttributeError, KeyError, OSError, TypeError, ValueError) as err:
                raise ops.OpError(f"The room {self.label(key)} can't be read. It was left as it is: repair or restore "
                                  f"{self.path(key)}.") from err
            if path.is_file():
                self._seen_on_disk[self.path(key)] = path.stat().st_mtime
            self.scenes[key] = room
            self.ids_seen.update(ids)
            if key not in self._as_read:  # (the copy every undo step holds too, until the room is first changed)
                self._as_read[key] = self._freeze(key, self.scenes[key])
        return self.scenes[key]

    def _store(self, key: str, doc: Doc, player_ids: list[str]) -> None:
        """Keep an edited room, the shared player split back out of it (its definition may have changed)."""
        stored, definition = ops.split_players(doc, player_ids, self.player)
        self.scenes[key] = stored
        self.ids_seen.update(_ids(key, stored))  # (#462 S1-ID, R3: what it made, never given to another object)
        self.ids_seen.update(ops.player_line_ids(definition))  # (R3: lines it gave the shared player, in any room)
        self.dirty.add(key)
        if definition is not None and definition != self.player:
            self.player, self.player_dirty = definition, True

    @property
    def is_dirty(self) -> bool:
        return bool(self.dirty) or self.world_dirty or self.player_dirty or bool(self._data_changed())

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def player_template(self) -> Doc | None:
        """What a new room gets so you can walk around in it: a reference to the shared player (or, in a
        project whose rooms still have their own, a copy of the start room's)."""
        entity = primary_player_payload(ops.entities(self._room(self.start_key())))
        return ops.room_player(entity)

    def documents(self) -> dict[Path, Doc]:
        """Absolute path -> document for every room the Studio has open (for play-testing). Rooms refer to
        the shared player; ``player_prefab()`` is its definition for the runtime's prefab manager."""
        return {self.root / self.path(key): doc for key, doc in self.scenes.items()}

    def is_shared_player(self, entity_id: str | None, key: str | None = None) -> bool:
        """Whether that object in the room is the game's one player."""
        return bool(entity_id) and entity_id in self.shared_players(key or self.current)

    def shared_players(self, key: str) -> list[str]:
        """The room's objects that are the game's one player (a reference each)."""
        return ops.shared_player_ids(self._room(key))

    def player_prefab(self) -> Doc | None:
        """The shared player as an ``assets/prefabs.json`` entry (None if rooms still have their own)."""
        return ops.player_prefab_entry(self.player) if self.player is not None else None

    # --- the shared player --------------------------------------------------------------------
    PREFABS = "assets/prefabs.json"

    def _read_prefabs(self) -> list[Doc]:
        """The prefab list, to read the shared player from: none if the file is missing or can't be read (the project
        still opens). Saving uses ``_prefab_catalogue``, which never takes an unreadable file for an empty one."""
        try:
            return self._prefab_catalogue()
        except ops.OpError:
            return []

    def _prefab_catalogue(self) -> list[Any]:
        """``assets/prefabs.json`` as it is, to save the shared player into: [] only when there is no such file (a new
        or older project starts one). A file that is there but can't be read, isn't JSON or isn't a list is never
        taken for an empty one (saving would replace every prefab in it): ops.OpError, before anything is written."""
        path = self.root / self.PREFABS
        try:
            path.stat()
        except FileNotFoundError:
            return []
        except OSError as err:
            raise ops.OpError(self._unreadable_prefabs(f"it can't be read: {err}")) from err
        try:
            data = read_json(path)
        except OSError as err:  # (no permission, locked, a folder...)
            raise ops.OpError(self._unreadable_prefabs(f"it can't be read: {err}")) from err
        except ValueError as err:  # (not JSON, or not UTF-8 text)
            raise ops.OpError(self._unreadable_prefabs(f"it isn't valid JSON: {err}")) from err
        if not isinstance(data, list):
            raise ops.OpError(self._unreadable_prefabs(f"it holds {type(data).__name__}, not a list of prefabs"))
        return data

    def _unreadable_prefabs(self, why: str) -> str:
        return (f"{self.PREFABS} isn't a prefab list Studio can read ({why}), so the player wasn't saved and nothing "
                "was written: saving would have replaced the other prefabs in it. Fix or restore that file, then save "
                "again; your changes are kept until then.")

    def _read_player(self) -> Doc | None:
        entry = next((p for p in self._read_prefabs() if isinstance(p, dict) and p.get("id") == ops.PLAYER_PREFAB), None)
        if entry is not None and (self.root / self.PREFABS).is_file():
            self._seen_on_disk[self.PREFABS] = (self.root / self.PREFABS).stat().st_mtime
        return copy.deepcopy(entry["entity"]) if entry and isinstance(entry.get("entity"), dict) else None

    def own_players(self) -> dict[str, Doc]:
        """Rooms that still have their own full player (projects made before the player was shared)."""
        found = {key: ops.legacy_player(self._room(key)) for key, _label, _path in self.rooms()}
        return {key: entity for key, entity in found.items() if entity is not None}

    def player_differences(self, source: str | None = None) -> dict[str, list[str]]:
        """How each room's own player differs from ``source``'s (default: the start room's), in words."""
        players = self.own_players()
        source = self._player_source(players, source)
        return ops.player_differences(players, source) if source else {}

    def _player_source(self, players: dict[str, Doc], source: str | None) -> str | None:
        if source in players:
            return source
        return self.start_key() if self.start_key() in players else next(iter(players), None)

    def share_player(self, source: str | None = None) -> dict[str, list[str]]:
        """Give every room one player: ``source``'s (default: the start room's) becomes the game's player
        and each room keeps only where its player starts. One undo step. Returns what was different in
        the other rooms' players (and is now replaced), so it can be reported."""
        players = self.own_players()
        source = self._player_source(players, source)
        if source is None:
            return {}
        differences = ops.player_differences(players, source)
        before = self._snapshot()
        for key, entity in players.items():
            room = self._room(key)
            self.scenes[key] = {**room, "entities": [ops.thin_player(e) if e is entity else e for e in ops.entities(room)]}
            self.dirty.add(key)
        self.player, self.player_dirty = ops.player_definition(players[source]), True
        self._record(before)
        return differences

    # --- data documents (the items today: engine.project_data) -------------------------------------------------
    def data_document(self, rel: str) -> Any:
        """The data document at ``rel`` (a key of ``project_data.DATA_FILES``) as Studio holds it, read from the file the
        first time it is needed. A file that can't be read or isn't what it should be is never taken for an empty one:
        ``ops.OpError``, in plain words, and nothing changed."""
        if rel not in self.data:
            spec = project_data.DATA_FILES[rel]
            try:
                doc, existed = project_data.read(self.root, spec, twice_ok=spec.bare)
            except project_data.DataError as err:
                raise ops.OpError(str(err)) from err
            # (when it was read, for ``save`` to notice a change made outside since; 0.0 for a file there was none of:
            # one that appears meanwhile is kept beside as an outside change too, never replaced unseen)
            if rel != project_data.PREFABS or rel not in self._seen_on_disk:  # (the player was read from it when the project opened)
                self._seen_on_disk[rel] = (self.root / rel).stat().st_mtime if existed else 0.0
            self.data[rel], self._data_base[rel], self._data_first[rel] = doc, copy_json(doc), copy_json(doc)
        return self.data[rel]

    def _readable_data(self) -> dict[str, Any]:
        """Every data document that can be read (a whole-project view skips one that can't: editing it says why)."""
        for rel in project_data.DATA_FILES:
            try:
                self.data_document(rel)
            except ops.OpError:
                continue
        return self.data

    def _data_changed(self) -> list[str]:
        return [rel for rel in self.data if self._to_save(rel) != self._data_base.get(rel)]

    def _to_save(self, rel: str) -> Any:
        """The document a save writes for ``rel``: what Studio holds, but for the templates: the shared player (held as
        ``self.player``, which rooms use) is one entry of that file, its ``entity`` the player as it is now. A player nobody
        changed is the entry as it was read, so nothing about it is written."""
        doc = self.data[rel]
        if rel != project_data.PREFABS or self.player is None:
            return doc
        held = doc.get("prefabs")
        mine = [n for n, entry in enumerate(held if isinstance(held, list) else [])
                if isinstance(entry, dict) and entry.get("id") == ops.PLAYER_PREFAB]
        if mine:  # (an entry of the player twice, by hand: the change goes into each, each keeping its other fields)
            if not self.player_dirty or all(held[n].get("entity") == self.player for n in mine):
                return doc  # (nobody changed the player: not a byte of either entry is written)
            out = copy_json(doc)
            for n in mine:
                out["prefabs"][n] = {**held[n], "entity": copy_json(self.player)}
            return out
        if not self.player_dirty:
            return doc
        return {**doc, "prefabs": [*(held if isinstance(held, list) else []), ops.player_prefab_entry(self.player)]}

    def _edit_data(self, rel: str, change: Callable[[Any], tuple[Any, Any]]) -> Any:
        """Replace the data document at ``rel`` with ``change(document)[0]``, as one undo step (inside a transaction, a
        part of it); returns ``change``'s second value. An OpError leaves everything untouched."""
        doc = self.data_document(rel)
        before = self._snapshot()
        updated, result = change(doc)
        if updated == doc:
            return result  # (nothing differs: no undo step, no revision, not dirty)
        self._record(before)
        self.data[rel] = updated
        return result

    def _learn(self, rel: str, entries: list[Any]) -> None:
        """Entries something else put on the file, which a save has merged and kept: Studio holds them from now on, in
        its document, in what a save compares with and in every undo and redo state (an undo past this save must not
        take them away: they were never Studio's to remove)."""
        spec = project_data.DATA_FILES[rel]
        holders = [self.data[rel], self._data_base[rel], self._data_first[rel],
                   *(s.data[rel] for s in (*self._undo, *self._redo) if rel in s.data)]
        for doc in holders:
            project_data.add_entries(doc, spec, [copy_json(e) for e in entries])  # (those it has, by their text ids, stay)

    def _templates(self) -> list[tuple[str, Doc]]:
        """``(name, entity)`` of every template the game can make an object from (the project's ``assets/prefabs.json``
        and its packs'): what an object made from one gets, items named there included. One that can't be read has none."""
        sources = [self.root / self.PREFABS, *sorted((self.root / "packs").glob("*/data/prefabs.json"))]
        found: list[tuple[str, Doc]] = []
        for path in sources:
            try:
                data = read_json(path)
            except (OSError, ValueError):
                continue
            for entry in data if isinstance(data, list) else ():
                if isinstance(entry, dict) and isinstance(entry.get("entity"), dict) and not (
                        path.name == "prefabs.json" and path.parent.name == "assets" and self.player is not None
                        and entry.get("id") == ops.PLAYER_PREFAB):  # (the shared player is held as ``self.player``)
                    found.append((str(entry.get("display_name") or entry.get("id") or "a template"), entry["entity"]))
        return found

    def rename_users(self, scene: Doc, entity_id: str, new: str) -> list[str]:
        """Where the name the game finds ``entity_id`` by is used: the answer to give ``ops.rename_entity`` as ``used_by`` (it
        keeps the old name then; said in ``notices``). Rooms, data, files, ``main.py``: ``engine.project_name_uses``; a room
        or file that can't be read counts. Where the NEW name is named already, that counts this object too: said only (it
        is as before). Nothing to find for an object that keeps a name already, or when only the capitals change."""
        name, new = ops.game_name_of(scene, entity_id), str(new).strip()
        if not name or name == new or project_name_uses.norm(name) == project_name_uses.norm(new) or ops.find_entity(scene, entity_id).get("mesh_name"):
            return []
        fresh = project_name_uses.norm(new)
        docs, used, unread = self._uses_of_name(name)
        if used or unread:
            self.notices.append(project_name_uses.said(new, name, used, unread))
        named = [label for label, doc in docs if project_name_uses.names_target(doc, fresh)]
        if named:
            self.notices.append(project_name_uses.counts(named))
        return used + unread

    def still_found_as(self, entity: Doc) -> str:
        """What still uses the name a renamed object (``entity``) keeps for the game, as the rename said it; "" for an object
        with one name. The files beside the rooms and the project's data (``main.py``...) are read once while it is asked about
        the same name, and again after it was asked about another object; the rest once for each change of the project."""
        view = with_prefab(entity)
        name = game_name(view)
        if name == shown_name(view):
            self._files_read = self._still = None
            return ""
        if self._still is not None and self._still[:2] == (self.revision, name):
            return self._still[2]
        _docs, used, unread = self._uses_of_name(name, again=False)
        said = project_name_uses.still(name, used, unread) or f"The game finds it as '{name}'. Nothing uses that name any more."
        self._still = (self.revision, name, said)
        return said

    def _uses_of_name(self, name: str, again: bool = True) -> tuple[list[tuple[str, Any]], list[str], list[str]]:
        """``(the documents looked through, where name is used, what could not be read)``. ``again``: the other files are read
        even if they were just read for this name."""
        old = project_name_uses.norm(name)
        docs: list[tuple[str, Any]] = [("world file", self.world)]
        unread, skip = list[str](), {self.world_file}
        mesh_keys = frozenset(b["name"] for b in ops.behaviour_catalog()) | frozenset(k for k, _l, _p in self.rooms())
        for key, label, path in self.rooms():
            skip.add(path)
            try:
                docs.append((f"room {label}", self._room(key)))
            except ops.OpError:
                unread.append(f"room {label}")
        for rel in project_data.DATA_FILES:
            skip.add(rel)
            try:
                doc = self.data_document(rel)
            except ops.OpError:
                unread.append(rel)
                continue
            quests = doc.get("quests") if rel == project_data.QUESTS and isinstance(doc, dict) else None
            if isinstance(quests, list):
                docs += [(f"quest '{q.get('title') or q.get('id')}'", q) for q in quests if isinstance(q, dict)]
            else:
                docs.append((rel, doc))
        hits = [(label, project_name_uses.found_in(doc, frozenset({old}), mesh_keys=mesh_keys)) for label, doc in docs]
        if again or self._files_read is None or self._files_read[0] != old:
            self._files_read = (old, *self._files_naming(old, skip, mesh_keys))
        _name, files, files_unread = self._files_read
        return docs, [label for label, found in hits if old in found] + files, unread + files_unread

    def _files_naming(self, old: str, skip: set[str], mesh_keys: frozenset[str]) -> tuple[list[str], list[str]]:
        """``(the files that use the name old, those that could not be read)``: everything but ``skip`` of the project, and the
        content folders it shares."""
        files, files_unread = project_name_uses.in_files(self.root, frozenset({old}), skip, mesh_keys)
        here = self.root.resolve()
        try:
            shared = [r for r in project_content_roots(self.root) if r.resolve() != here and here not in r.resolve().parents]
        except (OSError, ValueError):
            shared = []
        for other in shared:  # (content folders outside the project, shared with others: a use there counts if it can be read)
            more, bad = project_name_uses.in_files(other, frozenset({old}), set(), mesh_keys)
            for key, found in more.items():
                files.setdefault(key, []).extend(f"{other.name}/{rel}" for rel in found)
            files_unread += [f"{other.name}/{rel}" for rel in bad]
        return files.get(old, []), files_unread

    def game_names(self) -> set[str]:
        """The name the game finds every object of the rooms that can be read by."""
        broken = self.unreadable_rooms()
        return {game_name(with_prefab(e)) for key, _l, _p in self.rooms() if key not in broken for e in ops.entities(self.scene(key))}

    def unreadable_rooms(self) -> list[str]:
        """The rooms (their keys) whose file can't be read: what goes through every room says so of these and goes on."""
        found = []
        for key, _label, _path in self.rooms():
            try:
                self._room(key)
            except ops.OpError:
                found.append(key)
        return found

    def _uses_of_items(self, keys: Iterable[str]) -> list[Doc]:
        """Where ``keys``' rooms (those that can be read), the templates and the shared player name an item
        (``project_ops_data.item_uses``), and where an event filter of an object, a step of a quest or an event it sends does."""
        labels, unread = {key: label for key, label, _path in self.rooms()}, self.unreadable_rooms()
        rooms = {key: self._room(key) for key in keys if key not in unread}
        found = ops.item_uses(rooms, labels, self._templates(), self.player)
        return found + ops.quest_item_uses(rooms, labels, self._templates(), self.player, self._quest_documents())

    def add_item(self, name: str, use: str = "nothing", amount: Any = ops._UNSET, slot: Any = ops._UNSET,
                 carry: Any = ops._UNSET, description: str = "", picture: str | None = None) -> str:
        """A new item last in the project's items, and its id, made from the name (unique, never changed: renaming an
        item changes only the name people see). ``use``: ``nothing`` (just an item, carries up to 99), ``heal``
        (eat/drink: ``amount`` health, default 5), ``weapon`` (``amount`` attack, default 5) or ``worn`` (``amount``
        defence, default 2, ``slot`` default armor); equipment carries 1 unless ``carry`` says. ``picture``: a project
        picture, shown when the item lies on the ground. The name can't be empty or another item's."""
        spec = project_data.DATA_FILES[project_data.ITEMS]

        def make(doc: Doc) -> tuple[Doc, str]:
            out, new = ops.add_item_to(doc, name, use, amount, slot, carry, description, picture, root=self.root)
            clash = [e for e in project_data.outside_entries(self.root, spec, doc) if e["id"] == new]
            if clash:  # (something else put one with that id on the file since it was read: not written over unseen)
                raise ops.OpError(f"{spec.rel} already has an item with the id '{new}' ('{clash[0].get('name') or new}'), "
                                  "added by something else since Studio read it. Use another name, or reopen the project "
                                  "to see it.")
            return out, new

        added: str = self._edit_data(project_data.ITEMS, make)
        return added

    def set_item(self, item_id: str, name: Any = ops._UNSET, use: Any = ops._UNSET, amount: Any = ops._UNSET,
                 slot: Any = ops._UNSET, carry: Any = ops._UNSET, description: Any = ops._UNSET,
                 picture: Any = ops._UNSET) -> None:
        """Change what is given of an item (its id or name; the id itself never changes). Fields Mesh's forms don't know
        are kept. See ``add_item`` for the settings; heals must be above 0 and carry at least 1."""
        self._edit_data(project_data.ITEMS, lambda doc: (ops.set_item_in(
            doc, item_id, name=name, use=use, amount=amount, slot=slot, carry=carry, description=description,
            picture=picture, root=self.root), None))

    def remove_item(self, item_id: str) -> None:
        """Remove an item (its id or name). Refused, with the places, while a room still gives, asks for, sells, drops or
        holds it: a save of the game that holds one keeps it, but nothing can use it."""
        uses = self._uses_of_items(key for key, _label, _path in self.rooms())

        def without(doc: Doc) -> tuple[Doc, None]:
            out, unread = ops.remove_item_from(doc, item_id, uses), [self.label(key) for key in self.unreadable_rooms()]
            if unread:
                raise ops.OpError(f"It wasn't removed: {', '.join(unread)} can't be read, so Mesh doesn't know whether something "
                                  "there uses it. Repair or restore that room's file first.")
            return out, None

        self._edit_data(project_data.ITEMS, without)

    def item_uses(self, item_id: str) -> list[Doc]:
        """Every place that names the item ``item_id``, in all rooms, the templates and the shared player
        (``project_ops_data.item_uses``): what keeps it from being removed. A room that can't be read is one too
        ("Village: can't be read"): it may name it."""
        uses = [use for use in self._uses_of_items(key for key, _label, _path in self.rooms()) if use["item"] == item_id]
        return uses + [{"item": item_id, "place": f"{self.label(key)}: can't be read", "who": self.label(key), "kind": "unread",
                        "count": 1} for key in self.unreadable_rooms()]

    # --- quests (engine.project_ops_quests) --------------------------------------------------------------
    def pack_quests(self) -> list[tuple[str, Doc]]:
        """``(pack name, its quests document)`` of every pack that brings quests (the game reads them after the project's own:
        listed, never changed). One that can't be read has none."""
        spec = project_data.DATA_FILES[project_data.QUESTS]
        found: list[tuple[str, Doc]] = []
        for folder in sorted((self.root / "packs").glob("*")):
            try:
                doc, existed = project_data.read(folder, spec) if folder.is_dir() else ({}, False)
            except project_data.DataError:
                continue
            if existed:
                found.append((folder.name, doc))
        return found

    def _pack_quest_ids(self) -> dict[str, str]:
        """``{quest id: pack name}`` of the quests packs bring (the first pack that has an id)."""
        spec = project_data.DATA_FILES[project_data.QUESTS]
        found: dict[str, str] = {}
        for name, doc in self.pack_quests():
            for qid, _key, _entry in project_data.members(doc, spec):
                found.setdefault(qid, name)
        return found

    def _quest_documents(self) -> list[tuple[str, Doc]]:
        """``("", the project's quests)`` (unless that file can't be read) and ``(pack name, its quests)``."""
        found: list[tuple[str, Doc]] = [(f"pack '{name}'", doc) for name, doc in self.pack_quests()]
        try:
            found.insert(0, ("", self.data_document(project_data.QUESTS)))
        except ops.OpError:
            pass  # (an unreadable quests file names nothing: editing a quest says why)
        return found

    def add_quest(self, title: Any = ops._UNSET, description: Any = ops._UNSET, start: Any = ops._UNSET,
                  steps: Any = ops._UNSET, gold: Any = ops._UNSET, xp: Any = ops._UNSET, flags: Any = ops._UNSET,
                  quest_id: Any = None, fields: Any = ops._UNSET, start_flags: Any = ops._UNSET) -> str:
        """A new quest last in the project's quests, and its id, made from the title (unique, never changed: renaming a
        quest changes only the title people see). ``steps``: the whole list, each a title or an object like
        {"title": "Bring the pelts", "text": "Bring five pelts to the Hunter"} (a quest needs at least one);
        ``start``: ``answer`` (default: an answer is linked to it, see ``link_answer``) or ``game``; ``gold``, ``xp``:
        paid at the end; ``flags``: names set at the end, ``start_flags``: names set as it starts (the quest sets them,
        whoever starts it). ``quest_id`` and ``fields`` (a quest in the file's own form) are what the old AI tools give."""
        spec = project_data.DATA_FILES[project_data.QUESTS]
        packs = self._pack_quest_ids()

        def make(doc: Doc) -> tuple[Doc, str]:
            out, new = ops.add_quest_to(doc, title, description, start, steps, gold, xp, flags, quest_id, fields, packs,
                                       start_flags)
            clash = [e for e in project_data.outside_entries(self.root, spec, doc) if e["id"] == new]
            if clash:  # (something else put one with that id on the file since it was read: not written over unseen)
                raise ops.OpError(f"{spec.rel} already has a quest with the id '{new}' ('{clash[0].get('title') or new}'), "
                                  "added by something else since Studio read it. Use another title, or reopen the project "
                                  "to see it.")
            return out, new

        added: str = self._edit_data(project_data.QUESTS, make)
        return added

    def set_quest(self, quest: str, title: Any = ops._UNSET, description: Any = ops._UNSET, start: Any = ops._UNSET,
                  steps: Any = ops._UNSET, gold: Any = ops._UNSET, xp: Any = ops._UNSET, flags: Any = ops._UNSET,
                  fields: Any = ops._UNSET, start_flags: Any = ops._UNSET) -> None:
        """Change what is given of a quest (its id or title; the id itself never changes). Fields Mesh's forms don't know
        (toasts, requirements, special triggers) are kept; ``steps`` is the whole list, and a step given with the id of one
        the quest has keeps that step's other fields. See ``add_quest`` for the settings. A quest a pack brings can't be
        changed."""
        packs = self._pack_quest_ids()
        gone: list[str] = []
        called = ""

        def change(doc: Doc) -> tuple[Doc, None]:
            nonlocal called
            called = str(ops.find_quest(doc, quest, packs)[2].get("title") or quest)
            out = ops.set_quest_in(doc, quest, title=title, description=description, start=start, steps=steps, gold=gold,
                                   xp=xp, flags=flags, fields=fields, packs=packs, start_flags=start_flags)
            gone[:] = ops.steps_gone(doc, out, quest, packs)
            return out, None

        self._edit_data(project_data.QUESTS, change)
        if gone:  # (saved games keep their progress by step: said when it happens, as it is the panel's one click)
            self.notices.append(f"The step{'s' if len(gone) > 1 else ''} {', '.join(repr(t) for t in gone)} of the quest "
                                f"'{called}' {'are' if len(gone) > 1 else 'is'} gone: a player whose save is at "
                                f"{'one' if len(gone) > 1 else 'it'} goes on at the next step that is still open, and if there is "
                                "none the quest stays active in that save.")

    def take_notices(self) -> list[str]:
        """What the operations said about what they did since this was last asked; it is forgotten here then."""
        said, self.notices = self.notices, []
        return said

    def set_step_done(self, quest: str, step: Any, defeated: Any = None, flags: Any = None) -> None:
        """What finishes a step of a quest (``step``: its id or title), other than an answer (``link_answer``): somebody called
        ``defeated`` is defeated (anywhere, the first of that name), or all of ``flags`` are set; with neither, nothing does any
        more (an answer linked to it is let go, whoever has it). ``step`` ``"start"`` lets go the answer that starts the quest.
        What did until now goes; a step made in the file in another way (a zone, a counter, an answer of one person) is
        refused, never replaced."""
        packs = self._pack_quest_ids()
        defeated = self._found_by(defeated)
        self._edit_data(project_data.QUESTS, lambda doc: (ops.set_step_done_in(doc, quest, step, defeated, flags, packs), None))
        if defeated and str(defeated).strip() not in self.can_be_defeated():
            self.notices.append(f"Nobody called '{defeated}' can be defeated in any room{' that can be read' if self.unreadable_rooms() else ''} "
                                "yet: somebody of that name needs Health.")

    def can_be_defeated(self) -> dict[str, list[str]]:
        """Who can be defeated (has health, isn't the player), by the name the game finds them by (what a quest has to
        name; ``shown_as`` gives the name people see): the names of their rooms, one for each of them."""
        broken, found = self.unreadable_rooms(), dict[str, list[str]]()
        for key, label, _path in self.rooms():
            for entity in ops.entities(self.scene(key)) if key not in broken else ():
                view = with_prefab(entity)
                if "Health" in ops.entity_behaviours(view) and not is_player_payload(view) and game_name(view).strip():
                    found.setdefault(game_name(view), []).append(label)
        return dict(sorted(found.items(), key=lambda pair: pair[0].casefold()))

    def shown_as(self) -> dict[str, str]:
        """``{game's name: the name people see}`` where they differ (a renamed one that is kept); more than one is found by
        that name: "Wolf and Beast"."""
        return {game: " and ".join(names) if len(names) < 3 else f"{names[0]}, {names[1]} and {len(names) - 2} more"
                for game, names in self._seen_as().items() if names != [game]}

    def _seen_as(self) -> dict[str, list[str]]:
        """``{game's name: the names people see}`` of every object, each once."""
        broken, shown = self.unreadable_rooms(), dict[str, list[str]]()
        for key, _label, _path in self.rooms():
            for entity in ops.entities(self.scene(key)) if key not in broken else ():
                view = with_prefab(entity)
                names = shown.setdefault(game_name(view), []) if game_name(view) else []
                if shown_name(view) not in names:
                    names.append(shown_name(view))
        return shown

    def _found_by(self, name: Any) -> Any:
        """``name`` as a quest or a setting has to write it: what a person typed or an AI read as an object's name is turned
        into the game's name when it is the shown name of exactly one object that is found by another (said)."""
        text = str(name or "").strip()
        if not text or text in self.game_names():
            return name
        same = {game for game, names in self._seen_as().items() if text in names}
        if len(same) == 1:
            found = same.pop()
            self.notices.append(f"Written as '{found}': that is the name the game finds '{text}' by.")
            return found
        return name

    def found_by(self, param: str, value: Any) -> Any:
        """``value`` for the setting ``param`` (``project_name_uses.NAME_SETTINGS``: follow, target, zone...) as the game needs
        it: see ``_found_by``."""
        return self._found_by(value) if param in project_name_uses.NAME_SETTINGS and isinstance(value, str) else value

    def add_errand(self, entity_id: str, item: str, count: Any = 1, give: Any = None, give_count: Any = 1, gold: Any = 0,
                   title: Any = None, room: str | None = None) -> str:
        """Somebody (``room``: default the current one; ``entity_id``) asks the player to bring ``count`` of an ``item``
        (an id or name) and pays with an item (``give``, ``give_count``), ``gold`` or thanks: the quest (its id is
        returned; one step, ``title`` default "Bring <item>") and the conversation, as ordinary lines to rewrite: one
        that asks ("I'll do it" starts the quest), one while the player is at it ("Here you are" needs and takes the
        items, gives the pay and ends the quest), one of thanks. What the person said already stays: "Not now" and "Not
        yet" lead to it. An opening with an answer a quest listens to stays before the errand's; their other openings
        wait until it is done, and an errand of theirs that is there already comes first: said. "Only once" of the
        conversation goes off, and an answer that gave something once becomes "Choice once": said. Refused: more than
        can be carried, the player, words made in the file in a way Mesh can't change. One undo step, or nothing. See
        ``engine.project_errands``."""
        key = room or self.current
        if key not in {k for k, _label, _path in self.rooms()}:
            raise ops.OpError(f"There is no room '{key}'.")
        from engine import project_errands  # noqa: PLC0415  (it is built from this class's own operations)

        with self.transaction():
            return project_errands.add(self, entity_id, item, count, give, give_count, gold, title, key)

    def errand_of(self, quest: str) -> Any:
        """The errand (``engine.project_errands.Errand``) the quest with this id is, or None: another kind of quest."""
        from engine import project_errands  # noqa: PLC0415

        broken = self.unreadable_rooms()
        rooms = {key: self.scene(key) for key, _label, _path in self.rooms() if key not in broken}
        return next((e for e in project_errands.errands_in(rooms, self.data_document(project_data.QUESTS)) if e.quest == quest), None)

    def conversation_answers(self) -> list[Doc]:
        """Every answer of every person's conversation in the rooms that can be read: ``{"room", "where" (the room's name),
        "entity_id", "who", "listed" (with the name the game finds them by, where that is another), "node_id", "index", "text",
        "id" (None: it has none)}``."""
        broken, found = self.unreadable_rooms(), list[Doc]()
        for key, label, _path in self.rooms():
            for entity in ops.entities(self.scene(key)) if key not in broken else ():
                if "Dialogue" not in ops.entity_behaviours(entity) or self.is_shared_player(entity.get("id"), key):
                    continue
                talk, view = ops.conversation(entity), with_prefab(entity)
                for node in ops.line_order(talk["nodes"]):
                    for i, choice in enumerate(talk["nodes"][node].get("choices") or []):
                        if talk["odd"].get((node, i)) != ["Choice"]:
                            own = choice.get("id")
                            found.append({"room": key, "where": label, "entity_id": str(entity.get("id")),
                                          "who": str(view.get("name") or "somebody"), "listed": ops.both_names(view, "somebody"),
                                          "node_id": node, "index": i,
                                          "text": str(choice.get("text") or ""), "id": own if isinstance(own, str) else None})
        return found

    def remove_quest(self, quest: str, unlink: bool = False) -> None:
        """Remove a quest (its id or title). Refused, with the places, while an object still names it (a quest giver, a
        hook...) or an answer is linked to it; a save of the game that has progress on it drops that progress when it loads.
        ``unlink``: the linked answers are let go first, and an errand's lines go with it (``add_errand``): the ones it made, with
        their openings; what waited for it goes on without it."""
        packs = self._pack_quest_ids()
        if unlink:
            from engine import project_errands  # noqa: PLC0415

            with self.transaction():
                qid, _qkey, entry = ops.find_quest(self.data_document(project_data.QUESTS), quest, packs)
                errand = self.errand_of(qid)
                if errand is not None:
                    project_errands.let_go(self, errand)
                for step, starts, _cid in ops.linked_answers(entry):
                    self.set_step_done(qid, "start" if starts else step)
                self.remove_quest(qid)
            return
        self._edit_data(project_data.QUESTS, lambda doc: (ops.remove_quest_from(doc, quest, self.quest_uses(doc, unread=True), packs), None))

    # --- templates (engine.project_ops_templates) -------------------------------------------------------
    def pack_template_entries(self) -> list[tuple[str, Doc]]:
        """``(pack name, entry)`` of every template packs bring (the game reads them after the project's own file: listed,
        never changed). A file that can't be read has none."""
        found: list[tuple[str, Doc]] = []
        for path in sorted((self.root / "packs").glob("*/data/prefabs.json")):
            try:
                data = read_json(path)
            except (OSError, ValueError):
                continue
            found += [(path.parent.parent.name, e) for e in data if isinstance(e, dict) and isinstance(e.get("id"), str)] if isinstance(data, list) else []
        return found

    def pack_templates(self) -> dict[str, str]:
        """``{template id: pack name}`` of the templates packs bring (the first pack that has an id)."""
        found: dict[str, str] = {}
        for pack, entry in self.pack_template_entries():
            found.setdefault(entry["id"], pack)
        return found

    def _every_room(self) -> dict[str, Doc]:
        """Every room as Studio has it; refused, in words, while one can't be read (what it holds may come from a template)."""
        broken = self.unreadable_rooms()
        if broken:
            names = ", ".join(self.label(key) for key in broken)
            raise ops.OpError(f"{names} can't be read, so Mesh can't tell whether objects there were made from a template or "
                              "follow one, and nothing was changed. Repair or restore that room's file first.")
        return {key: self.scene(key) for key, _label, _path in self.rooms()}

    def template_uses(self, *, strict: bool = False) -> list[Doc]:
        """Every object made from a template, in the rooms that can be read: ``{"template", "kind", "room", "who", "place"}``
        (``kind``: ``copy`` for a note, ``tied`` for a ``prefab_id``). ``strict``: refused while a room can't be read."""
        broken = set(self.unreadable_rooms())
        rooms = self._every_room() if strict else {key: self.scene(key) for key, _l, _p in self.rooms() if key not in broken}
        known = {i for i, _e in ops.templates_of(self.data_document(project_data.PREFABS))} | set(self.pack_templates())
        return ops.template_uses(rooms, {key: label for key, label, _path in self.rooms()}, known)

    def _unlisted_rooms(self) -> list[str]:
        """Room files in the folder of the world's rooms that the world doesn't list (nothing here reads or changes them)."""
        listed = {self.path(key) for key, _label, _path in self.rooms()}
        found = []
        for path in sorted((self.root / self.scenes_dir()).glob("*.json")):
            rel = path.relative_to(self.root).as_posix()
            try:
                if rel not in listed and '"entities"' in path.read_text(encoding="utf-8"):
                    found.append(rel)
            except (OSError, ValueError):
                continue
        return found

    def _say_unlisted(self) -> None:
        if (left := self._unlisted_rooms()):
            many = len(left) > 1
            self.notices.append(f"{len(left)} room {'files' if many else 'file'} the world doesn't list {'were' if many else 'was'} "
                                f"not looked at ({', '.join(left[:3])}{', ...' if len(left) > 3 else ''}): objects made from a "
                                "template there are not changed.")

    def template_plan(self, template: Any, entity_id: str, room: str | None = None, settings: Any = None) -> ops.Plan:
        """What ``update_template`` would do, without doing it: the settings it takes, and every object it changes, leaves
        alone (it has its own value) or that follows the template by itself. Nothing changes."""
        key = room or self.current
        if key not in {k for k, _label, _path in self.rooms()}:
            raise ops.OpError(f"There is no room '{key}'.")
        tid, entry = ops.find_template(self.data_document(project_data.PREFABS), template, self.pack_templates())
        source = ops.find_entity(self.scene(key), entity_id)
        chosen = [settings] if isinstance(settings, str) and settings != "all" else (None if settings in (None, "all") else settings)
        if chosen is not None and (not isinstance(chosen, list) or not all(isinstance(c, str) for c in chosen)):
            raise ops.OpError("'settings' is a list of setting names (as template_plan lists them), or \"all\".")
        return ops.plan_update(tid, entry, source, (key, str(source.get("id"))), self._every_room(), chosen,
                               self.listened_answers(), ops.templates_of(self.data_document(project_data.PREFABS)),
                               {k: label for k, label, _p in self.rooms()})

    def make_template(self, entity_id: str, name: str, room: str | None = None) -> str:
        """Make a template from an object (``room``: default the current one; ``entity_id``: its id or unique name), and the
        template's id (made from the name once and never changed). The object is noted as made from it (``placed_from``), so
        ``update_template`` can change every copy later. Its place, name, height, walking route and what belongs to its room
        aren't part of the template. An object made from another template is made from this one then; one that follows a template
        (``prefab_id``) is refused. One undo step."""
        key = room or self.current
        if key not in {k for k, _label, _path in self.rooms()}:
            raise ops.OpError(f"There is no room '{key}'.")
        packs = self.pack_templates()
        spec = project_data.DATA_FILES[project_data.PREFABS]
        with self.transaction():
            source = ops.find_entity(self.scene(key), entity_id)
            self._every_room()  # (a note in a room that can't be read may name an id: refused, as an update is)
            named = {u["template"] for u in self.template_uses(strict=True)}
            heard = self.listened_answers()
            unlinked = ops.without_links(source, heard)[1]

            def make(doc: Doc) -> tuple[Doc, str]:
                out, tid = ops.add_template_to(doc, name, source, packs, named, heard)
                known = {i for i, _e in ops.templates_of(self._data_base.get(project_data.PREFABS) or {})}
                clash = [e for e in project_data.outside_entries(self.root, spec, doc) if e["id"] == tid and tid not in known]
                if clash:  # (something else put one with that id on the file since it was read: not written over unseen)
                    raise ops.OpError(f"{spec.rel} already has a template with the id '{tid}', added by something else since "
                                      "Studio read it. Use another name, or reopen the project to see it.")
                return out, tid

            made: str = self._edit_data(project_data.PREFABS, make)

            def note(scene: Doc) -> Doc:
                out = copy.deepcopy(scene)
                ops.find_entity(out, entity_id)["placed_from"] = made
                return ops._checked(scene, out)

            self.edit_scene(note, key)
            if unlinked:
                self.notices.append(f"{unlinked} {'answer a quest listens' if unlinked == 1 else 'answers a quest listens'} to "
                                    f"{'stays' if unlinked == 1 else 'stay'} with the original: the template's conversation "
                                    "doesn't have that link.")
            if (left := ops.settings_of(source, room_bound=True)):  # (what the next object placed from it won't have)
                self.notices.append(f"Not in the template: {', '.join(ops.place_words(left))}.")
        return made

    def update_template(self, template: Any, entity_id: str, room: str | None = None, settings: Any = None) -> None:
        """Use this object's settings for its template, and for every copy of it that still has the template's old value
        (``template``: its id or unique name; ``entity_id`` in ``room``: an object made from it or following it).
        ``settings``: the settings to take (names as ``template_plan`` lists them, ``["scale", "Health.max_hp", "+Loot"]``),
        default all that differ. Copies with their own value keep it; objects that follow the template change by
        themselves, in every room. Refused while a room can't be read. Place, name, height, route and what belongs to a room
        are never copied. One undo step over every room."""
        with self.transaction():
            plan = self.template_plan(template, entity_id, room, settings)
            if not plan.settings:
                raise ops.OpError(f"There is nothing to take: what differs belongs to the place the object stands in, which "
                                  f"isn't copied. {' '.join(plan.notices())}")
            tid, entry = ops.find_template(self.data_document(project_data.PREFABS), plan.template, {})
            after = {**entry, "entity": ops.template_entity_after(entry, plan)}
            ops.check_entry(after)  # (the game must still be able to load it)
            self._edit_data(project_data.PREFABS, lambda doc: (ops.replace_entry(doc, tid, after), None))
            for key in plan.rooms():
                self.edit_scene(functools.partial(_apply_spots, spots=[s for s in plan.changes if s.room == key], names=plan.names), key)
            self.notices.extend(plan.notices())  # (what is said besides the summary: what stays, and why)
            self._say_unlisted()

    def rename_template(self, template: Any, name: str) -> None:
        """Show a template under another name. Its id, and every object made from it, are untouched."""
        packs = self.pack_templates()
        self._edit_data(project_data.PREFABS, lambda doc: (ops.rename_in(doc, template, name, packs), None))

    def remove_template(self, template: Any) -> None:
        """Remove a template (its id or name). Refused, with the places, while an object follows it (it would lose its
        settings) and while a room can't be read; copies keep a note that names nothing. A template a pack brings can't be
        removed. Also refused while an encounter set names it, or a pack's variant is made on it."""
        packs = self.pack_templates()

        def remove(doc: Doc) -> tuple[Doc, None]:
            tid = ops.find_template(doc, template, packs)[0]
            return ops.remove_from(doc, tid, self.template_uses(strict=True), packs, self._named_elsewhere(tid)), None

        self._edit_data(project_data.PREFABS, remove)
        self._say_unlisted()

    def _named_elsewhere(self, tid: str) -> list[str]:
        """Where besides objects the template ``tid`` is named: encounter sets (``enemy_prefab_ids``) and variants made on it
        (a pack's ``variant_patches.json``), as ``file: id`` for the refusal."""
        found: list[str] = []
        for path in sorted((self.root / "packs").glob("*/data/encounter_sets.json")):
            try:
                data = read_json(path)
            except (OSError, ValueError):
                continue
            for item in (data.get("encounter_sets") if isinstance(data, dict) else None) or []:
                names = [e.get("prefab_id") if isinstance(e, dict) else e for e in (item.get("enemy_prefab_ids") or [] if isinstance(item, dict) else [])]
                if tid in names:
                    found.append(f"the encounter set '{item.get('id')}' ({path.relative_to(self.root).as_posix()})")
        for path in sorted((self.root / "packs").glob("*/data/variant_patches.json")):
            try:
                data = read_json(path)
            except (OSError, ValueError):
                continue
            for item in data if isinstance(data, list) else ():
                if isinstance(item, dict) and tid in (item.get("base"), item.get("base_prefab_id")):
                    found.append(f"the variant '{item.get('id')}' ({path.relative_to(self.root).as_posix()})")
        return found

    def quest_uses(self, doc: Doc | None = None, *, unread: bool = False, linked: bool = True) -> list[Doc]:
        """Every place that names a quest, as ``{"quest", "place"}``: an object's setting or event filter, a step of
        another quest, an answer linked to it, in the rooms that can be read. ``doc``: the quests to read (default: the
        project's own, if it can be read). ``unread``: a room that can't be read counts as a use of every quest (it may
        name it), as it does for an item that is to be removed. ``linked`` False: without the answers linked to them."""
        labels = {key: label for key, label, _path in self.rooms()}
        if doc is None and project_data.QUESTS in self._readable_data():
            doc = self.data[project_data.QUESTS]
        broken = self.unreadable_rooms()
        found = ops.quest_uses({key: self._room(key) for key, _label, _path in self.rooms() if key not in broken}, labels,
                               self._templates(), self.player, doc, linked)
        if unread and doc is not None:
            found += [{"quest": qid, "place": f"{self.label(key)}: can't be read"}
                      for key in broken for qid, _key, _entry in ops.quests_of(doc)]
        return found

    def _uses_of_quests(self) -> list[Doc]:
        return self.quest_uses(linked=False)

    def listened_answers(self) -> set[str]:
        """The answer ids the quests listen to and some answer still has (none if the quests file can't be read): a copy that
        was cut and pasted, or moved to another room, keeps the id, as nobody else has it."""
        if project_data.QUESTS not in self._readable_data():
            return set()
        return ops.listened_answers(self.data[project_data.QUESTS]) & set(self._answers())

    def _answer_flags(self) -> set[str]:
        """Every flag name an answer of the project sets or clears."""
        found: set[str] = set()
        for _where, _who, entity in self._objects():
            found |= ops.behaviour_flags(entity)
            for choice in ops.answers_of(entity):
                held = choice.get("set_flags")
                found |= {str(k) for k in held} if isinstance(held, dict) else set()
                clears = choice.get("clear_flags")
                found |= {str(k) for k in clears} if isinstance(clears, list) else set()
        return found

    def _objects(self) -> list[tuple[str, str, Doc]]:
        """``(room key or "", who, object)`` of every object of the rooms, the templates and the shared player."""
        broken = self.unreadable_rooms()  # (a room that can't be read has no objects to look through)
        found = [(key, str(e.get("name") or e.get("id") or "an object"), e)
                 for key, _label, _path in self.rooms() if key not in broken for e in self._room(key).get("entities") or [] if isinstance(e, dict)]
        found += [("", name, e) for name, e in self._templates() if isinstance(e, dict)]
        return found + ([("", "The player", self.player)] if self.player else [])

    def _answers(self) -> dict[str, list[Doc]]:
        """Every answer with an id of every conversation of the project (rooms, templates, the shared player), by id."""
        found: dict[str, list[Doc]] = {}
        broken = self.unreadable_rooms()
        entities = [e for key, _label, _path in self.rooms() if key not in broken for e in self._room(key).get("entities") or []]
        entities += [e for _name, e in self._templates()] + ([self.player] if self.player else [])
        for entity in entities:
            for choice in ops.answers_of(entity) if isinstance(entity, dict) else ():
                if isinstance(choice.get("id"), str) and choice["id"].strip():
                    found.setdefault(choice["id"], []).append(choice)
        return found

    def link_answer(self, entity_id: str, node_id: str, index: int, quest: Any = None, step: Any = "start",
                    room: str | None = None, own_id: bool = False) -> None:
        """Make an answer of a conversation (``room``: default the current one; ``entity_id``: the person; ``node_id``: the
        line; ``index``: the answer, the first is 0) start a quest (``step`` ``"start"``) or finish one of its steps (a
        step's id or title). The answer gets a fixed id (one it has is kept) and the quest listens for it, so rewording
        the answer or renaming the person breaks nothing. The answer sets no flag: the quest does (``start_flags`` as it
        starts, ``reward.set_flags`` as it ends; a quest with none gets ``<quest>_started`` and ``<quest>_done``). ``quest``
        None unlinks the answer (the quest keeps its flags). An answer that was linked is linked here instead. A step
        something else starts or finishes (a zone, a counter, a person's own answer) is refused: those aren't replaced.
        An answer id another person's answer has too is never listened to for one of them: if nothing listens to it this
        answer gets an id of its own, else it is refused, naming who, unless ``own_id``: then this answer gets an id of its
        own all the same, and what listened to the shared one goes on with the others."""
        key = room or self.current
        if key not in {k for k, _label, _path in self.rooms()}:
            raise ops.OpError(f"There is no room '{key}'.")
        packs = self._pack_quest_ids()
        with self.transaction():
            current, once, words = ops._choice_at(self.scene(key), entity_id, node_id, index)
            found = self.data_document(project_data.QUESTS)
            others = self.answers_sharing(current, key, entity_id) if current is not None else []
            reassigned = False
            listening = ops.quests_listening(found, current) if quest is not None and others else []
            if listening and not own_id:
                raise ops.OpError(f"The answer id '{current}' is on {len(others) + 1} answers ({'; '.join(others)}), and the quest "
                                  f"{' and '.join(repr(t) for t in listening)} listens to it, so it can't be told which answer is meant. "
                                  "Give this one an id of its own (own_id true), or delete it and add it again: then only the "
                                  "others are heard there.")
            if listening:
                self.notices.append(f"This answer counts on its own now: the quest {' and '.join(repr(t) for t in listening)} still "
                                    f"waits for {'; '.join(others)}, not for this one.")
            elif current is not None and quest is None and others and ops.links_of(found, current):
                self.notices.append(f"{'; '.join(others)} had the same id, so it does nothing for the quest any more either.")
            if current is not None and (quest is None or not others) and ops.links_of(found, current):
                self._edit_data(project_data.QUESTS, lambda doc: (ops.unlink_in(doc, current), None))
            elif quest is None:
                raise ops.OpError("That answer isn't linked to a quest, so there is nothing to unlink.")
            choice_id = current
            if quest is not None:
                qid, _qkey, qentry = ops.find_quest(self.data_document(project_data.QUESTS), quest, packs)
                text = str(step if step is not None else "start").strip()
                slot = "start" if text.lower() == "start" else next(
                    (s["id"] for s in qentry.get("stages") or [] if isinstance(s, dict) and isinstance(s.get("id"), str)
                     and text in (s.get("id"), s.get("title"))), text)
                taken = set(self._answers()) - ({current} if current and not others else set())
                if current is None or others:  # (no id, or one another answer has too: this one gets an id of its own)
                    choice_id = ops.free_id(f"{qid}_{'start' if slot == 'start' else slot + '_done'}", taken)
                    reassigned = current is not None
                notes: list[str] = []
                used = self._answer_flags()

                def link(doc: Doc) -> tuple[Doc, None]:
                    out, said = ops.link_quest_in(doc, quest, step, str(choice_id), packs, used)
                    notes.extend(said)
                    return out, None

                self._edit_data(project_data.QUESTS, link)
                self.notices.extend(notes)
                broken = self.unreadable_rooms()
                if broken:
                    self.notices.append(f"{', '.join(self.label(k) for k in broken)} can't be read, so its answers weren't "
                                        "compared with this one: an answer there with the same id would start the quest too "
                                        "once the file is repaired.")
                if once and (current is None or reassigned):  # ("Choice once" is remembered by the id, or the words without one)
                    self.notices.append(f"The answer '{words}' is \"Choice once\": a player with an older save, who took it before it "
                                        f"was linked to '{qentry.get('title') or qid}', can choose it once more.")
            if choice_id is not None and choice_id != current:
                self.edit_scene(lambda s: ops._link_choice(s, entity_id, node_id, index, choice_id=choice_id), key)

    def answers_sharing(self, choice_id: str, room: str, entity_id: str) -> list[str]:
        """Where answers other than this person's have the id ``choice_id``, as "Room: Person (answer 'words')"."""
        labels = {k: label for k, label, _path in self.rooms()}
        found: list[str] = []
        for where, who, entity in self._objects():
            if where == room and entity.get("id") == entity_id:
                continue
            for choice in ops.answers_of(entity):
                if choice.get("id") == choice_id:
                    found.append(f"{labels.get(where) or where or 'Templates'}: {who} (answer '{choice.get('text')}')")
        return found

    def quest_warnings(self, quest: str | None = None) -> list[str]:
        """What looks wrong about the quests (``quest``: about that one, by its id), in plain words: one nothing starts,
        one that waits for an answer nobody has. A warning never refuses an edit."""
        if project_data.QUESTS not in self._readable_data():
            return []  # (an unreadable quests file: nothing can be said about it)
        return ops.quest_warnings(self.data[project_data.QUESTS], self._uses_of_quests(), quest,
                                  None if self.unreadable_rooms() else self._answers())  # (a room that can't be read may have it)

    def item_warnings(self, rooms: Iterable[str] | None = None) -> list[str]:
        """What looks wrong about how ``rooms`` (default: all) use the items, in plain words: an item that isn't there, one
        asked for in a number that can't be carried. A warning never refuses an edit."""
        if project_data.ITEMS not in self._readable_data():
            return []  # (an unreadable items file: nothing can be said about what names it)
        items = project_data.entries(self.data[project_data.ITEMS], project_data.DATA_FILES[project_data.ITEMS])
        keys = [key for key, _label, _path in self.rooms()] if rooms is None else list(rooms)
        return ops.item_warnings(items, self._uses_of_items(keys))

    # --- editing ----------------------------------------------------------------------------
    def _freeze(self, key: str, room: Doc) -> Doc:
        """The undo history's own copy of a room as it is now: never the room itself, so nothing done to the room
        afterwards (even in place) reaches it. The same copy as last time when the room is byte for byte what it
        was then, so the steps of a history share one copy of every room they did not change, instead of each
        holding its own of every room that is open.

        "What it was" is its pickle compared with the pickle of the copy: exact, including what ``==`` lets pass
        (1, 1.0 and True; the order of keys). A room that will not pickle gets a copy of its own, as it always
        did."""
        try:
            data = pickle.dumps(room, protocol=pickle.HIGHEST_PROTOCOL)
        except (pickle.PicklingError, TypeError, AttributeError):
            return copy.deepcopy(room)
        held = self._frozen.get(key)
        if held is not None and held[0] == data:
            return held[1]
        frozen: Doc = pickle.loads(data)
        self._frozen[key] = (data, frozen)
        return frozen

    def _thaw(self, key: str, frozen: Doc) -> Doc:
        """A room to edit, from the history's copy of it (which stays the history's: ``_freeze`` finds it again as
        long as the room is not changed)."""
        try:
            data = pickle.dumps(frozen, protocol=pickle.HIGHEST_PROTOCOL)
        except (pickle.PicklingError, TypeError, AttributeError):
            return copy.deepcopy(frozen)
        self._frozen[key] = (data, frozen)
        room: Doc = pickle.loads(data)
        return room

    def _snapshot(self) -> _State:
        return _State(copy_json(self.world), {key: self._freeze(key, room) for key, room in self.scenes.items()},
                      self.current, frozenset(self.dirty), self.world_dirty, copy_json(self.player), self.player_dirty,
                      copy_json(self.data))

    def _restore(self, state: _State, now: _State | None = None) -> None:
        """``now``: a snapshot taken just before, nothing changed since (undo and redo). A room whose copy in
        ``state`` is the very one in ``now`` is what it is to become already: it is left as it is."""
        self.world = copy_json(state.world)
        self.scenes = {key: self.scenes[key] if now is not None and key in self.scenes and now.scenes.get(key) is room
                       else self._thaw(key, room) for key, room in state.scenes.items()}
        for key in state.world.get("scenes") or {}:  # a room first read since (by an edit, a batch, the door tool):
            if key not in self.scenes and key in self._as_read:  # as read then, never read again from disk, where a
                self.scenes[key] = self._thaw(key, self._as_read[key])  # save since may have written the edit undone (#462 S2)
        self.current = state.current
        self.dirty = set(state.dirty)
        self.world_dirty = state.world_dirty
        self.player = copy_json(state.player)
        self.player_dirty = state.player_dirty
        self.data = copy_json(state.data)
        for rel, first in self._data_first.items():  # (a state from before a document was read: as it was read)
            self.data.setdefault(rel, copy_json(first))

    def _record(self, before: _State, uses: str | None = None) -> None:
        """``before`` is an undo step now (outside a transaction). ``uses``: a map file the edit being made uses (its
        room isn't stored yet), never released here as unused (#462 S4)."""
        for key, room in before.scenes.items():  # (#462 S1-ID: every state an edit leaves, whatever wrote it, even
            self.ids_seen.update(_ids(key, room))  # each step of a batch: none of its ids is given to another object)
        self.ids_seen.update(ops.player_line_ids(before.player))  # (R3: the shared player's, in whichever room)
        if self._tx_depth:
            return  # the transaction records once, at its end
        self._undo.append(before)
        self.keys_seen.update(before.world.get("scenes") or {})
        dropped = [*self._redo, *self._undo[:-UNDO_LIMIT]]
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()
        self.revision += 1
        if dropped and self._made:  # (#462 S4: a room only they had can't come back: the map file made for it goes)
            self._release(set().union(*(self._maps(s.world, s.scenes) for s in dropped)) - {_norm(uses or "")})

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Group several edits into one undo step; any exception puts everything back."""
        before = self._snapshot()
        made = set(self._made)
        self._tx_depth += 1
        try:
            with ops.retired_ids(self.ids_seen):
                yield
        except BaseException:
            self._tx_depth -= 1
            self._restore(before)
            self._release(set(self._made) - made)  # (#462 S4: no map file it made is left behind)
            raise
        self._tx_depth -= 1
        if not self._tx_depth and (self.scenes != before.scenes or self.world != before.world
                                   or self.player != before.player or self.data != before.data):
            self._record(before)

    def all_documents(self) -> Doc:
        """``{"world": ..., "rooms": {key: room}, "player": ...}`` with every room loaded: a whole-project
        view (rooms as stored; ``player`` is the shared player's definition, or None)."""
        return {"world": self.world, "rooms": {key: self._room(key) for key, _label, _path in self.rooms()},
                "player": self.player, "data": self._readable_data()}

    def clone(self) -> "Project":
        """A copy to try changes on (a dry run): same documents, no undo history, writes nothing."""
        copy_ = Project.__new__(Project)
        copy_.root, copy_.world_file = self.root, self.world_file
        copy_.world, copy_.scenes = copy.deepcopy(self.world), copy.deepcopy(self.scenes)
        copy_.dirty, copy_.world_dirty, copy_.current = set(self.dirty), self.world_dirty, self.current
        copy_.player, copy_.player_dirty, copy_._views = copy.deepcopy(self.player), self.player_dirty, {}
        copy_.data, copy_._data_base = copy.deepcopy(self.data), dict(self._data_base)  # (a dry run reads its own)
        copy_._data_first = dict(self._data_first)
        copy_._undo, copy_._redo, copy_.revision, copy_.writes_files, copy_._tx_depth = [], [], self.revision, False, 0
        copy_.notices = []
        copy_.session = self.session  # (a dry run of this session's project, at its revision)
        copy_._seen_on_disk = dict(self._seen_on_disk)  # (a room loaded first in the copy records when it was read)
        copy_.ids_seen = set(self.ids_seen)  # (a dry run's new objects get the ids the real edit would, then)
        copy_._as_read = dict(self._as_read)
        copy_._frozen = dict(self._frozen)  # (the history's copies are never changed: a dry run may hold the same ones)
        copy_.keys_seen = set(self.keys_seen)  # (a dry run's new room gets the key the real edit would)
        copy_._made, copy_._saved_maps, copy_.kept_files, copy_._disk_uncertain = {}, set(), [], False
        return copy_

    def load_documents(self, docs: Doc) -> None:
        """Replace the documents with ``docs`` (from ``all_documents``), for a clone made at another revision."""
        self.world, self.scenes = copy.deepcopy(docs["world"]), copy.deepcopy(docs["rooms"])
        if "player" in docs:
            self.player = copy.deepcopy(docs["player"])
        if "data" in docs:
            self.data = copy.deepcopy(docs["data"])

    def edit_scene(self, change: Callable[[Doc], Doc], key: str | None = None) -> None:
        """Replace one room with ``change(room)``. An OpError leaves everything untouched."""
        key = key or self.current
        before = self._snapshot()
        player_ids = self.shared_players(key)
        with ops.retired_ids(self.ids_seen), ops.in_room(key, player_ids):  # (#462 R3: what it makes in this room)
            updated = change(self.scene(key))
        self._record(before)
        self._store(key, updated, player_ids)

    def add_room(self, label: str) -> str:
        """A new room with its own player and a ready-to-paint map: wood floor, stone-wall border."""
        before = self._snapshot()
        world, scene, key, path = ops.new_room(self.world, label, self.scenes_dir(), self.player_template(),
                                               self.keys_seen)
        scene, map_path, skeleton = ops.add_map(scene, path, width=20, height=15, ground=ops.STARTER_FLOOR,
                                                border=ops.STARTER_WALL, tilesets=self.project_tilesets())
        self._claim_room_files(label, path, map_path)
        self._write_map_file(map_path, skeleton, new_room=label)
        self._record(before, uses=map_path)
        self.world, self.world_dirty = world, True
        self.scenes[key] = scene
        self.dirty.add(key)
        return key

    def add_hd2d_room(self, label: str, width_m: Any, depth_m: Any, *, outdoor: bool = True,
                      install_kit: bool = True) -> tuple[str, bool]:
        """A new HD-2D room ``width_m`` x ``depth_m`` m (Milestone 22A: ``project_ops.make_hd2d_room``, the HD-2D
        template's own recipe): grass ground, a camera framed for it, the default sun. A project without the HD-2D
        starter kit (a 2D project's first HD-2D room) gets it first, as the HD-2D template installs it: that is
        written straight away (like importing a model), the room itself is one undo step. Returns ``(key, whether
        the kit was installed now)``. ``install_kit=False`` (the authoring API: its changes are one undoable transaction
        and the kit is written to disk at once, so they never install it): a project that lacks the kit is an OpError
        and nothing is changed or written."""
        world, scene, key, path = ops.new_room(self.world, label, self.scenes_dir(), self.player_template(),
                                               self.keys_seen)
        scene, map_path, skeleton = ops.make_hd2d_room(scene, path, width_m, depth_m, outdoor=outdoor,
                                                       tilesets=self.project_tilesets())
        self._claim_room_files(label, path, map_path)  # (before the kit: a refused room installs nothing)
        models_missing, stale = self.hd2d_kit_gaps()
        if not install_kit and (models_missing or stale):
            what = ("doesn't have Mesh's HD-2D starter kit yet" if models_missing else
                    "has an out-of-date or incomplete copy of Mesh's HD-2D starter kit")
            raise ops.OpError(f"This project {what}, and a change can't install or refresh files, so the room "
                              f"'{label}' wasn't added and nothing was changed. In Mesh Studio, add an HD-2D room "
                              "or place a campfire: either one installs or refreshes the kit.")
        installed = self.ensure_hd2d_kit() if install_kit else False
        before = self._snapshot()
        self._write_map_file(map_path, skeleton, new_room=label)
        self._record(before, uses=map_path)
        self.world, self.world_dirty = world, True
        self.scenes[key] = scene
        self.dirty.add(key)
        return key, installed

    def _claim_room_files(self, label: str, *paths: str) -> None:
        """F15: a new room's files (its scene and map) must be its own: nothing on disk there yet (a file, a folder or a
        link this project's rooms don't list, made by hand or by another tool) and no other room's. Mesh never takes
        one over: OpError naming it, before anything is changed or written. ``save`` checks the scene again."""
        listed = {_norm(p): lbl for _k, lbl, p in self.rooms()}
        for rel in paths:
            other = listed.get(_norm(rel))
            target = self.root / rel
            if other is None and not os.path.lexists(target):
                continue
            if other is not None:
                taken = f"{rel} is already the file of the room '{other}'"
            else:
                what = "a link" if target.is_symlink() else "a folder" if target.is_dir() else "a file"
                taken = f"There is already {what} at {rel} that isn't one of this project's rooms"
            raise ops.OpError(f"{taken}, so the room '{label}' wasn't added and nothing was changed: Mesh never takes "
                              f"over a file it didn't make. Give the room another name, or move {rel} out of the way "
                              "first.")

    def hd2d_kit_gaps(self) -> tuple[bool, list[str]]:
        """What the HD-2D starter kit still needs here, reading only: ``(whether its models are missing from the
        catalogue, the textures to copy or refresh)``. ``(False, [])`` = the project has the kit."""
        from engine.hd2d import catalog  # noqa: PLC0415
        from engine.hd2d.starter_village import GROUND_TEXTURES, KIT, SCATTER_KIT  # noqa: PLC0415
        from engine.repo_root import bundled_dir, bundled_file  # noqa: PLC0415

        kit_ids = {str(m.get("id")) for m in json.loads((bundled_dir(KIT) / "catalog.json").read_text(
            encoding="utf-8")).get("models", [])}
        have = {str(m.get("id")) for m in (self._read_json(catalog.CATALOG) or {}).get("models", [])
                if isinstance(m, dict)}
        files = []
        for rel in (*GROUND_TEXTURES, *SCATTER_KIT):
            target, source = self.root / rel, bundled_file(rel)
            if source is not None and (not target.is_file() or _older_sheet(target, source)):
                files.append(rel)
        return not kit_ids & have, files

    def ensure_hd2d_kit(self) -> bool:
        """The HD-2D starter kit in the project (its models, ground textures and scatter decoration), copied from Mesh
        as the HD-2D template does; True if anything was copied now. Never overwrites a file the project has."""
        import shutil  # noqa: PLC0415

        from engine.hd2d import catalog  # noqa: PLC0415
        from engine.hd2d.starter_village import KIT  # noqa: PLC0415
        from engine.repo_root import bundled_dir, bundled_file  # noqa: PLC0415

        if not self.writes_files:
            return False
        copied = False
        models_missing, files = self.hd2d_kit_gaps()
        if models_missing:
            try:
                catalog.install_kit(self.root, bundled_dir(KIT))
                copied = True
            except catalog.CatalogError as exc:
                raise ops.OpError(f"Mesh couldn't add its HD-2D starter kit to this project: {exc}") from exc
        for rel in files:
            source = bundled_file(rel)
            if source is not None:
                target = self.root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                copied = True
        return copied

    def add_map(self, key: str | None = None) -> None:
        """Give a room without a map an empty one that covers its objects."""
        key = key or self.current
        width, height = ops.map_size_for(self.scene(key))
        before = self._snapshot()
        player_ids = ops.shared_player_ids(self._room(key))
        scene, map_path, skeleton = ops.add_map(self.scene(key), self.path(key), width=width, height=height,
                                                tilesets=self.project_tilesets())
        self._write_map_file(map_path, skeleton)
        self._record(before, uses=map_path)  # (it may be the file only a redo step used: this room's again now)
        self._store(key, scene, player_ids)

    def _write_map_file(self, map_path: str, skeleton: Doc, *, new_room: str | None = None) -> None:
        # The map file holds only the size, tileset and empty layers (the painted tiles live
        # in the room document), so it is written straight away: the Studio and play-tests
        # load it from disk even before the room is saved. #462 S4: Mesh remembers it as made, so
        # undo, a failed batch or closing can take it away again (_release) and redo put it back.
        if not self.writes_files:
            return
        ensure_starter_files(self.root)
        target = self.root / map_path
        if new_room is None and os.path.lexists(target):
            if self._unchanged(map_path) or self._holds(map_path, json_bytes(skeleton)):
                return  # (this room's map as Mesh made it, or just what it would write: kept as it is)
            what = "a link" if target.is_symlink() else "a folder" if target.is_dir() else "a file"
            raise ops.OpError(f"There is already {what} at {map_path}, where this room's map would go, and it isn't a "
                              "map Mesh made for it, so the map wasn't made: Mesh never takes over a file it didn't "
                              f"make. Move {map_path} out of the way, then try again.")
        try:  # F15: published only where nothing is, so never over anything that appeared since the room's paths were checked
            self._made[_norm(map_path)] = (map_path, write_json_new(target, skeleton))
        except FileExistsError as exc:
            what = "a link" if target.is_symlink() else "a folder" if target.is_dir() else "a file"
            room = f"the room '{new_room}' wasn't added" if new_room is not None else "the map wasn't made"
            raise ops.OpError(f"There is now {what} at {map_path} (it appeared while the map was being made), so it "
                              f"was left as it is and {room}: Mesh never takes over a file it didn't make. Move "
                              f"{map_path} out of the way, then try again.") from exc

    # --- files this session made (#462 S4) --------------------------------------------------------
    def _holds(self, rel: str, data: bytes) -> bool:
        """Whether the project's ``rel`` is a plain file (not a link) holding exactly ``data``."""
        target = self.root / rel
        try:
            return not target.is_symlink() and target.is_file() and target.read_bytes() == data
        except OSError:
            return False

    def _unchanged(self, rel: str) -> bool:
        """Whether ``rel`` is a map file this session made, still exactly as made."""
        made = self._made.get(_norm(rel))
        return made is not None and self._holds(made[0], made[1])

    def _maps(self, world: Doc, scenes: dict[str, Doc], disk: dict[str, Doc | None] | None = None) -> set[str]:
        """The map files (``_norm``) the rooms of ``world`` use: as in ``scenes``, else as first read; given ``disk``
        (a cache), a room never read here as its file on disk says."""
        found = set()
        for key, entry in (world.get("scenes") or {}).items():
            if not isinstance(entry, dict) or not entry.get("path"):
                continue
            room = scenes.get(key) or self._as_read.get(key)
            if room is None and disk is not None:
                if key not in disk:
                    disk[key] = self._read_json(str(entry["path"]))
                room = disk[key]
            tilemap = room.get("tilemap") if isinstance(room, dict) else None
            if isinstance(tilemap, dict) and tilemap.get("path"):
                scene_dir = posixpath.dirname(str(entry["path"]).replace("\\", "/"))
                found.add(_norm(posixpath.join(scene_dir, str(tilemap["path"]).replace("\\", "/"))))
        return found

    def _release(self, candidates: Iterable[str], *, history: bool = True) -> None:
        """Remove the map files among ``candidates`` (``_norm``) this session made that nothing uses any more: never
        saved with a room, nor used, with ``history``, by a room of the project now or of an undo or redo step.
        Each only if it is still exactly as made (``_remove_if_unchanged``, checked as it is removed); one changed or
        replaced since is kept, and said so in ``kept_files``. Never raises: a file left is only said so."""
        left = {c for c in candidates if c in self._made} - self._saved_maps
        if not left or not self.writes_files or self._disk_uncertain:
            return  # (after a save that needed recovery the files on disk may use any of them)
        if history:
            states = [(self.world, self.scenes), *((s.world, s.scenes) for s in (*self._undo, *self._redo))]
            for world, scenes in states:  # (rooms as held here first: most candidates are used by the room now)
                left -= self._maps(world, scenes)
                if not left:
                    return
            disk = dict[str, Doc | None]()  # (then a room never read here, as its file on disk says: read once)
            for world, scenes in states:
                left -= self._maps(world, scenes, disk)
        for norm in sorted(left):
            rel, data = self._made.pop(norm)
            self._kept(rel, _remove_if_unchanged(self.root, rel, data))

    def _kept(self, rel: str, reason: str | None) -> None:
        if reason is not None:
            self.kept_files.append({"path": rel, "reason": reason})
            _LOG.warning("Mesh made %s and no longer needs it, but left it in place: %s", rel, reason)

    def _ready_maps(self, state: _State) -> None:
        """Before undo or redo makes ``state`` the project: each map file this session made that a room of it uses and
        that has gone from disk is written again, as made (#462 S4: an undone room comes back whole, or not at all).
        If one can't be, the ones written now are removed again and OpError says so: the project and its history are as
        they were. One changed or replaced since is left as it is, the room using it as it is now (no longer counted as
        Mesh's: ``kept_files``)."""
        if not self._made or not self.writes_files:
            return
        written: list[tuple[str, bytes]] = []
        for norm in sorted(self._maps(state.world, state.scenes) & set(self._made)):
            rel, data = self._made[norm]
            try:
                if os.path.lexists(self.root / rel):
                    raise FileExistsError(rel)
                write_bytes_new(self.root / rel, data)
            except FileExistsError as exc:
                if not os.path.lexists(self.root / rel):  # (not the map: a file where its folder should be)
                    self._undo_ready(written)
                    raise self._cant_ready(rel, exc) from exc
                if not self._holds(rel, data):
                    del self._made[norm]
                    self._kept(rel, "it was changed after Mesh made it, so the room uses it as it is now")
                continue
            except OSError as exc:
                self._undo_ready(written)
                raise self._cant_ready(rel, exc) from exc
            written.append((rel, data))

    def _undo_ready(self, written: list[tuple[str, bytes]]) -> None:
        for rel, data in written:  # (the maps ``_ready_maps`` wrote for an undo or redo that isn't happening)
            self._kept(rel, _remove_if_unchanged(self.root, rel, data))

    @staticmethod
    def _cant_ready(rel: str, exc: OSError) -> ops.OpError:
        return ops.OpError(f"{rel} has gone from disk and Mesh couldn't write it again ({exc}), so nothing was undone "
                           "or redone: a room needs that map file. Make sure its folder can be written to, then try "
                           "again.")

    def discard_unsaved_files(self) -> None:
        """The project is closed (or its edits dropped) without saving them: the map files this session made that no
        save has used are removed, if unchanged (#462 S4). Undo and redo end with the session. (Nothing after a save
        that needs recovery: ``_release``.)"""
        self._release(set(self._made) - self._saved_maps, history=False)

    # --- tilesets -------------------------------------------------------------------------
    def map_path(self, key: str | None = None) -> str | None:
        """Project-relative path of a room's map file, or None if the room has no map."""
        tilemap = self.scene(key).get("tilemap")
        if not isinstance(tilemap, dict) or not tilemap.get("path"):
            return None
        scene_dir = posixpath.dirname(self.path(key or self.current).replace("\\", "/"))
        return posixpath.normpath(posixpath.join(scene_dir, str(tilemap["path"]).replace("\\", "/")))

    def _read_json(self, rel: str) -> Doc | None:
        try:
            data = json.loads((self.root / rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def project_tilesets(self) -> list[tuple[str, int]]:
        """The tilesets new maps reference, with their first tile ids: the start room's, else the starter's."""
        start_map = self.map_path(self.start_key())
        doc = self._read_json(start_map) if start_map else None
        found = ops.map_tilesets(doc, start_map) if doc and start_map else []
        return found or [(ops.TILESET_SOURCE, 1)]

    def room_tilesets(self, key: str | None = None) -> list[Doc]:
        """The tilesets a room's map can paint with, in palette order.

        Each: ``{name, source, firstgid, image, columns, rows, count, tile, hints}``; ``hints``
        maps a local tile id to the ``{label, layer}`` its tileset suggests (the starter's do).
        """
        ensure_starter_files(self.root)
        map_rel = self.map_path(key)
        map_doc = self._read_json(map_rel) if map_rel else None
        out = []
        for source, firstgid in ops.map_tilesets(map_doc, map_rel) if map_doc and map_rel else []:
            data = self._read_json(source)
            if not data or not data.get("image"):
                continue
            tile = int(data.get("tilewidth") or ops.TILE_SIZE)
            columns = int(data.get("columns") or max(1, int(data.get("imagewidth", tile)) // tile))
            count = int(data.get("tilecount") or 0)
            hints = {}
            for entry in data.get("tiles") or []:
                props = {p.get("name"): p.get("value") for p in entry.get("properties") or [] if isinstance(p, dict)}
                layer = props.get("layer")
                hints[int(entry["id"])] = {"label": str(props.get("label") or ""),
                                           "layer": layer if layer in (ops.GROUND, ops.WALLS, ops.OVERHEAD) else None}
            image = (self.root / posixpath.dirname(source) / str(data["image"])).resolve()
            out.append({"name": str(data.get("name") or posixpath.splitext(posixpath.basename(source))[0]),
                        "source": source, "firstgid": firstgid, "image": str(image), "columns": columns,
                        "rows": -(-count // columns), "count": count, "tile": tile, "hints": hints})
        return out

    def import_tileset(self, image_path: Path | str, tile_size: int, name: str, owner: Any = None) -> Doc:
        """Copy an image into the project as a tileset every room can paint with.

        The image is cut to whole tiles and, if its tiles aren't the map's size, scaled so
        they are: tiles always line up with the grid. Transparency is kept. Writes
        ``assets/tilesets/<name>.png`` and ``.json`` and adds the tileset to every room's
        map file straight away (map files hold no painted tiles and an unused tileset is
        harmless, so importing isn't part of undo). Returns ``{name, source, count, scaled}``.

        ``owner``: the ``project_ownership.Ownership`` Studio holds (#462). Every file the import would write must be
        one it covers (``owns``): a room the world lists in another Mesh project (one nested in this one, with its
        own owner) refuses the whole import before anything is written.
        """
        from PIL import Image  # noqa: PLC0415

        source = Path(str(image_path).strip().strip('"'))
        if not source.is_file():
            raise ops.OpError(f"There is no file at {source}.")
        if not 8 <= int(tile_size) <= 256:
            raise ops.OpError("The tile size must be between 8 and 256 pixels.")
        try:
            with Image.open(source) as img:
                image = img.convert("RGBA")
        except (OSError, ValueError) as exc:
            raise ops.OpError(f"{source.name} isn't an image Mesh can read.") from exc
        columns, rows = image.width // tile_size, image.height // tile_size
        if columns < 1 or rows < 1:
            raise ops.OpError(f"The image ({image.width}x{image.height}) is smaller than one {tile_size} px tile.")
        if columns * rows > 4096:
            raise ops.OpError("That's more than 4096 tiles; split the image into smaller tilesets.")
        image = image.crop((0, 0, columns * tile_size, rows * tile_size))
        size = (columns * ops.TILE_SIZE, rows * ops.TILE_SIZE)
        if tile_size != ops.TILE_SIZE:
            image = image.resize(size, Image.Resampling.NEAREST if tile_size < ops.TILE_SIZE else Image.Resampling.LANCZOS)
        label = (name or source.stem).strip() or "Tileset"
        slug = ops.slug(label)
        folder = posixpath.dirname(ops.TILESET_SOURCE)
        candidate, n = slug, 2
        while (self.root / folder / f"{candidate}.json").exists() or (self.root / folder / f"{candidate}.png").exists():
            candidate, n = f"{slug}_{n}", n + 1
        document = ops.tileset_document(label, f"{candidate}.png", *size)
        picture, rel = f"{folder}/{candidate}.png", f"{folder}/{candidate}.json"
        maps = self._maps_with_tileset(rel)
        # Every file the import will write, known before any is: all of them must be ones ``owner`` covers (#462).
        foreign = [d for d in (picture, rel, *maps) if owner is not None and not owner.owns(self.root / d)]
        if foreign:
            raise ops.OpError(
                f"Not imported: {', '.join(foreign)} {'is' if len(foreign) == 1 else 'are'} in another Mesh project "
                f"than the one held ({owner.root}), so nothing was written: that project has its own owner.")
        (self.root / folder).mkdir(parents=True, exist_ok=True)
        image.save(self.root / picture)
        write_json_atomic(self.root / rel, document)
        for map_rel, updated in maps.items():
            write_json_atomic(self.root / map_rel, updated)
        return {"name": label, "source": rel, "count": document["tilecount"], "scaled": tile_size != ops.TILE_SIZE}

    IMAGE_TYPES = (".png", ".gif", ".bmp", ".jpg", ".jpeg", ".webp")

    def import_sprite(self, image_path: Path | str) -> str:
        """Copy a picture into ``assets/sprites/`` (as PNG, transparency kept) and return its
        project-relative path. An image already inside the project is used where it is."""
        from PIL import Image  # noqa: PLC0415

        source = Path(str(image_path).strip().strip('"'))
        if not source.is_file():
            raise ops.OpError(f"There is no file at {source}.")
        try:
            inside = source.resolve().relative_to(self.root.resolve())
        except ValueError:
            inside = None
        if inside is not None:
            return inside.as_posix()
        try:
            with Image.open(source) as img:
                image = img.convert("RGBA")
        except (OSError, ValueError) as exc:
            raise ops.OpError(f"{source.name} isn't an image Mesh can read.") from exc
        folder = self.root / "assets" / "sprites"
        folder.mkdir(parents=True, exist_ok=True)
        stem, n = ops.slug(source.stem) or "sprite", 2
        candidate = stem
        while (folder / f"{candidate}.png").exists():
            candidate, n = f"{stem}_{n}", n + 1
        image.save(folder / f"{candidate}.png")
        return f"assets/sprites/{candidate}.png"

    # --- sounds (Milestone 21B: copied in straight away, like pictures; not part of undo) ----------------------------
    def sounds(self) -> list[str]:
        """Every sound file under ``assets/`` (.wav, .ogg, .mp3), project-relative, ambience first."""
        from engine.sound_emitters import SOUND_FILES  # noqa: PLC0415

        assets = self.root / "assets"
        found = [p for p in assets.rglob("*") if p.suffix.lower() in SOUND_FILES] if assets.is_dir() else []
        rel = [p.relative_to(self.root).as_posix() for p in found]
        return sorted(rel, key=lambda r: (not r.startswith("assets/ambience/"), r.lower()))

    def music_files(self) -> list[str]:
        """Every sound file under ``assets/`` (.wav, .ogg, .mp3), project-relative, ``assets/music/`` first (Milestone
        23D: a room's soundtrack; other sounds can be music too)."""
        return sorted(self.sounds(), key=lambda r: (not r.startswith("assets/music/"), r.lower()))

    def import_sound(self, sound_path: Path | str, folder_name: str = "ambience") -> str:
        """Copy a sound file into ``assets/ambience/`` (or ``assets/<folder_name>/``: "music" for a room's
        soundtrack) and return its project-relative path, after checking this computer can play it
        (``sound_emitters.sound_problem``). One already in the project is used where it is; one with the same name
        and the same bytes is not copied again; one with the same name and other bytes is copied under a new name
        (``_2``...): a file already there is never replaced."""
        import shutil  # noqa: PLC0415

        from engine.sound_emitters import sound_problem  # noqa: PLC0415

        source = Path(str(sound_path).strip().strip('"'))
        problem = sound_problem(source)
        if problem:
            raise ops.OpError(problem)
        try:
            inside = source.resolve().relative_to(self.root.resolve())
        except ValueError:
            inside = None
        if inside is not None:
            return inside.as_posix()
        if folder_name not in ("ambience", "music"):
            raise ValueError(f"sounds are imported into assets/ambience or assets/music, not {folder_name!r}")
        folder = self.root / "assets" / folder_name
        folder.mkdir(parents=True, exist_ok=True)
        stem, suffix, n = ops.slug(source.stem) or "sound", source.suffix.lower(), 2
        candidate = stem
        while (folder / f"{candidate}{suffix}").exists():
            if (folder / f"{candidate}{suffix}").read_bytes() == source.read_bytes():
                return f"assets/{folder_name}/{candidate}{suffix}"  # already copied in
            candidate, n = f"{stem}_{n}", n + 1
        shutil.copyfile(source, folder / f"{candidate}{suffix}")
        return f"assets/{folder_name}/{candidate}{suffix}"

    # --- HD-2D models (engine.hd2d.catalog: copied in straight away, like pictures; not part of undo) ----------
    def model_assets(self) -> list[Any]:
        """The project's Blender models: the catalogue's, then any other .glb, as ``ModelAsset``s."""
        from engine.hd2d import catalog  # noqa: PLC0415

        listed: list[Any] = self._catalog_call(catalog.assets, self.root)
        return listed

    def import_model(self, source: Path | str, **fields: Any) -> Any:
        """Copy a Blender .glb into ``assets/models/`` with its preview and catalogue entry (``name``, ``category``,
        ``notes``, ``license``, ``pixels``). Returns the ``ModelAsset``; raises OpError and writes nothing if refused."""
        from engine.hd2d import catalog  # noqa: PLC0415

        return self._catalog_call(catalog.import_model, self.root, source, **fields)

    def plan_reimport(self, ref: str, source: Path | str | None = None) -> Any:
        """What reimporting model ``ref`` would change, judged against every room as edited now. Writes nothing."""
        from engine.hd2d import catalog  # noqa: PLC0415

        return self._catalog_call(catalog.plan_reimport, self.root, ref, source, rooms=self.all_documents()["rooms"])

    def reimport_model(self, ref: str, source: Path | str | None = None) -> Any:
        """Replace model ``ref``'s file with a new export; every placed copy keeps its id and place."""
        from engine.hd2d import catalog  # noqa: PLC0415

        return self._catalog_call(catalog.reimport_model, self.root, ref, source, rooms=self.all_documents()["rooms"])

    def set_model_properties(self, ref: str, **fields: Any) -> Any:
        from engine.hd2d import catalog  # noqa: PLC0415

        return self._catalog_call(catalog.set_properties, self.root, ref, **fields)

    @staticmethod
    def _catalog_call(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        from engine.hd2d.catalog import CatalogError  # noqa: PLC0415

        try:
            return func(*args, **kwargs)
        except CatalogError as err:
            raise ops.OpError(str(err)) from err

    def images(self) -> list[str]:
        """Every picture under ``assets/`` (tilesets aside), project-relative, sprites first. Model previews are the
        model browser's, not pictures to give objects."""
        assets = self.root / "assets"
        found = [p for p in assets.rglob("*") if p.suffix.lower() in self.IMAGE_TYPES and "tilesets" not in p.parts
                 and "templates" not in p.parts and "models" not in p.parts] if assets.is_dir() else []
        rel = [p.relative_to(self.root).as_posix() for p in found]
        return sorted(rel, key=lambda r: (not r.startswith("assets/sprites/"), r.lower()))

    def _maps_with_tileset(self, tileset_rel: str) -> dict[str, Doc]:
        """Every room's map file that doesn't reference the tileset yet, as it will be with it (each map file once,
        however many rooms use it). Nothing is written here."""
        counts: dict[str, int] = {}
        changed: dict[str, Doc] = {}
        for key, _label, _path in self.rooms():
            map_rel = self.map_path(key)
            map_doc = self._read_json(map_rel) if map_rel else None
            if map_rel is None or map_doc is None:
                continue
            for src, _gid in ops.map_tilesets(map_doc, map_rel):
                if src not in counts:
                    counts[src] = int((self._read_json(src) or {}).get("tilecount") or 0)
            updated = ops.with_tileset(map_doc, map_rel, tileset_rel, counts)
            if updated != map_doc:
                changed[map_rel] = updated
        return changed

    def link_rooms(self, key_a: str, at_a: tuple[float, float], key_b: str, at_b: tuple[float, float] | None = None,
                   elevation_a: float = 0.0, arrival_a: tuple[float, float] | None = None) -> None:
        """Connect two rooms with a door in each (at ``at_a`` in room ``key_a``, ``at_b`` in ``key_b``), each with its
        arrival spot. ``elevation_a`` (px; an HD-2D room): the floor the door in ``key_a`` stands on, and ``arrival_a`` where
        whoever comes back arrives there (None: the usual spot). ``at_b`` None: a spot of ``key_b`` the player can stand on
        and walk to, near where its player starts (``ops.link_rooms``)."""
        before = self._snapshot()
        ids_a, ids_b = ops.shared_player_ids(self._room(key_a)), ops.shared_player_ids(self._room(key_b))
        # (Studio's door tool: its doors' ids never given back either; an HD-2D arrival spot looks at this project's models)
        with ops.retired_ids(self.ids_seen), ops.in_project(self.root):
            a, b = ops.link_rooms(self.scene(key_a), key_a, self.label(key_a), at_a, self.scene(key_b), key_b,
                                  self.label(key_b), at_b, player=self.player, elevation_a=elevation_a,
                                  arrival_a=arrival_a)
        self._record(before)
        self._store(key_a, a, ids_a)
        self._store(key_b, b, ids_b)

    def _map_file_at_size(self, key: str) -> tuple[str, Doc] | None:
        """An HD-2D room grown in Studio (``ops.expand_hd2d_room``): its map file (the map's size, tilesets and empty
        layers; the tiles live in the room) at the room's size, to be saved with it; None when they already agree.
        A map file with tiles of its own is never resized: OpError, and nothing is saved."""
        scene = self.scenes[key]
        info, rel = ops.map_info(scene), self.map_path(key)
        if not isinstance((scene.get("settings") or {}).get("hd2d"), dict) or info is None or rel is None:
            return None
        doc = self._read_json(rel)
        if doc is None:  # missing or unreadable: never rebuilt (its tilesets are only in it), never passed over
            saved = self._read_json(self.path(key))  # ... unless the room's size is what was saved with it before
            saved_info = ops.map_info(saved) if saved is not None else None
            if saved_info is not None and (saved_info["width"], saved_info["height"]) == (info["width"], info["height"]):
                return None
            state = "can't be read" if (self.root / rel).exists() else "is missing"
            raise ops.OpError(f"{rel} {state}, so it can't be kept at the room's {info['width']} x {info['height']} "
                              "tiles; nothing was saved. Put the map file back (or undo the change of size) and save "
                              "again.")
        if (doc.get("width"), doc.get("height")) == (info["width"], info["height"]):
            return None
        layers = doc.get("layers")
        if doc.get("infinite") or not isinstance(layers, list) or not all(
                isinstance(layer, dict) and layer.get("type") == "tilelayer" and not any(layer.get("data") or [])
                for layer in layers):
            raise ops.OpError(f"{rel} has tiles or objects of its own, so it isn't resized to the room's "
                              f"{info['width']} x {info['height']} tiles; nothing was saved.")
        w, h = info["width"], info["height"]
        resized = {**doc, "width": w, "height": h,
                   "layers": [{**layer, "width": w, "height": h, "data": [0] * (w * h)} for layer in layers]}
        return rel, resized

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._ready_maps(self._undo[-1])  # (#462 S4: OpError, and nothing changed, if a room's map can't be)
        now = self._snapshot()
        self._redo.append(now)
        self.keys_seen.update(self.world.get("scenes") or {})
        self._restore(self._undo.pop(), now)
        self.revision += 1
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._ready_maps(self._redo[-1])  # (#462 S4: OpError, and nothing changed, if a room's map can't be)
        now = self._snapshot()
        self._undo.append(now)
        self.keys_seen.update(self.world.get("scenes") or {})
        self._restore(self._redo.pop(), now)
        self.revision += 1
        return True

    def save(self, owner: Any = None) -> list[str]:
        """Write every changed room, the world file and the shared player as one save (``engine.project_save``): all
        of them or none. Returns the paths written. A save that fails raises SaveError (an ops.OpError) with a report
        of what happened to each file; nothing here changes then (the edits stay unsaved, undo as it was).
        ``last_save_report`` holds the outcome either way, ``last_save_backups`` outside changes kept beside files.

        ``owner``: the ``project_ownership.Ownership`` a writer outside Studio holds (#462 R5 remediation B). Every
        file this save would write (the exact list handed to ``save_documents``) must be one it covers (``owns``):
        a room the world lists in another Mesh project (one nested in this one, with its own owner) refuses the whole
        save before anything is written (``not_this_project``)."""
        self.last_save_backups, self.last_save_report = [], None
        rooms = sorted(self.dirty)
        planned = [(self.path(key), "room") for key in rooms]
        if self.world_dirty:
            planned.append((self.world_file, "world"))
        if self.player_dirty and self.player is not None:
            try:  # (the shared player is an entry of the templates' file: an unreadable one refuses the save, before anything is written: H1-F2)
                self._prefab_catalogue()
                self.data_document(project_data.PREFABS)
            except ops.OpError as err:
                message = str(err) if "isn't a prefab list" in str(err) else self._unreadable_prefabs(str(err))
                raise self._refused(refused("prefab_catalogue_unreadable", message, [*planned, (self.PREFABS, "prefabs")], self.root)) from err
            if sum(1 for i, _e in ops.templates_of(self.data[project_data.PREFABS]) if i == ops.PLAYER_PREFAB) > 1:
                self.notices.append(f"{self.PREFABS} has two entries for the player: the change was written into both.")
        changed_data = self._data_changed()
        planned += [(rel, "data") for rel in changed_data]
        try:  # an HD-2D room's map file at the room's size first: checked before anything is written
            maps = [m for m in (self._map_file_at_size(key) for key in rooms) if m is not None]
        except ops.OpError as err:
            raise self._refused(refused("map_file_conflict", str(err), planned, self.root)) from err
        documents: list[tuple[str, str, Any]] = [(rel, "map", doc) for rel, doc in maps]
        documents += [(self.path(key), "room", self.scenes[key]) for key in rooms]
        if self.world_dirty:
            documents.append((self.world_file, "world", self.world))
        to_save = {rel: self._to_save(rel) for rel in changed_data}  # (the shared player is an entry of the templates' file)
        for rel in changed_data:
            # Only the entries that changed, put onto the file as it is now, as its own text (``project_data``): a damaged
            # file refuses the save here, before anything is written, and one made or changed outside since it was read
            # is kept beside it as ``.outside-change.bak`` (``data_document`` noted when it was read).
            try:
                data = project_data.merged_bytes(self.root, project_data.DATA_FILES[rel], self._data_base[rel], to_save[rel])
            except project_data.DataError as err:
                involved = [(r, kind) for r, kind, _doc in documents] + [(rel, "data")]
                raise self._refused(refused(err.code, str(err), involved, self.root)) from err
            if data is not None:
                documents.append((rel, "data", data))
        foreign = [rel for rel, _kind, _doc in documents if owner is not None and not owner.owns(self.root / rel)]
        if foreign:
            from engine.project_ownership import project_root  # noqa: PLC0415
            from engine.repo_root import project_of  # noqa: PLC0415

            # (a shared content root: a packs/-only folder outside the project held; anything else outside is another project
            # or a bare folder, with the generic wording)
            resolved = {rel: (self.root / rel).resolve() for rel in foreign}
            outside = [rel for rel, path in resolved.items() if not path.is_relative_to(owner.root)
                       and project_root(path) is None and project_of(path) is not None]
            where = (f"in a separate content root outside the project held ({owner.root}): a shared root is its own "
                     "project, and Mesh Studio on this project doesn't save into it (#917 D-6)" if outside else
                     f"in another Mesh project than the one held ({owner.root})")
            raise self._refused(refused(
                "not_this_project", f"{', '.join(foreign)} {'is' if len(foreign) == 1 else 'are'} {where}, so nothing "
                "was saved: that project has its own owner.",
                [(rel, kind) for rel, kind, _doc in documents], self.root))
        try:
            # A room file this project never read or wrote (a new room's, or a listed room's missing file) is created by
            # this save: never over something another tool put there meanwhile (F15).
            fresh = {self.path(key) for key in rooms if self.path(key) not in self._seen_on_disk}
            outcome = save_documents(self.root, documents, self._seen_on_disk, fresh)
        except SaveError as err:
            self._refused(err)
            raise
        self.last_save_report, self.last_save_backups = outcome, list(outcome["outside_change_backups"])
        # Undo or redo past this save comes back to rooms other than what was just written: they are to save again,
        # in the states that have them (#462 S2: not in one from before a new room was added, or after it was undone),
        # and so is a room the world just written doesn't list (its file may be gone by then: it is no room's now).
        saved, world, player = frozenset(self.dirty), self.world_dirty, self.player_dirty
        for rel in changed_data:  # (what is on the file now, as far as Studio knows: the next save compares with it)
            self.data[rel] = copy_json(to_save[rel])
            self._data_base[rel] = copy_json(self.data[rel])
            kept = project_data.outside_entries(self.root, project_data.DATA_FILES[rel], self.data[rel])
            if kept:  # (what something else added meanwhile and the merge kept: Studio knows it now)
                self._learn(rel, kept)
        listed = set(self.world.get("scenes") or {})
        self._undo, self._redo = [[replace(s, dirty=(s.dirty | saved | (set(s.world.get("scenes") or {}) - listed))
                                           .intersection(s.world.get("scenes") or {}),
                                           world_dirty=s.world_dirty or world,
                                           player_dirty=s.player_dirty or player) for s in stack]
                                  for stack in (self._undo, self._redo)]
        self.dirty.clear()
        self.world_dirty = False
        self.player_dirty = False
        for rel, _doc in maps:  # (#462 S4: an HD-2D map Mesh made, saved at the room's size, is still Mesh's)
            if _norm(rel) in self._made:
                try:
                    self._made[_norm(rel)] = (rel, (self.root / rel).read_bytes())
                except OSError:
                    del self._made[_norm(rel)]
        self._saved_maps |= self._maps(self.world, self.scenes) & set(self._made)  # (saved: the person's now, kept)
        return [doc["path"] for doc in outcome["documents"]]

    def _refused(self, err: SaveError) -> SaveError:
        """A failed save, recorded: the edits stay as they are, unsaved (dirty, undo and revision untouched)."""
        self.last_save_report, self.last_save_backups = err.report, list(err.report["outside_change_backups"])
        self._disk_uncertain = self._disk_uncertain or bool(err.report.get("recovery_required"))  # (#462 S4)
        return err
