"""Mesh's one authoring API: named, validated changes to a project.

AI clients (over MCP: ``apply_changes``, ``propose_changes``) and the command line (``mesh author``) edit
projects through this module (via ``engine.authoring_session``), which runs the operations in ``engine.project_ops``
(room edits) and a few ``engine.studio_project.Project`` methods (project edits: ``add_room``, ``add_map``,
``link_rooms``, ``set_start_room``, ``share_player``) on a Project. The list of operations, their settings and
their descriptions come from those functions themselves (``describe``).

Not everything goes through here: Mesh Studio's own edits call ``Project.edit_scene`` directly, and the older
paths (``engine.ai_ops`` ``apply_ops``, the plan executor, ``mesh scene ...``, the live editor's
``entity_persist``) write files themselves. ``tests/test_authoring_catalogue_contract.py`` lists every edit path
and which of these it is.

A change is a dict: ``{"op": "place_prefab", "room": "start", "prefab": "person", "x": 320, "y": 200}``.

- ``room`` is a room key (``read_project`` lists them); it defaults to the project's current room.
- Settings named ``entity_id`` take an object's id or its unique name.
- ``prefab`` takes a prefab id (or display name); ``entity`` (to duplicate) takes an id or name.
- ``model`` (an HD-2D structure) takes a model from ``models`` (``read_project`` lists them): its catalogue id or
  its project-relative .glb path. Models are imported by a person in Mesh Studio; changes can't add files.
- ``"@2"`` stands for the id of the object (or the index of the light) created by change number 2
  (counting from 0) of the same batch, so one batch can add a person and give them a conversation.

``apply`` runs a batch as one transaction: all of it, or (if any change is refused) none of it,
with a message saying which change and why. ``changes_between`` and ``summarize`` describe what
a batch did, for people to review before accepting it.
"""

from __future__ import annotations

import copy
import inspect
import json
from pathlib import Path
from typing import Any, Callable

from engine import project_data, project_errands
from engine import project_ops as ops
from engine.paths import project_content_roots, using_content_roots
from engine.schema_validation import SchemaValidationError
from engine.studio_project import Project

Doc = dict[str, Any]


def _add_hd2d_room(self: Project, label: str, width_m: Any, depth_m: Any, *, outdoor: bool = True) -> str:
    """A new HD-2D room ``width_m`` x ``depth_m`` metres (grass ground, a camera framed for it, the default sun). The project
    must already have Mesh's HD-2D starter kit (a first HD-2D room made in Mesh Studio installs it): a change never
    installs files, so a project without it is refused and nothing changes. (``self``: the project, as the other project
    operations are written.)"""
    return self.add_hd2d_room(label, width_m, depth_m, outdoor=outdoor, install_kit=False)[0]


# Edits of a whole project rather than one room (they create rooms and write map files).
_PROJECT_OPS: dict[str, Callable[..., Any]] = {
    "add_hd2d_room": _add_hd2d_room,
    "add_room": Project.add_room,
    "add_map": Project.add_map,
    "link_rooms": Project.link_rooms,
    "rename_room": Project.rename_room,
    "set_start_room": Project.set_start_room,
    "share_player": Project.share_player,
    "add_item": Project.add_item,
    "set_item": Project.set_item,
    "remove_item": Project.remove_item,
    "add_quest": Project.add_quest,
    "set_quest": Project.set_quest,
    "remove_quest": Project.remove_quest,
    "link_answer": Project.link_answer,
    "make_template": Project.make_template,
    "update_template": Project.update_template,
    "rename_template": Project.rename_template,
    "remove_template": Project.remove_template,
    "set_step_done": Project.set_step_done,
    "add_errand": Project.add_errand,
}
ITEM_OPS = ("add_item", "set_item", "remove_item")  # the items file's operations (``engine.project_ops_data``)
QUEST_OPS = ("add_quest", "set_quest", "remove_quest", "link_answer", "set_step_done", "add_errand")  # the quests file's (``engine.project_ops_quests``)
# project operations that also edit one room (``room``) and its object (``entity_id``)
ROOM_DATA_OPS = ("link_answer", "add_errand", "make_template", "update_template")
# Settings the API fills in itself, never the caller.
_IMPLICIT = {"scene", "scene_key", "self", "listened", "used_by", "held"}
# The room edits: the ONLY ``project_ops`` functions an authoring change can name (A-03). Each is
# ``(scene, ...) -> scene`` (or ``(scene, ...) -> (scene, id)``) and changes the scene. A new project_ops function is
# never an edit until it is added here on purpose; tests/test_authoring_read_only_ops.py fails if one is in neither set.
EDIT_OPS: frozenset[str] = frozenset({
    "add_behaviour", "add_choice", "add_light", "add_line", "add_river", "animation_use_picture", "carve_river_bed",
    "clear_scatter", "clear_scatter_in_rivers", "clear_terrain_paint", "duplicate_light", "expand_hd2d_room",
    "flatten_all_terrain", "give_entity_new_id", "move_entity", "paint_terrain_stroke", "paint_tiles", "paste_entity", "place_blank",
    "place_prefab", "place_structure", "remove_behaviour", "remove_choice", "remove_entity", "remove_light",
    "remove_line", "remove_river", "remove_structure", "remove_trigger_zone", "remove_water", "remove_waterfall",
    "rename_entity", "reset_animation", "resize_map", "scatter_stroke", "sculpt_terrain", "sculpt_terrain_stroke",
    "set_animation", "set_behaviour_param", "set_behaviour_params", "set_body_scale", "set_campfire", "set_choice", "set_clip", "set_collider",
    "set_conversation", "set_depth_of_field", "set_dialogue_text", "set_door", "set_entity_fields", "set_hd2d_backdrop",
    "set_hd2d_bloom", "set_hd2d_camera", "set_hd2d_haze", "set_hd2d_post", "set_hd2d_shadows", "set_hd2d_sun", "set_light", "set_line",
    "set_look", "set_motion", "set_particles", "set_picture", "set_picture_rules", "set_rain", "set_river",
    "set_room_lighting", "set_room_music", "set_room_name_card", "set_scatter", "set_shadows", "set_show_when", "set_solid",
    "set_sound_emitter", "set_start_rules", "set_structure", "set_terrain_edges", "set_terrain_paint",
    "set_trigger_zone", "set_water", "set_water_reflections", "set_waterfall", "set_weather", "set_weather_exposure",
    "set_weather_sounds", "set_wet_ground", "set_wind", "settle_on_ground",
})
# ``(scene, ...) -> Doc`` functions that only read (they return something *about* the room, not the room), or prepare.
# Naming one in a change is refused: applying one would replace the room with its answer.
NOT_EDITS: frozenset[str] = frozenset({
    "ensure_entity_ids", "find_entity", "expand_players", "casts_shadow", "flicker_name", "depth_of_field_of", "post_of",
    "haze_of", "bloom_of", "body_scale_of", "indoor_weather", "room_music", "weather_sounds_of", "hd2d_camera_of", "hd2d_room_size",
    "hd2d_sun_of",
})


class ChangeError(ValueError):
    """A change was refused; ``str(err)`` names the change and the reason, for people and AIs."""

    def __init__(self, index: int, op: str, message: str) -> None:
        super().__init__(f"Change {index} ({op}): {message}")
        self.index, self.op, self.reason = index, op, message


def _room_ops() -> dict[str, Callable[..., Any]]:
    """Every room edit: the ``project_ops`` functions named in ``EDIT_OPS`` (a missing one is an error, at once)."""
    return {name: getattr(ops, name) for name in sorted(EDIT_OPS)}


def operations() -> dict[str, Callable[..., Any]]:
    return {**_room_ops(), **_PROJECT_OPS}


def describe() -> list[Doc]:
    """Every operation with its settings and what it does: what an AI or a person can ask for."""
    out = []
    for name, func in sorted(operations().items()):
        signature = inspect.signature(func)
        params = []
        if name not in _PROJECT_OPS:
            params.append({"name": "room", "type": "str", "required": False,
                           "note": "room key (default: the current room)"})
        for param in signature.parameters.values():
            if param.name in _IMPLICIT:
                continue
            entry: Doc = {"name": param.name, "type": str(param.annotation).replace("Doc", "object"),
                          "required": param.default is inspect.Parameter.empty}
            if param.default is not inspect.Parameter.empty and param.default is not ops._UNSET:
                entry["default"] = param.default if isinstance(param.default, (str, int, float, bool, type(None))) else repr(param.default)
            if param.kind is inspect.Parameter.VAR_KEYWORD:
                entry.update(type="object", required=False, note=f'one object of settings, e.g. {{"{param.name}": {{"scale": 1.2}}}}')
            if param.name == "entity_id":
                entry["note"] = "an object's id or its unique name, or @N for one made earlier in the batch"
            params.append(entry)
        doc = inspect.getdoc(func) or ""
        out.append({"op": name, "summary": doc.split("\n\n")[0].replace("\n", " "), "params": params,
                    "scope": "project" if name in _PROJECT_OPS else "room"})
    return out


# --------------------------------------------------------------------------------------- apply
def apply(project: Project, changes: list[Doc], *, pins: list[Doc] | None = None,
          warnings: list[str] | None = None) -> Doc:
    """Run ``changes`` on ``project`` as one transaction (one undo step).

    Returns ``{"ok": True, "applied": n, "created": {index: id}}``; raises ChangeError (and
    changes nothing) if any change is refused. ``pins``: given a list, each change is added to it as
    it was resolved here (``_pinned``). ``warnings``: likewise for what looks wrong after the batch (also the result's
    ``warnings``: only what the batch made wrong).
    """
    if not isinstance(changes, list) or not all(isinstance(c, dict) for c in changes):
        raise ChangeError(0, "?", "changes must be a list of objects like {\"op\": ..., ...}.")
    created: dict[int, str | int] = {}
    lights: dict[str, set[int]] = {}  # room -> indexes of the lights this batch added (they sit at the end)
    watched = _watched(project, changes)
    was = _warnings(project, watched)
    project.take_notices()
    # (#391: its files, whatever the current folder; a prefab's values are this project's too)
    with project.transaction(), ops.in_project(project.root), using_content_roots(project_content_roots(project.root)):
        for index, change in enumerate(changes):
            made = _apply_one(project, index, change, created, pins, lights)
            if made is not None:
                created[index] = made
    result: Doc = {"ok": True, "applied": len(changes), "created": created}
    new = [w for w in _warnings(project, watched) if w not in was] + project.take_notices()  # (and what an operation said it did)
    if new:  # (an item that isn't there, one that can't be carried in the number asked: said, never refused)
        result["warnings"] = new
        if warnings is not None:
            warnings.extend(new)
    return result


def _warnings(project: Project, rooms: list[str] | None) -> list[str]:
    try:
        return project.item_warnings(rooms) + project.quest_warnings()
    except (OSError, ValueError):  # (a room that can't be read is for the batch's own refusal to say, not a warning's)
        return []


def _watched(project: Project, changes: list[Doc]) -> list[str] | None:
    """The rooms whose use of items an answer says something about: every room when the batch changes an item, else the
    rooms it names (None: all of them)."""
    if any(str(c.get("op") or c.get("type") or "") in ITEM_OPS for c in changes):
        return None
    known = {key for key, _label, _path in project.rooms()}
    return sorted({str(c.get("room") or project.current) for c in changes} & known)


def _apply_one(project: Project, index: int, change: Doc, created: dict[int, str | int],
               pins: list[Doc] | None = None, lights: dict[str, set[int]] | None = None) -> str | int | None:
    name = str(change.get("op") or change.get("type") or "")  # "type": how older Mesh tools spell it
    func = operations().get(name)
    if func is None and name in NOT_EDITS:
        raise ChangeError(index, name, f"'{name}' only reads the room, it is not an edit, so it can't be applied. "
                                       "Read it with read_project, or use the matching set_ operation to change it.")
    if func is None:
        raise ChangeError(index, name or "?", f"there is no operation '{name}'. describe() lists them.")
    args = {k: _deref(v, created, index, name) for k, v in change.items() if k not in ("op", "type", "room")}
    try:
        if name in ROOM_DATA_OPS:  # (a room's answer and the quests file in one step: the room is named like any other change's)
            room = str(change.get("room") or project.current)
            if room not in {key for key, _label, _path in project.rooms()}:
                raise ChangeError(index, name, f"there is no room '{room}'. Rooms: {', '.join(k for k, _, _ in project.rooms())}.")
            if "entity_id" in args:
                args["entity_id"] = _resolve_entity(project.scene(room), args["entity_id"], index, name)
            args["room"] = room
            if pins is not None:
                pins.append(_pinned(change, room, args))
            return _call_project_op(project, func, args, index, name)
        if name in _PROJECT_OPS:
            if pins is not None:
                pins.append(copy.deepcopy(change))
            return _call_project_op(project, func, args, index, name)
        room = str(change.get("room") or project.current)
        if room not in {key for key, _label, _path in project.rooms()}:
            raise ChangeError(index, name, f"there is no room '{room}'. Rooms: {', '.join(k for k, _, _ in project.rooms())}.")
        scene = project.scene(room)
        bound = _bind(func, args, scene, room, project, index, name)
        at = bound.get("index")
        if lights is not None and name == "remove_light" and isinstance(at, int) and not isinstance(at, bool):
            hit = sorted(i for i in lights.get(room, ()) if i >= at)  # (A-07b: it would move or drop a light an '@N' names)
            if hit:
                raise ChangeError(index, name, f"removing light {bound['index']} in room '{room}' would shift or remove "
                                  f"light(s) {hit} that this batch added earlier (an '@N' may name them). Remove it in "
                                  "a separate request, or before the add_light.")
        if pins is not None:
            pins.append(_pinned(change, room, bound))
        with ops.in_room(room, project.shared_players(room)):  # (#462 R3: what it makes avoids ids theirs had)
            result = func(**bound)
        new_scene, made = (result if isinstance(result, tuple) else (result, None))
        project.edit_scene(lambda _s: new_scene, room)
        if lights is not None and name in ("add_light", "duplicate_light") and isinstance(made, int):
            lights.setdefault(room, set()).add(made)  # (both append, so no other op moves a light's index)
        return made if isinstance(made, (str, int)) else None
    except ops.OpError as err:
        raise ChangeError(index, name, str(err)) from err
    except SchemaValidationError as err:  # (a damaged prefab file: said, not raised)
        raise ChangeError(index, name, f"assets/prefabs.json can't be read, so no object of a prefab can be changed: {err}") from err
    except (TypeError, ValueError) as err:
        if isinstance(err, ChangeError):
            raise
        raise ChangeError(index, name, str(err)) from err


def _pinned(change: Doc, room: str, bound: Doc) -> Doc:
    """``change`` as it was resolved (#462 S1): its room, and an object named (not an id) as the id it named then.
    A proposal keeps its changes this way, so accepting it later writes where its preview did: not in whatever room
    is open by then, nor on another object that took the name since. Objects the batch itself makes ("@0") stay so."""
    pin = copy.deepcopy(change)
    pin["room"] = room
    for key in ("entity_id", "entity"):
        given = change.get(key)
        if isinstance(given, str) and not given.startswith("@") and key in bound:
            pin[key] = bound[key]["id"] if isinstance(bound[key], dict) else bound[key]
    return pin


def _call_project_op(project: Project, func: Callable[..., Any], args: Doc, index: int, name: str) -> str | None:
    params = inspect.signature(func).parameters
    unknown = sorted(set(args) - set(params))
    if unknown:
        raise ChangeError(index, name, f"unknown setting(s) {', '.join(unknown)}; it takes {', '.join(p for p in params if p != 'self')}.")
    args = {k: tuple(v) if isinstance(v, list) and k.startswith("at_") else v for k, v in args.items()}
    rooms = [key for key, _label, _path in project.rooms()]
    setting = {"set_start_room": "key", "share_player": "source"}.get(name)  # a room key: name the setting if wrong
    if setting in args and (args[setting] is not None or setting == "key") and args[setting] not in rooms:
        raise ChangeError(index, name, f"setting '{setting}': there is no room {args[setting]!r}. "
                                       f"Rooms: {', '.join(rooms)}.")
    players = project.own_players()
    if name == "share_player" and args.get("source") is not None and players and args["source"] not in players:
        raise ChangeError(index, name, f"setting 'source': room {args['source']!r} has no player of its own to share "
                                       f"(rooms that do: {', '.join(players)}).")
    result = func(project, **args)
    return result if isinstance(result, str) else None


def _bind(func: Callable[..., Any], args: Doc, scene: Doc, room: str, project: Project, index: int, name: str) -> Doc:
    params = inspect.signature(func).parameters
    unknown = sorted(set(args) - set(params) - _IMPLICIT)
    if unknown:
        takes = [p for p in params if p not in _IMPLICIT]
        raise ChangeError(index, name, f"unknown setting(s) {', '.join(unknown)}; it takes {', '.join(takes)}.")
    bound: Doc = {"scene": scene}
    if "scene_key" in params:
        bound["scene_key"] = room
    for key, value in args.items():
        if key == "entity_id":
            value = _resolve_entity(scene, value, index, name)
        elif key == "prefab":
            value = _resolve_prefab(project, value, index, name)
        elif key == "entity" and isinstance(value, str):
            value = ops.find_entity(scene, _resolve_entity(scene, value, index, name))
        elif key == "cells" and isinstance(value, list):
            value = [tuple(cell) for cell in value]
        elif key == "anchor" and isinstance(value, list):
            value = tuple(value)
        elif key == "model" and isinstance(value, str):  # an HD-2D structure's .glb: it must exist and be usable
            from engine.hd2d.catalog import CatalogError, find  # noqa: PLC0415
            from engine.hd2d.glb import model_problem  # noqa: PLC0415

            try:
                listed = find(project.root, value) if not value.lower().endswith(".glb") else None
            except CatalogError:
                listed = None
            value = listed.model if listed is not None else value  # a catalogue id names its file
            problem = model_problem(project.root, value)
            if problem:
                raise ChangeError(index, name, problem)
        elif key == "image" and name == "set_hd2d_backdrop" and value is not None:  # a picture in the project
            problem = _picture_problem(project.root, value)
            if problem:
                raise ChangeError(index, name, problem)
        bound[key] = value
    for p in params.values():  # a ``**fields`` setting is given as one object, {"fields": {"scale": 1.2}}
        if p.kind is inspect.Parameter.VAR_KEYWORD and p.name in bound:
            extra = bound.pop(p.name)
            if not isinstance(extra, dict) or set(extra) & set(bound):
                raise ChangeError(index, name, f"'{p.name}' must be an object of settings, e.g. {{\"scale\": 1.2}}.")
            bound.update(extra)
    if name == "rename_entity" and "used_by" in params:  # (what uses the old name keeps it: ``Project.rename_users``)
        bound["used_by"] = project.rename_users(scene, bound["entity_id"], bound.get("name", "")) if "entity_id" in bound else ()
    if name == "paste_entity" and "listened" in params:
        bound["listened"] = project.listened_answers()
        bound["held"] = project.game_names()
    if name == "set_behaviour_param" and isinstance(bound.get("value"), str):  # (a name somebody is found by: the game's)
        bound["value"] = project.found_by(str(bound.get("param")), bound["value"])
    if name == "set_behaviour_params" and isinstance(bound.get("params"), dict):
        bound["params"] = {k: project.found_by(str(k), v) for k, v in bound["params"].items()}
    missing = [p.name for p in params.values() if p.kind is not inspect.Parameter.VAR_KEYWORD
               and p.default is inspect.Parameter.empty and p.name not in bound and p.name not in _IMPLICIT]
    if missing:
        raise ChangeError(index, name, f"missing setting(s): {', '.join(missing)}.")
    return bound


def _picture_problem(root: Any, image: Any) -> str | None:
    """Why ``image`` can't be a room's backdrop, or None: a project-relative path inside the project (links followed),
    naming a picture that can be read."""
    from PIL import Image  # noqa: PLC0415

    from engine.hd2d.glb import contained  # noqa: PLC0415
    from engine.hd2d.settings import Hd2dSettingsError, asset_path  # noqa: PLC0415

    try:
        rel = asset_path(image, "The backdrop image")
    except Hd2dSettingsError as err:
        return str(err)
    if not contained(root, rel):
        return f"The image '{image}' lies outside the project (a link out of it); copy the file into the project."
    path = Path(root) / rel
    if not path.is_file():
        return f"There is no image '{image}' in the project."
    try:
        with Image.open(path) as img:
            img.verify()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError) as err:  # (PIL's broken-file errors)
        return f"The image '{image}' can't be read as a picture ({err})."
    return None


def _deref(value: Any, created: dict[int, str | int], index: int, name: str) -> Any:
    if isinstance(value, str) and value.startswith("@") and value[1:].isdigit():
        ref = int(value[1:])
        if ref not in created:
            raise ChangeError(index, name, f"{value} refers to change {ref}, which made no object (or comes later).")
        return created[ref]
    if isinstance(value, list):
        return [_deref(v, created, index, name) for v in value]
    if isinstance(value, dict):
        return {k: _deref(v, created, index, name) for k, v in value.items()}
    return value


def _resolve_entity(scene: Doc, value: Any, index: int, name: str) -> str:
    try:
        return ops.entity_ref(scene, value)
    except ops.OpError as exc:
        raise ChangeError(index, name, str(exc)) from None


def models(project: Project) -> list[Doc]:
    """The project's Blender models, as AI tools read them (``read_project``'s ``models``): catalogue id, file,
    name, category, default turn and scale, collision, floors, licence, and whether the file is missing."""
    from engine.hd2d.catalog import CatalogError, assets  # noqa: PLC0415

    try:
        return [asset.as_dict() for asset in assets(project.root)]
    except CatalogError as err:
        return [{"error": str(err)}]


def items(project: Project) -> list[Doc]:
    """The project's items as AI tools read them (``read_project``'s ``items``): id, name, what it is for and the amount
    that goes with it, where it is worn, how many can be carried, description and picture. The file's own entries are in
    ``data``. (Items packs bring are not listed: the game doesn't read them.) An items file that can't be read lists none:
    ``items_error`` says why."""
    spec = project_data.DATA_FILES[project_data.ITEMS]
    try:
        mine = project_data.entries(project.data_document(project_data.ITEMS), spec)
    except ops.OpError:
        mine = []
    return [ops.item_view(e) for e in mine]


def items_error(project: Project) -> str | None:
    """Why the project has no items to list when its items file can't be read (None: it can, or there is none)."""
    try:
        project.data_document(project_data.ITEMS)
    except ops.OpError as err:
        return str(err)
    return None


def quests(project: Project) -> list[Doc]:
    """The project's quests as AI tools read them (``read_project``'s ``quests``): id, title, description, how it starts, its
    steps (as ``set_quest`` takes them back), gold, experience and flags at the end, and ``answers``: every answer linked to it,
    where it is (what ``link_answer`` takes) and what it does (``starts``, or finishes ``step``); then those packs bring, which carry
    ``pack`` and ``readonly`` (they can't be changed). A quests file that can't be read lists none of the project's own:
    ``quests_error`` says why."""
    spec = project_data.DATA_FILES[project_data.QUESTS]
    try:
        own = project_data.members(project.data_document(project_data.QUESTS), spec)
        given = project.conversation_answers() if any(ops.linked_answers(e) for _q, _key, e in own) else []
        mine = [{**ops.quest_view(q, e), "answers": [{"step": step, "starts": starts, **{k: a[k] for k in (
            "room", "entity_id", "who", "node_id", "index", "text")}} for step, starts, cid in ops.linked_answers(e) for a in given if a["id"] == cid]}
                for q, _key, e in own]
    except ops.OpError:
        mine = []
    theirs = [ops.quest_view(q, e, pack) for pack, doc in project.pack_quests()
              for q, _key, e in project_data.members(doc, spec)]
    return mine + theirs


def quests_error(project: Project) -> str | None:
    """Why the project has no quests to list when its quests file can't be read (None: it can, or there is none)."""
    try:
        project.data_document(project_data.QUESTS)
    except ops.OpError as err:
        return str(err)
    return None


def templates(project: Project) -> list[Doc]:
    """The project's templates as AI tools read them (``read_project``'s ``templates``): id, name, tags, the settings of the
    object, and how many objects are made from it (``copies``: placed from it, with a note; ``tied``: following it live;
    ``rooms``: in how many rooms); then those packs bring, which carry ``pack`` and ``readonly``. The shared player isn't
    one. A file that can't be read lists none of the project's own: ``templates_error`` says why."""
    spec = project_data.DATA_FILES[project_data.PREFABS]
    try:
        mine = [(i, e) for i, _k, e in project_data.members(project.data_document(project_data.PREFABS), spec)
                if i != ops.PLAYER_PREFAB]
    except ops.OpError:
        mine = []
    counts: dict[str, Doc] = {}
    for use in project.template_uses():
        held = counts.setdefault(use["template"], {"copies": 0, "tied": 0, "rooms": set()})
        held["copies" if use["kind"] == "copy" else "tied"] += 1
        held["rooms"].add(use["room"])

    def view(tid: str, entry: Doc, pack: str | None = None) -> Doc:
        seen = counts.get(tid) or {"copies": 0, "tied": 0, "rooms": set()}
        return {**ops.template_view(tid, entry, pack),
                "uses": {"copies": seen["copies"], "tied": seen["tied"], "rooms": len(seen["rooms"])}}

    return [view(i, e) for i, e in mine] + [view(e["id"], e, pack) for pack, e in project.pack_template_entries()]


def templates_error(project: Project) -> str | None:
    """Why the project has no templates to list when its prefab file can't be read (None: it can, or there is none)."""
    try:
        project.data_document(project_data.PREFABS)
    except ops.OpError as err:
        return str(err)
    return None


def prefabs(project: Project) -> list[Doc]:
    """The templates a new object can be made from, as Studio has them now (a change not saved yet counts)."""
    try:
        data = project_data.entries(project.data_document(project_data.PREFABS), project_data.DATA_FILES[project_data.PREFABS])
    except ops.OpError:
        try:
            data = json.loads((project.root / "assets" / "prefabs.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    return [p for p in data if isinstance(p, dict) and isinstance(p.get("entity"), dict) and p.get("id")]


def _resolve_prefab(project: Project, value: Any, index: int, name: str) -> Doc:
    if isinstance(value, dict):
        return value
    text = str(value or "").strip()
    for prefab in prefabs(project):
        if text in (prefab["id"], prefab.get("display_name")):
            return prefab
    known = ", ".join(p["id"] for p in prefabs(project)) or "none"
    raise ChangeError(index, name, f"there is no object type '{text}'. This project has: {known}.")


def dry_run(project: Project, changes: list[Doc], *, base: Doc | None = None,
            pins: list[Doc] | None = None, warnings: list[str] | None = None) -> tuple[Doc, Doc]:
    """``(before, after)`` documents for ``changes`` tried on a copy (``base``: start from these; ``pins``,
    ``warnings``: as ``apply``)."""
    trial = project.clone()
    if base is not None:
        trial.load_documents(base)
    before = copy.deepcopy(trial.all_documents())
    apply(trial, changes, pins=pins, warnings=warnings)
    return before, copy.deepcopy(trial.all_documents())


# --------------------------------------------------------------------------------------- diff
def changes_between(before: Doc, after: Doc) -> dict[tuple[Any, ...], tuple[Any, Any]]:
    """Every leaf that differs: ``{path: (old, new)}``. Lists of objects with ids (entities,
    tile layers) are matched by id, and tile lists cell by cell, so separate edits stay separate."""
    out: dict[tuple[Any, ...], tuple[Any, Any]] = {}
    _diff(before, after, (), out)
    return out


_MISSING = object()


def _diff(a: Any, b: Any, path: tuple[Any, ...], out: dict[tuple[Any, ...], tuple[Any, Any]]) -> None:
    if a is _MISSING or b is _MISSING:
        out[path] = (None if a is _MISSING else a, None if b is _MISSING else b)
        return
    if isinstance(a, dict) and isinstance(b, dict):
        for key in list(a) + [k for k in b if k not in a]:
            _diff(a.get(key, _MISSING), b.get(key, _MISSING), path + (key,), out)
        return
    if isinstance(a, list) and isinstance(b, list):
        data_list = path[:1] == ("data",) and len(path) == 3  # (a data file's entries: by id, also none yet; one with no id
        if data_list or (_keyed(a) and _keyed(b)):  # is not Mesh's to change, so two edits of other entries never clash)
            ka = {x["id"]: x for x in a if not data_list or (isinstance(x, dict) and isinstance(x.get("id"), str))}
            kb = {x["id"]: x for x in b if not data_list or (isinstance(x, dict) and isinstance(x.get("id"), str))}
            for key in list(ka) + [k for k in kb if k not in ka]:
                _diff(ka.get(key, _MISSING), kb.get(key, _MISSING), path + (f"#{key}",), out)
            return
        if len(a) == len(b) and all(not isinstance(x, (dict, list)) for x in a + b):
            for i, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    out[path + (i,)] = (x, y)
            return
    if a != b:
        out[path] = (a, b)


def _keyed(items: list[Any]) -> bool:
    return bool(items) and all(isinstance(x, dict) and isinstance(x.get("id"), str) for x in items) \
        and len({x["id"] for x in items}) == len(items)


def conflicts(ours: dict[tuple[Any, ...], tuple[Any, Any]], theirs: dict[tuple[Any, ...], tuple[Any, Any]]) -> list[Doc]:
    """Places both sides changed differently (a path, or one inside the other). Equal results agree."""
    found = []
    for p, (_old, mine) in ours.items():
        for q, (_old2, other) in theirs.items():
            if p == q:
                if mine != other:
                    found.append({"path": _path_text(p), "what": _conflict_words(p), "studio": mine, "ai": other})
            elif p[: len(q)] == q or q[: len(p)] == p:
                deeper = p if len(p) > len(q) else q
                found.append({"path": _path_text(deeper), "what": _conflict_words(deeper), "studio": mine, "ai": other})
    return found


def overwrites(ours: dict[tuple[Any, ...], tuple[Any, Any]], writes: dict[tuple[Any, ...], tuple[Any, Any]],
               base: Doc) -> list[Doc]:
    """Where applying a proposal now would write over what the person changed since the AI read the project (#462
    S1): each path the replay writes (``writes``: ``changes_between(now, replayed)``) that the person changed (``ours``:
    ``changes_between(base, now)``), the same path or one inside the other; with what the AI read there (``base``),
    what is there now and what it would write. Its write set, not its preview: an operation also writes values it
    was given that equal what the AI read (``move_entity(x=0, y=100)`` from (0, 0) writes x), which its preview
    doesn't show. Separate edits (paths only one side writes) aren't conflicts."""
    mine = set(ours)
    around = {q[:i] for q in ours for i in range(1, len(q) + 1)}  # the person's paths and every path holding one
    found = []
    for p, (now, new) in writes.items():
        if p in around or any(p[:i] in mine for i in range(1, len(p))):
            found.append({"path": _path_text(p), "what": _conflict_words(p), "base": _value_at(base, p),
                          "studio": now, "ai": new})
    return found


def _value_at(doc: Any, path: tuple[Any, ...]) -> Any:
    """The value at ``path`` (as ``changes_between`` spells it: "#id" for an object in a list with ids), or None."""
    for part in path:
        if isinstance(doc, dict):
            doc = doc.get(part)
        elif isinstance(doc, list) and isinstance(part, str) and part.startswith("#"):
            doc = next((x for x in doc if isinstance(x, dict) and x.get("id") == part[1:]), None)
        elif isinstance(doc, list) and isinstance(part, int) and 0 <= part < len(doc):
            doc = doc[part]
        else:
            return None
    return doc


def _conflict_words(path: tuple[Any, ...]) -> str:
    if len(path) >= 4 and path[0] == "data" and path[1] == project_data.ITEMS and str(path[3]).startswith("#"):
        return f"item {str(path[3]).lstrip('#')} {'/'.join(str(p) for p in path[4:]) or '(the whole item)'}"
    if len(path) >= 4 and path[0] == "data" and path[1] == project_data.PREFABS:
        return f"template {str(path[3]).lstrip('#')} {'/'.join(str(p) for p in path[4:]) or '(the whole template)'}"
    if len(path) >= 4 and path[0] == "data" and path[1] == project_data.QUESTS:
        return f"quest {str(path[3]).lstrip('#')} {'/'.join(str(p) for p in path[4:]) or '(the whole quest)'}"
    if len(path) >= 4 and path[0] == "rooms" and path[2] == "entities":
        return f"{path[1]}: object {str(path[3]).lstrip('#')} {_friendly(path[4:]) if len(path) > 4 else '(the whole object)'}"
    return _path_text(path)


def _path_text(path: tuple[Any, ...]) -> str:
    return "/".join(str(part) for part in path)


# --------------------------------------------------------------------------------------- summary
def summarize(before: Doc, after: Doc, root: Path | None = None) -> list[str]:
    """Plain-language lines for what changed between two whole-project views, room by room, then the shared player
    (what it is and says is the view's ``player``, not in any room). ``root``: the project's folder, whose files
    (structures' models) the lines read (#391), whatever the current folder."""
    if root is not None:
        with ops.in_project(root):
            return summarize(before, after)
    world_b, world_a = before.get("world") or {}, after.get("world") or {}
    rooms_b, rooms_a = before.get("rooms") or {}, after.get("rooms") or {}
    template_lines, explained = ops.template_summary(
        (before.get("data") or {}).get(project_data.PREFABS) or {}, (after.get("data") or {}).get(project_data.PREFABS) or {},
        rooms_b, rooms_a, {k: (v or {}).get("label") or k for k, v in (world_a.get("scenes") or {}).items()})
    lines: list[str] = template_lines  # (the totals and the objects that keep their own value come first)
    for key in rooms_a:
        if key not in rooms_b:
            label = ((world_a.get("scenes") or {}).get(key) or {}).get("label") or key
            lines.append(f"New room: {label}")
    for key, room in rooms_a.items():
        label = ((world_a.get("scenes") or {}).get(key) or {}).get("label") or key
        old = rooms_b.get(key) or {"entities": []}
        olds = {e.get("id"): e for e in ops.entities(old)}
        news = {e.get("id"): e for e in ops.entities(room)}
        for eid, entity in news.items():
            if (key, eid) in explained:
                continue  # (a template's lines above say all of what changed in this object, with whole values)
            name = entity.get("name") or eid
            if eid in olds and ops.water_of(olds[eid]) is not None and ops.water_of(entity) is None:
                lines.append(f"{label}: '{name}' stops being water")  # Milestone 19A: not its raw settings
                continue
            if eid not in olds:
                water = ops.water_of(entity)
                what = (f"{water['preset'].replace('_', ' ')} water {water['width']:g} x {water['height']:g}" if water
                        else entity.get("prefab_id") or ("a picture" if entity.get("sprite") else "no picture"))
                lines.append(f"{label}: adds '{name}' ({what}) at {entity.get('x', 0):g}, {entity.get('y', 0):g}")
                continue
            removed: list[str] = []
            changed: list[str] = []
            added: list[str] = []  # (the settings of a block that is new: only these are ever shortened)
            for path, (was, now) in changes_between(olds[eid], entity).items():
                if isinstance(now, dict) and now and was is None:  # (a whole new block: each setting in it, not the block cut short)
                    for sub, leaf in _leaves(now, path):
                        added.append(f"{label}: '{name}' {_friendly(sub)}: (none) -> {_short(leaf)}")
                    continue
                line = f"{label}: '{name}' {_friendly(path)}: {_short(was)} -> {_short(now)}"
                (removed if now is None else changed).append(line)  # (what is taken away first, then every other change)
            lines += removed + changed + added[:12]
            if len(added) > 12:
                lines.append(f"{label}: '{name}': and {len(added) - 12} more settings in what was added")
        for eid, entity in olds.items():
            if eid not in news:
                lines.append(f"{label}: removes '{entity.get('name') or eid}'")
        tiles = [p for p in changes_between(old.get("tilemap") or {}, room.get("tilemap") or {}) if "tiles" in p]
        if tiles:
            lines.append(f"{label}: repaints {len(tiles)} tile(s)")
        lines += _structure_lines(label, ops.structures(old), ops.structures(room))
        lines += _river_lines(label, ops.rivers(old), ops.rivers(room))
        lines += _weather_lines(label, old.get("settings") or {}, room.get("settings") or {})
        lines += _terrain_lines(label, old, room)
        lines += _scatter_lines(label, old, room)
        lines += _motion_lines(label, old.get("settings") or {}, room.get("settings") or {})
        lines += _dof_lines(label, old.get("settings") or {}, room.get("settings") or {})
        lines += _post_lines(label, old.get("settings") or {}, room.get("settings") or {})
        lines += _haze_lines(label, old.get("settings") or {}, room.get("settings") or {})
        lines += _bloom_lines(label, old.get("settings") or {}, room.get("settings") or {})
        lines += _backdrop_lines(label, old.get("settings") or {}, room.get("settings") or {})
    if world_b.get("start_scene") != world_a.get("start_scene") and world_b:
        lines.append(f"Start room: {world_b.get('start_scene')} -> {world_a.get('start_scene')}")
    if before.get("player") is None and isinstance(after.get("player"), dict):
        lines.append("Every room now shares one player (set once for the game; each room keeps where it starts)")
    player_b, player_a = before.get("player"), after.get("player")
    if isinstance(player_b, dict) and isinstance(player_a, dict):  # (as an object's changes read, a room's above)
        lines += [f"The player (every room): {_friendly(path)}: {_short(was)} -> {_short(now)}"
                  for path, (was, now) in changes_between(player_b, player_a).items()]
    lines += _errand_lines(before, after)
    return lines + _item_lines(before.get("data") or {}, after.get("data") or {}) + _quest_lines(
        before.get("data") or {}, after.get("data") or {})


_ITEM_WORDS = {"max_stack": "carry", "icon": "picture", "stackable": "stacks"}


def _item_lines(before: Doc, after: Doc) -> list[str]:
    """The items file's changes in words: "New item: Wolf Pelt", what changed in one, "Removed item: ..."."""
    spec = project_data.DATA_FILES[project_data.ITEMS]
    old = {e["id"]: e for e in project_data.entries(before.get(project_data.ITEMS), spec)}
    new = {e["id"]: e for e in project_data.entries(after.get(project_data.ITEMS), spec)}
    lines = [f"New item: {e.get('name') or i}" for i, e in new.items() if i not in old]
    for i, e in new.items():
        if i in old and old[i] != e:
            what = [f"{_ITEM_WORDS.get(k, k)} {_short(old[i].get(k))} -> {_short(e.get(k))}"
                    for k in [*e, *(k for k in old[i] if k not in e)] if old[i].get(k) != e.get(k)
                    and not (k == "stackable" and old[i].get("max_stack") != e.get("max_stack"))]  # (carry says it)
            lines.append(f"Changed item: {e.get('name') or i} ({'; '.join(what)})")
    return lines + [f"Removed item: {e.get('name') or i}" for i, e in old.items() if i not in new]


_QUEST_WORDS = {"auto_start": "starts as the game starts", "stages": "steps", "set_flags": "flags at the end",
                "start_flags": "flags at the start"}


def _quest_lines(before: Doc, after: Doc) -> list[str]:
    """The quests file's changes in words: "Removed quest: ...", what changed in one, "New quest: ...". What is taken away
    comes first, in each, and nothing that changed is left out."""
    spec = project_data.DATA_FILES[project_data.QUESTS]
    old = {e["id"]: e for e in project_data.entries(before.get(project_data.QUESTS), spec)}
    new = {e["id"]: e for e in project_data.entries(after.get(project_data.QUESTS), spec)}
    lines = [f"Removed quest: {e.get('title') or i}" for i, e in old.items() if i not in new]
    for i, e in new.items():
        if i in old and old[i] != e:
            lines.append(f"Changed quest: {e.get('title') or i} ({'; '.join(_quest_changes(old[i], e)) or 'empty fields taken away'})")
    for i, e in new.items():
        if i not in old:
            title = e.get("title") or i
            lines += [f"New quest: {title}", *(f"'{title}': {what}" for what in _quest_made(e))]
    return lines


def _errand_lines(before: Doc, after: Doc) -> list[str]:
    """A new quest that is an errand (``engine.project_errands``), or one whose terms changed: who asks for what and gives what."""
    def told(view: Doc) -> dict[str, str]:
        data = view.get("data") or {}
        items = project_data.entries(data.get(project_data.ITEMS), project_data.DATA_FILES[project_data.ITEMS])
        return {e.quest: e.words(items) for e in project_errands.errands_in(view.get("rooms") or {}, data.get(project_data.QUESTS) or {})}

    had = told(before)
    return [f"'{quest}': {words}" for quest, words in told(after).items() if had.get(quest) != words]


def _quest_made(quest: Doc) -> list[str]:
    """What a new quest holds, each as a few words: how it starts, its steps and what finishes them, its pay, anything else."""
    out = [f"starts {ops.STARTS[ops.start_of(quest)]}"]
    stages, reward = quest.get("stages"), quest.get("reward")
    for n, step in enumerate(stages if isinstance(stages, list) else [], 1):
        if not isinstance(step, dict):
            out.append(f"step {n}: {_short(step, 120)}")
            continue
        kind, value = ops.done_of(step)
        done = {"answer": f"done by the answer '{value}'", "defeated": f"done when {value} is defeated",
                "flags": f"done when {', '.join(value or [])} {'are' if len(value or []) > 1 else 'is'} set" if kind == "flags" else "",
                "none": "nothing finishes it yet"}.get(kind, "")
        told = {"id", "title", "text", *(["complete_on", "requirements"] if done else [])}
        rest = [f"{key} {_short(value, 120)}" for key, value in step.items() if key not in told]
        text = _short(step["text"], 120) if step.get("text") else ""
        out.append(f"step {n} '{step.get('title') or step.get('id')}': " + "; ".join(part for part in (text, done, *rest) if part))
    said = {"id", "title", "auto_start", *(["stages"] if isinstance(stages, list) else []), *(["reward"] if isinstance(reward, dict) else [])}
    more = [(key, value) for key, value in quest.items() if key not in said] + (list(reward.items()) if isinstance(reward, dict) else [])
    return out + [f"{_QUEST_WORDS.get(key, key)} {_short(value, 120)}" for key, value in more]


def _quest_changes(old: Doc, new: Doc) -> list[str]:
    """What differs between two versions of one quest, each as a few words: what is taken away, then what changes, then
    what is added (steps one by one, the reward by its parts)."""
    removed: list[str] = []
    changed: list[str] = []
    added: list[str] = []

    def note(what: str, was: Any, now: Any) -> None:
        line = f"{what} {_short(was, 120)} -> {_short(now, 120)}"  # (long enough to name an answer's id whole)
        (removed if now is None else added if was is None else changed).append(line)

    for key in [*new, *(k for k in old if k not in new)]:
        was, now = old.get(key), new.get(key)
        if was == now:
            continue
        if key == "stages" and isinstance(was, list) and isinstance(now, list) and _keyed(was) and _keyed(now):
            before, after = {s["id"]: s for s in was}, {s["id"]: s for s in now}
            removed += [f"removes step '{s.get('title') or i}'" for i, s in before.items() if i not in after]
            for i, s in after.items():
                if i not in before:
                    added.append(f"adds step '{s.get('title') or i}'")
                else:
                    for field in [*s, *(k for k in before[i] if k not in s)]:
                        if before[i].get(field) != s.get(field):
                            note(f"step '{s.get('title') or i}' {field}", before[i].get(field), s.get(field))
            if [s["id"] for s in was if s["id"] in after] != [s["id"] for s in now if s["id"] in before]:
                changed.append("the steps are in a new order")
        elif key == "stages" and isinstance(was, list) and isinstance(now, list):  # (steps with no id of their own: by title)
            titles = lambda steps: [str(s.get("title") or "a step") if isinstance(s, dict) else "?" for s in steps]  # noqa: E731
            gone = [t for t in titles(was) if t not in titles(now)]
            removed += [f"removes step '{t}'" for t in gone]
            added += [f"adds step '{t}'" for t in titles(now) if t not in titles(was)]
            if not gone and titles(was) == titles(now):
                changed.append("a step changed")
        elif key == "reward" and isinstance(was or {}, dict) and isinstance(now or {}, dict):
            for part in [*(now or {}), *(k for k in (was or {}) if k not in (now or {}))]:
                if (was or {}).get(part) != (now or {}).get(part):
                    note(_QUEST_WORDS.get(part, part), (was or {}).get(part), (now or {}).get(part))
        else:
            note(_QUEST_WORDS.get(key, key), was, now)
    return removed + changed + added


def _structure_lines(label: str, before: list[Doc], after: list[Doc]) -> list[str]:
    """HD-2D structures (``settings.hd2d.structures``) in words, metres and degrees (32 px = 1 m)."""
    def metres(value: Any) -> str:  # (a wrong value a room is loaded without: as it is written)
        return f"{value / 32:.1f} m" if isinstance(value, (int, float)) else _short(value)

    def where(s: Doc) -> str:
        text = f"({metres(s.get('x', 0))}, {metres(s.get('y', 0))}"
        if s.get("elevation"):
            text += f", {metres(s['elevation'])} up"
        if s.get("rotation"):
            turn = s["rotation"]
            text += f", turned {f'{turn:g}' if isinstance(turn, (int, float)) else _short(turn)} degrees"
        return text + ")"

    olds = {str(s.get("id")): s for s in before if isinstance(s, dict)}
    news = {str(s.get("id")): s for s in after if isinstance(s, dict)}
    lines = [f"{label}: places structure '{sid}' ({s.get('model')}) at {where(s)}"
             + (f"; it {_move_words(s['move'])}" if s.get("move") else "") for sid, s in news.items() if sid not in olds]
    lines += [f"{label}: moves structure '{sid}' {where(olds[sid])} -> {where(s)}" for sid, s in news.items()
              if sid in olds and {k: v for k, v in olds[sid].items() if k != "move"} != {k: v for k, v in s.items() if k != "move"}]
    lines += [f"{label}: structure '{sid}' {_move_words(s['move']) if s.get('move') else 'no longer moves'}"
              for sid, s in news.items() if sid in olds and olds[sid].get("move") != s.get("move")]
    lines += [f"{label}: removes structure '{sid}'" for sid in olds if sid not in news]
    return lines


def _move_words(move: Any) -> str:
    """A structure's ``move`` in words: "rises 3 m in 2 s when gate_open is set" (metres, as it is written)."""
    if not isinstance(move, dict) or not isinstance(move.get("to"), dict):
        return f"moves (unreadable: {_short(move)})"
    to = {k: v for k, v in move["to"].items() if isinstance(v, (int, float)) and not isinstance(v, bool) and v}
    up = to.pop("up", 0)
    sideways = [f"{k} {v:+g} m" for k, v in to.items()]
    what = ([f"{'rises' if up > 0 else 'sinks'} {abs(up):g} m"] if up else []) + ([f"moves {', '.join(sideways)}"] if sideways else [])
    seconds = move.get("seconds", 1.0)
    when: Doc = move["when"] if isinstance(move.get("when"), dict) else {}
    flags = [f"{f} is set" for f in when.get("require_flags") or () if isinstance(f, str)] + \
        [f"{f} is clear" for f in when.get("forbid_flags") or () if isinstance(f, str)]
    until = " when " + " and ".join(flags) if flags else " always (it stands there from the start)"
    return (", ".join(what) or "goes nowhere") + (f" in {seconds:g} s" if isinstance(seconds, (int, float)) else "") \
        + (until if isinstance(move.get("when"), dict) else " when the game calls it")


def _river_lines(label: str, before: list[Doc], after: list[Doc]) -> list[str]:
    """Rivers (``settings.hd2d.rivers``, #461) in words: what was added, changed or removed."""
    olds = {str(r.get("id")): r for r in before}
    news = {str(r.get("id")): r for r in after}
    lines = [f"{label}: adds river '{rid}' ({len(r['points']) if isinstance(r.get('points'), list) else 0} points, flowing {_g(r.get('flow', 1.0))} m/s"
             f"{'; ' + _fall_words(r) if _rows(r.get('falls')) else ''})" for rid, r in news.items() if rid not in olds]
    for rid, r in news.items():
        if rid in olds and olds[rid] != r:
            what = sorted(k for k in olds[rid].keys() | r.keys() if olds[rid].get(k) != r.get(k))
            what = [(_fall_words(r) if _rows(r.get("falls")) else "no waterfalls now") if k == "falls" else k for k in what]
            lines.append(f"{label}: changes river '{rid}' ({', '.join(what)})")
    lines += [f"{label}: removes river '{rid}'" for rid in olds if rid not in news]
    return lines


def _fall_words(river: Doc) -> str:
    """A river's waterfalls (M17-W1) in words, its points counted from 1 as Studio shows them."""
    falls = [f for f in _rows(river.get("falls")) if isinstance(f, dict) and isinstance(f.get("from"), int)]
    return "waterfall" + ("s" if len(falls) > 1 else "") + " " + ", ".join(
        f"from point {f['from'] + 1} to {f['from'] + 2}" + (f" (foam {_g(f['foam'])})" if "foam" in f else "")
        + (f" (spray {_g(f['spray'])})" if "spray" in f else "") for f in falls)


def _weather_words(effects: Any) -> str:
    """A room's ``settings.particles`` in words: "rain x3000 (wind 0.8 east m/s), leaves x400" (Milestone 18B)."""
    if not effects:
        return "none"
    if not isinstance(effects, list):
        return f"unreadable ({_short(effects)})"
    parts = []
    for e in effects:
        if not isinstance(e, dict):
            parts.append(f"unreadable ({_short(e)})")
            continue
        preset = e.get("preset", "?")
        text = ("leaves" if preset == "wind" else str(preset)) + (f" x{e['count']}" if "count" in e else "")
        wind = e.get("wind")
        if isinstance(wind, (list, tuple)) and len(wind) == 2 and all(isinstance(c, (int, float)) for c in wind):
            east, north = wind
            dirs = ([f"{abs(east):g} {'east' if east >= 0 else 'west'}"] if east else []) + (
                [f"{abs(north):g} {'north' if north >= 0 else 'south'}"] if north else [])
            text += f" (wind {', '.join(dirs)} m/s)" if dirs else " (no wind)"
        if e.get("enabled") is False:
            text += " (off)"
        gate = e.get("show_when")
        if isinstance(gate, dict):  # (a show_when: shown only while the flags allow)
            words = [f"{f} set" for f in gate.get("require_flags") or () if isinstance(f, str)] + \
                [f"{f} clear" for f in gate.get("forbid_flags") or () if isinstance(f, str)]
            text += f" (shown while {', '.join(words)})" if words else ""
        parts.append(text)
    return ", ".join(parts)


def _terrain_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """A room's sculpted ground changed, in words (Milestone 20A): how much of it, how far up and down, and what it
    left out of place ("'Elder' is 1.5 m above the ground"), not its stored heights; what was painted and the
    edges chosen (Milestone 20C)."""
    def terrain(scene: Doc) -> Any:
        hd2d = (scene.get("settings") or {}).get("hd2d") if isinstance(scene.get("settings"), dict) else None
        ground = hd2d.get("ground") if isinstance(hd2d, dict) else None
        return ground.get("terrain") if isinstance(ground, dict) else None

    if terrain(before) == terrain(after):
        return []
    from engine.hd2d.terrain import Terrain  # noqa: PLC0415

    try:
        old, new = (Terrain.from_ground(ops._parsed_ground(s)) for s in (before, after))
    except (ops.OpError, ValueError):
        return [f"{label}: the ground's sculpted heights change"]
    if len(old.heights) != len(new.heights):
        return [f"{label}: the ground's sculpted heights change"]
    lines = _paint_lines(label, old, new)
    deltas = [b - a for a, b in zip(old.heights, new.heights) if b != a]
    if not deltas:
        return lines
    area = len(deltas) * (old.cell / 32.0) ** 2
    up, down = max(0.0, max(deltas)) / 32.0, max(0.0, -min(deltas)) / 32.0
    moves = " and ".join(part for part in (f"raised up to {up:.2f} m" if up else "",
                                          f"lowered up to {down:.2f} m" if down else "") if part)
    low, high = new.range_z()
    lines.insert(0, f"{label}: ground sculpted over about {area:.0f} m²: {moves} (now {low:.2f} to {high:.2f} m)"
                 if not new.is_flat() else f"{label}: ground made flat again")
    lines += [f"{label}: left out of place (not moved): {words}" for words in ops.terrain_anchoring(after, before)]
    return lines


def _rows(entry: Any) -> list[Any]:
    return entry if isinstance(entry, list) else []


def _row(row: list[Any]) -> tuple[Any, ...]:
    return tuple(v if isinstance(v, (int, float, str, bool, type(None))) else _short(v) for v in row)  # (a hashable key)


def _g(value: Any) -> str:
    """A number as the summary writes it; anything else (a damaged room) as it is written."""
    return f"{value:g}" if isinstance(value, (int, float)) and not isinstance(value, bool) else _short(value)


def _scatter_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """A room's scattered decoration changed (Milestone 20D), in words: how many of what were added and removed, and
    what of it now stands where people need to pass."""
    from engine.hd2d.scatter import ASSETS  # noqa: PLC0415

    def scatter(scene: Doc) -> Doc:
        hd2d = (scene.get("settings") or {}).get("hd2d") if isinstance(scene.get("settings"), dict) else None
        raw = hd2d.get("scatter") if isinstance(hd2d, dict) else None
        return raw if isinstance(raw, dict) else {}

    old, new = scatter(before), scatter(after)
    if old == new:
        return []
    parts = []
    for name in sorted(set(old) | set(new)):
        was = {_row(r) for r in _rows(old.get(name)) if isinstance(r, list)}  # (an entry that is no list: empty)
        now = {_row(r) for r in _rows(new.get(name)) if isinstance(r, list)}
        label_ = ASSETS[name].name.lower() if name in ASSETS else name
        if now - was:
            parts.append(f"+{len(now - was)} {label_}")
        if was - now:
            parts.append(f"-{len(was - now)} {label_}")
    lines = [f"{label}: scatter {', '.join(parts)}"] if parts else []
    blocked, _out = ops.scatter_report(after)
    return lines + [f"{label}: in the way (not moved): {words}" for words in blocked]


def _motion_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """The room's wind and its decoration's motion changed (Milestone 20E), in words."""
    lines = []
    if before.get("wind") != after.get("wind"):
        wind = after.get("wind")
        lines.append(f"{label}: wind {'calm' if not isinstance(wind, dict) else _wind_words(wind)}")

    def motion(settings: Doc) -> Any:
        hd2d = settings.get("hd2d")
        return hd2d.get("motion") if isinstance(hd2d, dict) else None

    if motion(before) != motion(after):
        now = motion(after)
        if not isinstance(now, dict) or now.get("enabled") is False:
            lines.append(f"{label}: decoration animation off")
        else:
            words = ", ".join(f"{k} {now[k]:g}" for k in ("sway", "wind", "speed") if isinstance(now.get(k), (int, float)))
            per = sorted(now.get("assets") or {}) if isinstance(now.get("assets"), dict) else []
            lines.append(f"{label}: decoration animation on" + (f" ({words})" if words else "")
                         + (f"; own settings for {', '.join(per)}" if per else ""))
    return lines


def _post_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """The room's colour grade and vignette changed (M17-L4-2), in words."""
    def post(settings: Doc) -> Any:
        hd2d = settings.get("hd2d")
        return hd2d.get("post") if isinstance(hd2d, dict) else None

    if post(before) == post(after):
        return []
    now = post(after)
    if not isinstance(now, dict):
        return [f"{label}: picture treatment off"]
    words = ", ".join(f"{k} {now[k]:g}" for k in ("strength", "vignette")
                      if isinstance(now.get(k), (int, float)) and not isinstance(now.get(k), bool))
    return [f"{label}: picture treatment {str(now.get('preset')).replace('_', ' ')}" + (f" ({words})" if words else "")]


def _haze_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """The room's atmospheric depth changed (M17-L4-3), in words."""
    def haze(settings: Doc) -> Any:
        hd2d = settings.get("hd2d")
        return hd2d.get("haze") if isinstance(hd2d, dict) else None

    if haze(before) == haze(after):
        return []
    now = haze(after)
    if not isinstance(now, dict):
        return [f"{label}: haze off"]
    words = [f"{k} {now[k]:g}" + (" m" if k != "strength" else "") for k in ("strength", "start", "falloff")
             if isinstance(now.get(k), (int, float)) and not isinstance(now.get(k), bool)]
    if isinstance(now.get("color"), str):
        words.append(f"colour {now['color']}")
    return [f"{label}: haze {now.get('preset')}" + (f" ({', '.join(words)})" if words else "")]


def _bloom_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """The room's bloom changed (M17-L4-4), in words."""
    def bloom(settings: Doc) -> Any:
        hd2d = settings.get("hd2d")
        return hd2d.get("bloom") if isinstance(hd2d, dict) else None

    if bloom(before) == bloom(after):
        return []
    now = bloom(after)
    if not isinstance(now, dict):
        return [f"{label}: bloom off"]
    words = [f"{k} {now[k]:g}" for k in ("strength", "threshold", "spread")
             if isinstance(now.get(k), (int, float)) and not isinstance(now.get(k), bool)]
    return [f"{label}: bloom {now.get('preset')}" + (f" ({', '.join(words)})" if words else "")]


def _backdrop_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """The room's backdrop changed (E42), in words."""
    def backdrop(settings: Doc) -> Any:
        hd2d = settings.get("hd2d")
        return hd2d.get("backdrop") if isinstance(hd2d, dict) else None

    if backdrop(before) == backdrop(after):
        return []
    now = backdrop(after)
    if not isinstance(now, dict):
        return [f"{label}: backdrop off"]
    words = [f"{k} {now[k]:g}" for k in ("span", "horizon")
             if isinstance(now.get(k), (int, float)) and not isinstance(now.get(k), bool)]
    if isinstance(now.get("tint"), str):
        words.append(f"tint {now['tint']}")
    return [f"{label}: backdrop {now.get('image')}" + (f" ({', '.join(words)})" if words else "")]


def _dof_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """The room's depth of field changed (#460), in words."""
    def dof(settings: Doc) -> Any:
        hd2d = settings.get("hd2d")
        return hd2d.get("depth_of_field") if isinstance(hd2d, dict) else None

    if dof(before) == dof(after):
        return []
    now = dof(after)
    if not isinstance(now, dict) or now.get("enabled") is False:
        return [f"{label}: depth of field off"]
    words = ", ".join(f"{k.replace('_', ' ')} {now[k]:g}" for k in ("focus_range", "near_falloff", "far_falloff",
                                                                   "max_blur", "strength")
                      if isinstance(now.get(k), (int, float)) and not isinstance(now.get(k), bool))
    return [f"{label}: depth of field on" + (f" ({words})" if words else " (Subtle)")]


def _wind_words(wind: Doc) -> str:
    try:
        return (f"{float(wind.get('speed', 0)):g} m/s toward {float(wind.get('direction', 0)):g} degrees, "
                f"gusts {float(wind.get('gust', 0)):g}")
    except (TypeError, ValueError):
        return "changed"


def _paint_lines(label: str, old: Any, new: Any) -> list[str]:
    """What a change painted (Milestone 20C): about how much ground became each material, and the edges."""
    from engine.hd2d.terrain import MATERIALS, PAINTED  # noqa: PLC0415

    lines = []
    if old.paint != new.paint:
        size = PAINTED * (new.nx + 1) * (new.ny + 1)
        a, b = bytes(old.paint or bytes(size)), bytes(new.paint or bytes(size))
        gained = [0] * len(MATERIALS)
        for k in range(0, size, PAINTED):
            if a[k:k + PAINTED] != b[k:k + PAINTED]:
                was = [255 - sum(a[k:k + PAINTED]), *a[k:k + PAINTED]]
                now = [255 - sum(b[k:k + PAINTED]), *b[k:k + PAINTED]]
                if was.index(max(was)) != now.index(max(now)):
                    gained[now.index(max(now))] += 1
        cell_m2 = (new.cell / 32.0) ** 2
        parts = [f"{name} about {n * cell_m2:.0f} m²" for name, n in zip(MATERIALS, gained) if n]
        lines.append(f"{label}: ground painted: {', '.join(parts)}" if parts
                     else f"{label}: ground painted a little (no place changes material)")
    if old.edges != new.edges:
        lines.append(f"{label}: material edges {new.edges}")
    return lines


def _effect_dicts(effects: Any) -> list[Doc]:
    return [e if isinstance(e, dict) else {} for e in (effects if isinstance(effects, list) else [])]


def _weather_lines(label: str, before: Doc, after: Doc) -> list[str]:
    """A room's weather settings (particles, weather_exposure) changed, in words."""
    lines = []
    old, new = before.get("particles"), after.get("particles")
    if old != new:
        was, now = _weather_words(old), _weather_words(new)
        if was == now:  # the change is in a setting the words leave out (opacity, gust, area, seed...): name it
            olds, news = _effect_dicts(old), _effect_dicts(new)
            keys: set[str] = set()
            for i in range(max(len(olds), len(news))):
                a, b = olds[i] if i < len(olds) else {}, news[i] if i < len(news) else {}
                keys |= {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
            lines.append(f"{label}: weather {now}: changes {', '.join(sorted(keys)) or 'its settings'}")
        else:
            lines.append(f"{label}: weather {was} -> {now}")
    if before.get("weather_exposure") != after.get("weather_exposure"):
        lines.append(f"{label}: weather exposure {before.get('weather_exposure') or 'outdoor'} -> "
                     f"{after.get('weather_exposure') or 'outdoor'}")
    if bool(before.get("wet_ground")) != bool(after.get("wet_ground")):
        lines.append(f"{label}: ground {'wet' if after.get('wet_ground') else 'dry'} without rain")
    mirrors = [(s.get("hd2d") or {}).get("water_reflections") if isinstance(s.get("hd2d"), dict) else None
               for s in (before, after)]
    if mirrors[0] != mirrors[1]:  # Milestone 19B
        lines.append(f"{label}: water reflections {mirrors[0] or 'full'} -> {mirrors[1] or 'full'}")
    return lines


_BEHAVIOUR_WORDS = {
    ("ConditionalActivator", "require_flags"): "shows only when these flags are set",
    ("ConditionalActivator", "forbid_flags"): "is gone from the room once these flags are set",
    ("ConditionalActivator",): "shows only when (flags)",
    ("Dialogue", "require_flags"): "can be talked to when these flags are set",
    ("Dialogue", "forbid_flags"): "can't be talked to once these flags are set",
    ("Dialogue", "once"): "conversation only once",
    ("Dialogue", "auto_start"): "conversation starts by itself",
    ("Dialogue", "start_event"): "conversation starts when",
    ("PictureByFlags",): "picture changes (by flags)",
    ("TriggerVolume",): "trigger zone",
    ("TriggerZone", "play_once"): "zone plays only once per playthrough",
    ("SetGameStateOnEvent",): "sets flags when the zone is entered",
}


def _friendly(path: tuple[Any, ...]) -> str:
    """A property path in words where it's a common one: what a person reviewing changes reads."""
    if len(path) >= 2 and path[0] == "behaviour_config":
        behaviour, rest = str(path[1]), tuple(str(p) for p in path[2:])
        if behaviour == "Dialogue" and rest[:2] == ("dialogue", "nodes") and len(rest) >= 3:
            field = {"text": " says", "next": " then goes to", "speaker": " speaker", "choices": " choices"}.get(
                rest[3] if len(rest) > 3 else "", "")
            return f"conversation line '{rest[2]}'{field}"
        if behaviour == "Dialogue" and rest[:2] == ("dialogue", "starts"):
            return "conversation openings"
        if behaviour == "Dialogue" and rest[:2] == ("dialogue", "speaker"):
            return "conversation speaker"
        if behaviour == "WaterSurface" and rest:  # Milestone 19A
            return f"water {rest[0].replace('_', ' ')}"
        for key in ((behaviour, rest[0]) if rest else (), (behaviour,)):
            if key in _BEHAVIOUR_WORDS:
                return _BEHAVIOUR_WORDS[key]
        return f"{behaviour} setting {'/'.join(rest)}".strip()
    words = {("behaviours",): "behaviours", ("sprite",): "picture", ("components", "collider"): "collider",
             ("solid",): "blocks movement", ("scale",): "size", ("x",): "x", ("y",): "y", ("name",): "name",
             ("mesh_name",): "the name the game finds it by"}
    return words.get(tuple(path[:2]) if path[:1] == ("components",) else tuple(path[:1]), _path_text(path))


def _leaves(value: Any, path: tuple[Any, ...]) -> list[tuple[tuple[Any, ...], Any]]:
    """Every setting inside a block that is new, each with its own path (objects opened to their values, lists as one)."""
    if isinstance(value, dict) and value:
        return [leaf for key, inner in value.items() for leaf in _leaves(inner, path + (key,))]
    return [(path, value)]


def _short(value: Any, limit: int = 48) -> str:
    text = "(none)" if value is None else json.dumps(value) if not isinstance(value, str) else repr(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"
