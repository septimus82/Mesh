"""Dependency-free tool logic for the Mesh MCP server.

Every function here returns plain JSON-serialisable data and imports nothing
from the ``mcp`` SDK, so the whole surface is unit-testable without a live MCP
client. :mod:`engine.mcp_server.server` registers these as MCP tools/resources.

Three families:

* **read** tools (the AI's eyes): ``list_scenes``, ``read_scene``,
  ``list_prefabs``, ``list_behaviours``.
* **action** tools (the AI's hands): ``create_scene``,
  ``add_entity_from_prefab`` — thin wrappers over :class:`engine.ai_ops.AIOps`.
* **safety**: ``validate_scene`` so writes can be checked.
* **runtime debugging** (D1, D3A): ``debug_runtime_snapshot`` reads the game running in a
  Mesh Studio play-test; ``debug_start_playtest`` / ``debug_stop_playtest`` start and
  stop one, once the person allows it in Studio; ``debug_play_action`` (D2) plays it
  with the player's own controls, once the person allows that too; ``debug_interaction``
  (D3A) explains why the player can or can't use one object.
* **context**: ``engine_overview`` — instant expertise as a resource.

All functions take a ``root`` base directory (default ``"."``) so they can be
pointed at a sandbox in tests.
"""

from __future__ import annotations

import json
import os
import posixpath
from pathlib import Path
from typing import Any


def _root_path(root: str) -> Path:
    return Path(root)


# What a cutscene step may be (engine/schemas/cutscene.schema.json; a test keeps the two in step). "a | b": at least
# one of them; "?": optional. A step with another type or field is refused, nothing written (#642).
CUTSCENE_STEP_FORMAT = (
    "Each step is {type, ...fields}: wait {duration}; start_dialogue {text | lines | entries | dialogue_id | target, "
    "speaker?, node_id?} (lines/entries: [{text, speaker?}]); wait_dialogue_end {}; "
    "move_entity {entity | target, x?, y?, duration?}; camera_focus {entity | target}; camera_pan {x, y, duration?}; "
    "set_flag {flag | name, value?}; add_counter {counter | name, delta?}; emit_event {event | name, payload?, reason?}. "
    "No other step types or fields."
)

# Catalog of every operation `apply_ops` can run, mirroring the dispatch in
# engine.ai_ops.AIOps.apply_job. "required" fields are accessed via op["..."]
# (a KeyError if missing); "optional" via op.get(...). A drift-guard test
# asserts these type names match what apply_job actually dispatches.
OP_CATALOG: dict[str, dict[str, Any]] = {
    "create_scene": {"required": ["name"], "optional": ["template"], "summary": "Create a scene from a template."},
    "add_entity_from_prefab": {"required": ["scene_path", "prefab_name"], "optional": ["x", "y", "prefab_path"], "summary": "Place a prefab in a scene."},
    "delete_entity": {"required": ["scene_path", "entity_id"], "optional": [], "summary": "Remove an entity from a scene."},
    "set_behaviour_params": {
        "required": ["scene_path", "entity_id", "behaviour_name"], "optional": ["params"],
        "summary": "Set a behaviour's params (adds the behaviour if missing; an object value is merged into the current "
                   "one at every depth, a list or plain value replaces it).",
    },
    "edit_dialogue": {"required": ["scene_path", "entity_id"], "optional": ["patch"], "summary": "Patch an entity's dialogue."},
    "edit_quest": {"required": ["quest_id"], "optional": ["patch", "quests_path"], "summary": "Patch a quest definition."},
    "add_quest_definition": {"required": ["quest_id"], "optional": ["quest", "quests_path"], "summary": "Add a quest definition."},
    "update_quest_definition": {"required": ["quest_id"], "optional": ["quest", "quests_path"], "summary": "Update a quest definition."},
    "delete_quest_definition": {"required": ["quest_id"], "optional": ["quests_path"], "summary": "Delete a quest definition."},
    "paint_tiles": {"required": ["scene_path"], "optional": ["ops"], "summary": "Apply tile paint operations to a scene."},
    "add_light": {"required": ["scene_path"], "optional": ["light"], "summary": "Add a light to a scene."},
    "update_light": {"required": ["scene_path"], "optional": ["index", "patch"],
                     "summary": "Patch a light by index (HD-2D rooms: intensity 0-10 and elevation are read; "
                                "flicker is not)."},
    "delete_light": {"required": ["scene_path"], "optional": ["index"], "summary": "Delete a light by index."},
    "run_validation": {"required": [], "optional": ["scene_path"], "summary": "Validate a scene (or the whole world)."},
    "add_world_scene": {"required": ["scene_key", "path"], "optional": ["world_path", "label", "tags"], "summary": "Register a scene in the world."},
    "link_world_scenes": {"required": ["from_key", "to_key"], "optional": ["world_path", "via", "bidirectional"], "summary": "Link two world scenes."},
    "set_world_start": {"required": [], "optional": ["world_path", "start_scene", "start_spawn"], "summary": "Set the world start scene/spawn."},
    "add_cutscene": {"required": ["id"], "optional": ["steps", "cutscenes_path"], "summary": "Add a cutscene.",
                     "step_format": CUTSCENE_STEP_FORMAT},
    "update_cutscene": {"required": ["id"], "optional": ["steps", "cutscenes_path"], "summary": "Update a cutscene.",
                        "step_format": CUTSCENE_STEP_FORMAT},
    "delete_cutscene": {"required": ["id"], "optional": ["cutscenes_path"], "summary": "Delete a cutscene."},
    "insert_cutscene_step": {"required": ["id"], "optional": ["step", "index", "cutscenes_path"], "summary": "Insert a step into a cutscene.",
                             "step_format": CUTSCENE_STEP_FORMAT},
    "update_cutscene_step": {"required": ["id"], "optional": ["index", "patch", "cutscenes_path"], "summary": "Patch a cutscene step by index.",
                             "step_format": CUTSCENE_STEP_FORMAT},
    "delete_cutscene_step": {"required": ["id"], "optional": ["index", "cutscenes_path"], "summary": "Delete a cutscene step by index."},
}


# ---------------------------------------------------------------- read tools
def list_scenes(root: str = ".") -> list[str]:
    """List scene file paths (relative to ``root``): the rooms of the project's world (``config.json``'s
    ``world_file``, start room first), then any other ``scenes/*.json``."""
    from engine.ai_ops import world_scene_paths  # noqa: PLC0415

    return world_scene_paths(_root_path(root))


def read_scene(scene_path: str, root: str = ".") -> dict[str, Any]:
    """Return the parsed scene JSON plus a small summary.

    ``scene_path`` is interpreted relative to ``root`` when not absolute.
    """
    base = _root_path(root)
    path = Path(scene_path)
    if not path.is_absolute():
        path = base / path
    if not path.is_file():
        return {"ok": False, "message": f"Scene not found: {scene_path}"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "message": f"Failed to read scene: {exc}"}
    entities = payload.get("entities") if isinstance(payload, dict) else None
    entity_count = len(entities) if isinstance(entities, list) else 0
    return {
        "ok": True,
        "scene_path": scene_path,
        "entity_count": entity_count,
        "scene": payload,
    }


def _entity_summary(entity: dict[str, Any]) -> dict[str, Any]:
    """Compact, identity-first view of one entity."""
    behaviours = entity.get("behaviours")
    return {
        "name": str(entity.get("name")) if entity.get("name") is not None else None,
        **({"mesh_name": entity["mesh_name"]} if entity.get("mesh_name") else {}),  # (what the game finds it by, if another)
        "id": entity.get("id"),
        "tag": entity.get("tag"),
        "sprite": entity.get("sprite"),
        "x": entity.get("x"),
        "y": entity.get("y"),
        "behaviours": list(behaviours) if isinstance(behaviours, list) else [],
    }


def _entity_in(scene: Any, entity_id: Any, scene_path: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """``(entity, None)`` for the object ``entity_id`` means in ``scene``, else ``(None, the refusal)``: the one rule
    every tool that names an object follows (``project_ops_base.find_by_ref``: its id, else its unique name)."""
    from engine import project_ops as ops_  # noqa: PLC0415

    entities = scene.get("entities") if isinstance(scene, dict) else None
    try:
        return ops_.find_by_ref([e for e in entities or [] if isinstance(e, dict)], entity_id), None
    except ops_.OpError as exc:
        if "There is no object" in str(exc):
            return None, {"ok": False, "message": f"Entity '{entity_id}' not found in {scene_path}"}
        return None, {"ok": False, "message": str(exc)}


def list_entities(scene_path: str, root: str = ".") -> dict[str, Any]:
    """List a scene's entities as compact summaries (name, id, tag, pos, behaviours).

    An object is named by its ``id`` or, when it is the only one called that, its ``name``: ``inspect_entity``,
    ``read_dialogue``, ``delete_entity`` and ``set_behaviour_params`` all take either, the id first. Use the ``id``.
    """
    loaded = read_scene(scene_path, root)
    if not loaded.get("ok"):
        return {"ok": False, "message": loaded.get("message", "Scene not found")}
    scene = loaded.get("scene")
    entities = scene.get("entities") if isinstance(scene, dict) else None
    summaries = [
        _entity_summary(entity)
        for entity in (entities or [])
        if isinstance(entity, dict)
    ]
    return {"ok": True, "scene_path": scene_path, "count": len(summaries), "entities": summaries}


def inspect_entity(scene_path: str, entity_id: str, root: str = ".") -> dict[str, Any]:
    """Return one entity in full detail so the AI can see what it built.

    ``entity_id`` is the entity's ``id``, or its ``name`` when only one object has it (the id first: the same
    rule ``delete_entity`` and ``set_behaviour_params`` use; two objects with that name are refused). Returns a
    compact summary plus ``behaviour_config`` and the
    full raw ``entity`` dict — closing the build -> inspect -> refine loop.
    """
    loaded = read_scene(scene_path, root)
    if not loaded.get("ok"):
        return {"ok": False, "message": loaded.get("message", "Scene not found")}
    entity, refused = _entity_in(loaded.get("scene"), entity_id, scene_path)
    if entity is None:
        return refused or {"ok": False, "message": f"Entity '{entity_id}' not found in {scene_path}"}
    behaviour_config = entity.get("behaviour_config")
    return {
        "ok": True,
        "scene_path": scene_path,
        **_entity_summary(entity),
        "behaviour_config": behaviour_config if isinstance(behaviour_config, dict) else {},
        "entity": entity,
    }


def list_prefabs(root: str = ".") -> list[dict[str, str]]:
    """List available prefabs as ``{id, display_name}`` from assets/prefabs.json."""
    base = _root_path(root)
    path = base / "assets" / "prefabs.json"
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = raw.values() if isinstance(raw, dict) else raw
    if not isinstance(entries, (list, tuple)) and not hasattr(entries, "__iter__"):
        return []
    rows: list[dict[str, str]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        prefab_id = str(entry.get("id") or entry.get("name") or "")
        if not prefab_id:
            continue
        rows.append(
            {
                "id": prefab_id,
                "display_name": str(entry.get("display_name") or prefab_id),
            }
        )
    return sorted(rows, key=lambda row: row["id"])


def list_behaviours() -> list[str]:
    """List every registered behaviour name (builtins force-loaded)."""
    from engine.behaviours import BEHAVIOUR_REGISTRY, load_builtin_behaviours

    load_builtin_behaviours(force=True)
    return sorted(BEHAVIOUR_REGISTRY)


def _load_quests(root: str) -> list[dict[str, Any]]:
    """Load quest definitions from assets/data/quests.json across known shapes."""
    path = _root_path(root) / "assets" / "data" / "quests.json"
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(raw, dict):
        quests = raw.get("quests")
        if isinstance(quests, (list, dict)):
            from engine.quest_runtime.normalize import quest_entries  # noqa: PLC0415

            return quest_entries(quests)
        # Legacy {quest_id: {...}} mapping.
        result: list[dict[str, Any]] = []
        for key, value in raw.items():
            if isinstance(value, dict):
                entry = dict(value)
                entry.setdefault("id", key)
                result.append(entry)
        return result
    if isinstance(raw, list):
        return [q for q in raw if isinstance(q, dict)]
    return []


def list_quests(root: str = ".") -> dict[str, Any]:
    """List quest definitions as compact summaries (id, title, stage count).

    ``id`` is the identifier the quest action ops (``edit_quest``,
    ``update_quest_definition``, ``delete_quest_definition``) key on.
    """
    summaries: list[dict[str, Any]] = []
    for quest in _load_quests(root):
        quest_id = quest.get("id")
        if not isinstance(quest_id, str) or not quest_id.strip():
            continue
        stages = quest.get("stages")
        summaries.append(
            {
                "id": quest_id,
                "title": quest.get("title"),
                "stage_count": len(stages) if isinstance(stages, list) else 0,
            }
        )
    summaries.sort(key=lambda row: row["id"])
    return {"ok": True, "count": len(summaries), "quests": summaries}


def inspect_quest(quest_id: str, root: str = ".") -> dict[str, Any]:
    """Return one quest in full detail so the AI can refine it.

    Includes a compact stage list (id + title) plus the full raw ``quest`` dict.
    """
    for quest in _load_quests(root):
        if str(quest.get("id")) == quest_id:
            stages = quest.get("stages")
            stage_rows = [
                {"id": stage.get("id"), "title": stage.get("title")}
                for stage in (stages or [])
                if isinstance(stage, dict)
            ]
            return {
                "ok": True,
                "id": quest_id,
                "title": quest.get("title"),
                "description": quest.get("description"),
                "stages": stage_rows,
                "quest": quest,
            }
    return {"ok": False, "message": f"Quest '{quest_id}' not found"}


def list_lights(scene_path: str, root: str = ".") -> dict[str, Any]:
    """List a scene's lights with their index and key fields.

    ``index`` is the identifier the light action ops (``update_light``,
    ``delete_light``) key on, so the AI can list then refine a specific light.
    In an HD-2D room each row also has ``hd2d_shadow``: what the room does with it
    (``engine.hd2d.settings.scene_shadow_allocation``: ``shadow_map``, ``no_shadows``,
    ``over_shadow_limit`` (asks for shadows, but the room's shadow maps are taken:
    it shines through walls), ``room_shadows_off`` (the room's shadows are off),
    ``over_light_limit``, ``off``, ``ambient``, ``unusable``), its ``intensity``
    (brightness, 1 unless set) and ``hd2d_ignored`` (fields it has that HD-2D doesn't
    use: ``flicker``); the result has ``hd2d_room_shadows`` (``settings.hd2d.shadows``)
    and ``hd2d_ignored_settings`` (the room's 2D lighting settings HD-2D keeps but
    doesn't use, ``engine.hd2d.settings.IGNORED_ROOM_SETTINGS``).
    """
    loaded = read_scene(scene_path, root)
    if not loaded.get("ok"):
        return {"ok": False, "message": loaded.get("message", "Scene not found")}
    scene = loaded.get("scene")
    lights = scene.get("lights") if isinstance(scene, dict) else None
    settings = scene.get("settings") if isinstance(scene, dict) else None
    hd2d = isinstance(settings, dict) and isinstance(settings.get("hd2d"), dict)
    allocation: list[str] = []
    if hd2d:
        from engine.hd2d import settings as hd2d_settings  # noqa: PLC0415  # (only HD-2D rooms need it)

        allocation = hd2d_settings.scene_shadow_allocation(scene)
    rows: list[dict[str, Any]] = []
    for index, light in enumerate(lights or []):
        if not isinstance(light, dict):
            continue
        row = {
            "index": index,
            "id": light.get("id"),
            "type": light.get("type"),
            "x": light.get("x"),
            "y": light.get("y"),
            "radius": light.get("radius"),
            "color": light.get("color"),
            "enabled": light.get("enabled"),
        }
        if hd2d:
            row["hd2d_shadow"] = allocation[index]
            row["intensity"] = light.get("intensity", 1.0)
            row["hd2d_ignored"] = ["flicker"] if light.get("flicker_enabled") else []
        rows.append(row)
    result: dict[str, Any] = {"ok": True, "scene_path": scene_path, "count": len(rows), "lights": rows}
    if hd2d:
        result["hd2d_shadow_maps"] = hd2d_settings.MAX_SHADOW_LIGHTS
        result["hd2d_room_shadows"] = hd2d_settings.room_shadows(scene)
        result["hd2d_ignored_settings"] = [k for k in hd2d_settings.IGNORED_ROOM_SETTINGS
                                           if isinstance(settings, dict) and k in settings]
    return result


def read_dialogue(scene_path: str, entity_id: str, root: str = ".") -> dict[str, Any]:
    """Return an entity's dialogue block (the read counterpart to ``edit_dialogue``).

    ``entity_id`` is the entity's ``id`` or its unique ``name``, the id first (the same rule
    ``inspect_entity`` and ``edit_dialogue`` use). The dialogue dict is returned
    verbatim (no fixed schema assumed). Looks at the entity-level ``dialogue``
    key first, then ``behaviour_config["Dialogue"]["dialogue"]`` (where
    ``edit_dialogue`` writes). Never raises.
    """
    loaded = read_scene(scene_path, root)
    if not loaded.get("ok"):
        return {"ok": False, "message": loaded.get("message", f"Scene not found: {scene_path}")}
    entity, refused = _entity_in(loaded.get("scene"), entity_id, scene_path)
    if entity is None:
        return refused or {"ok": False, "message": f"Entity '{entity_id}' not found in {scene_path}"}
    config = entity.get("behaviour_config")  # (the behaviour's own setting first, as the game reads it)
    inner = config.get("Dialogue") if isinstance(config, dict) else None
    dialogue = inner.get("dialogue") if isinstance(inner, dict) else None
    if not isinstance(dialogue, dict):
        dialogue = entity.get("dialogue")  # (a conversation kept on the object itself, which `mesh plan` writes)
    has_dialogue = isinstance(dialogue, dict) and bool(dialogue)
    return {
        "ok": True,
        "scene_path": scene_path,
        "entity_id": entity_id,
        "has_dialogue": has_dialogue,
        "dialogue": dialogue if isinstance(dialogue, dict) else None,
    }


def read_world(world_path: str | None = None, root: str = ".") -> dict[str, Any]:
    """Return the world graph (the read counterpart to the world write ops).

    Mirrors ``add_world_scene`` / ``link_world_scenes`` / ``set_world_start``:
    keyed on ``world_path`` (default ``engine.ai_ops.default_world_path``: the
    project's ``config.json`` ``world_file``, else ``worlds/main_world.json``,
    matching ``AIOps``), resolved relative to ``root``. Never raises.
    """
    from engine.ai_ops import default_world_path  # noqa: PLC0415

    base = _root_path(root)
    try:
        rel = world_path or default_world_path(base)
    except (OSError, ValueError) as exc:
        return {"ok": False, "message": f"Failed to read config.json: {exc}"}
    path = Path(rel)
    if not path.is_absolute():
        path = base / path
    if not path.is_file():
        return {"ok": False, "message": f"World not found: {rel}"}
    try:
        world = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"ok": False, "message": f"Failed to read world: {exc}"}
    if not isinstance(world, dict):
        return {"ok": False, "message": f"World file is not an object: {rel}"}

    scenes_raw = world.get("scenes")
    scenes: list[dict[str, Any]] = []
    if isinstance(scenes_raw, dict):
        for key in sorted(scenes_raw):
            entry = scenes_raw[key]
            if not isinstance(entry, dict):
                continue
            scenes.append(
                {
                    "key": key,
                    "path": entry.get("path"),
                    "label": entry.get("label"),
                    "tags": entry.get("tags") if isinstance(entry.get("tags"), list) else [],
                }
            )

    links_raw = world.get("links")
    links: list[dict[str, Any]] = []
    if isinstance(links_raw, list):
        for link in links_raw:
            if isinstance(link, dict):
                links.append({"from": link.get("from"), "to": link.get("to"), "via": link.get("via")})

    return {
        "ok": True,
        "world_path": rel,
        "start_scene": world.get("start_scene"),
        "start_spawn": world.get("start_spawn"),
        "scenes": scenes,
        "links": links,
    }


_TILEMAP_DIMENSION_KEYS = (
    "width",
    "height",
    "tile_size",
    "tile_width",
    "tile_height",
    "cols",
    "rows",
    "columns",
)


def read_tilemap(scene_path: str, root: str = ".") -> dict[str, Any]:
    """Return a scene's tilemap structure (the read counterpart to ``paint_tiles``).

    Keyed on ``scene_path`` (same identity ``paint_tiles`` uses). Reads
    ``scene["tilemap"]`` (falling back to ``settings["tilemap"]``) and returns the
    layers (name/z), per-layer tile arrays (from ``overrides.layers``), the
    collision layer id, and any dimension fields present. No tilemap is not an
    error (``has_tilemap`` False). Never raises.
    """
    loaded = read_scene(scene_path, root)
    if not loaded.get("ok"):
        return {"ok": False, "message": loaded.get("message", f"Scene not found: {scene_path}")}
    scene = loaded.get("scene")
    scene_dict: dict[str, Any] = scene if isinstance(scene, dict) else {}

    tilemap = scene_dict.get("tilemap")
    if not isinstance(tilemap, dict):
        settings = scene_dict.get("settings")
        candidate = settings.get("tilemap") if isinstance(settings, dict) else None
        if isinstance(candidate, dict):
            tilemap = candidate
        elif candidate:
            # A bare tilemap path reference (no inline layer data).
            return {
                "ok": True,
                "scene_path": scene_path,
                "has_tilemap": True,
                "collision_layer_id": None,
                "layers": [],
                "tiles": {},
                "path": candidate,
                "dimensions": {},
            }
        else:
            return {"ok": True, "scene_path": scene_path, "has_tilemap": False}

    layers_raw = tilemap.get("layers")
    layers: list[dict[str, Any]] = []
    if isinstance(layers_raw, list):
        for layer in layers_raw:
            if isinstance(layer, dict):
                layers.append({"name": layer.get("name"), "z": layer.get("z")})

    tiles: dict[str, Any] = {}
    overrides = tilemap.get("overrides")
    if isinstance(overrides, dict):
        override_layers = overrides.get("layers")
        if isinstance(override_layers, dict):
            tiles = {str(name): values for name, values in override_layers.items()}

    dimensions = {key: tilemap[key] for key in _TILEMAP_DIMENSION_KEYS if key in tilemap}

    return {
        "ok": True,
        "scene_path": scene_path,
        "has_tilemap": True,
        "collision_layer_id": tilemap.get("collision_layer_id"),
        "layers": layers,
        "tiles": tiles,
        "path": tilemap.get("path"),
        "dimensions": dimensions,
    }


# -------------------------------------------------------------- action tools
def _result_to_dict(result: Any) -> dict[str, Any]:
    return {
        "ok": bool(getattr(result, "ok", False)),
        "message": str(getattr(result, "message", "")),
        "data": getattr(result, "data", None),
    }


def _files_blocked(root: str, tool: str) -> dict[str, Any] | None:
    """Why ``tool`` mustn't write the project's files directly, or None only when nothing has the project open (F1):
    Mesh Studio or another editor has it open (possibly unsaved), or that can't be told."""
    from engine import authoring_session

    state = authoring_session.studio_state(root)
    if state["state"] == "none":
        return None
    if state["state"] == "uncertain":
        return authoring_session.uncertain(state)
    if state["host"] != authoring_session.STUDIO_HOST:
        return authoring_session.other_editor(state["host"])
    return {"ok": False, "reason": "studio_open", "message": (
        f"Mesh Studio has this project open, so {tool} won't write its files (the person's unsaved work would "
        "be overwritten, or would overwrite yours). Use propose_changes with authoring_operations, or close Studio.")}


def _own_for_files(root: str, tool: str) -> tuple[Any, dict[str, Any] | None]:
    """The project at ``root`` owned for ``tool``'s direct write (``Ownership``, None), or (None, why not) (#462 R5).

    The check above says no editor has it open; owning it (R2's lock, ``engine.project_ownership``) is what
    makes that still true while the tool reads and writes: a Studio opening meanwhile waits, then is turned away.
    Owned elsewhere (a Studio that opened since the check, another editor, another writer), or ownership that can't
    be established for any reason: refused, nothing read or written.

    The project is the one ``root`` is in (``project_ownership.ownership_root``, #462 R4/R5 remediation): a ``root``
    inside a project, an ordinary folder of it, is checked and owned as that project, never as a folder of its own."""
    from engine import project_ownership  # noqa: PLC0415  # (lazy: only when writing)

    try:
        project = project_ownership.ownership_root(root)
        bare = project_ownership.owner_of(root) is None
    except (OSError, ValueError) as exc:  # (a root that can't be resolved: whose project it is can't be told)
        return None, {"ok": False, "reason": "ownership_unknown", "message": f"{tool} wrote nothing: {root} can't be resolved ({exc})."}
    blocked = _files_blocked(str(project), tool)  # (a live session's record in the folder still refuses, bare or not)
    if blocked is not None:
        return None, blocked
    if bare:
        # (in no project there is no editor to wait for and nothing to own: no lock, #917 T1c-2. ``_owned_ops`` refuses
        # the files of a project nested in the folder.)
        import contextlib  # noqa: PLC0415

        return contextlib.nullcontext(), None
    try:
        return project_ownership.acquire(project, project_ownership.AUTHORING, wait=0.5), None
    except project_ownership.OwnedElsewhere as owned:
        kind = owned.holder.get("kind")
        if kind == project_ownership.AUTHORING:
            return None, {"ok": False, "reason": "project_busy", "message": (
                f"Another tool is writing this project's files right now, so {tool} wrote nothing. Try again in a moment.")}
        if kind == project_ownership.EDITOR:
            from engine import authoring_session  # noqa: PLC0415

            return None, authoring_session.other_editor(project_ownership.EDITOR)
        return None, {"ok": False, "reason": "studio_open", "message": (
            f"Mesh Studio opened this project just now, so {tool} wrote nothing (the person's unsaved work would be "
            "overwritten, or would overwrite yours). Use propose_changes with authoring_operations, or close Studio.")}
    except Exception as exc:  # noqa: BLE001  # REASON: ownership not established, however it failed, is a refusal, never a pass
        from engine.logging_tools import get_logger  # noqa: PLC0415

        logger = get_logger(__name__)  # (unexpected: kept with its traceback, and refused)
        logger.warning("[Mesh][MCP] %s: the project's ownership couldn't be established: %s", tool, exc, exc_info=True)
        return None, {"ok": False, "reason": "ownership_unknown",
                      "message": f"{tool} wrote nothing: this project's ownership can't be established ({exc})."}


def _owned_ops(root: str, held: Any) -> Any:
    """``AIOps`` at ``root`` writing only files ``held`` covers (``AIOps(owner=...)``, ``Ownership.owns``: inside its
    project, not in another project nested in it, and not once that project changed; #462 R5)."""
    from engine.ai_ops import AIOps
    from engine.project_ownership import Ownership

    def uses(payload: Any) -> list[dict[str, Any]]:
        from engine import authoring, authoring_session
        from engine.ai_ops import world_scene_paths
        from engine.project_ops import OpError, quest_uses

        top = str(held.root) if isinstance(held, Ownership) else root  # (a root inside a project: the project it belongs to)
        if not os.path.lexists(os.path.join(top, "config.json")):
            return []  # (no project here at all: no rooms to look through)
        try:  # (a project that can't be read isn't "no uses found": refused, naming the file, nothing written)
            return authoring_session.open_project(top).quest_uses(payload, unread=True)
        except authoring.ChangeError as err:
            try:
                no_world = json.loads(Path(top, "config.json").read_text(encoding="utf-8")).get("world_file") is None
            except (OSError, ValueError, AttributeError):
                no_world = False
            if not no_world:
                raise OpError(f"{err.reason} Nothing was written.") from err
        problems: list[str] = []  # (a game that names no world file: the rooms there are, as its game finds them)
        rooms: dict[str, Any] = {}
        for rel in world_scene_paths(top, problems=problems):
            try:
                rooms[rel] = json.loads(Path(top, rel).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                problems.append(f"{rel} can't be read ({exc})")
        if problems or not all(isinstance(r, dict) for r in rooms.values()):
            raise OpError(f"{(problems or [''])[0] or 'A room is not an object'}. Nothing was written.")
        return quest_uses(rooms, {k: k for k in rooms}, (), None, payload)

    if isinstance(held, Ownership):
        return AIOps(base_dir=root, owner=held, quest_uses_of=uses)
    return AIOps(base_dir=root, bare=True, quest_uses_of=uses)  # (no project here: nothing held)


def create_scene(name: str, template: str = "empty", root: str = ".") -> dict[str, Any]:
    """Create a new scene from a template. Wraps ``AIOps.create_scene``; refused, writing nothing, while Mesh Studio
    has the project open or that can't be told (F1), and done owning the project (R5: ``_own_for_files``)."""
    held, refused = _own_for_files(root, "create_scene")
    if refused is not None:
        return {**refused, "data": None}
    with held:
        return _result_to_dict(_owned_ops(root, held).create_scene(name, template))


def add_entity_from_prefab(
    scene_path: str,
    prefab_name: str,
    x: float,
    y: float,
    prefab_path: str | None = None,
    root: str = ".",
) -> dict[str, Any]:
    """Place a prefab instance into a scene. Wraps ``AIOps.add_entity_from_prefab``.

    ``prefab_name`` matches a prefab's ``display_name`` or ``name``.
    ``prefab_path`` optionally points at the prefab palette file to resolve
    from (e.g. ``assets/prefabs.json``); when omitted the engine's default
    palette is used.
    """
    op: dict[str, Any] = {"type": "add_entity_from_prefab", "scene_path": scene_path, "prefab_name": prefab_name,
                          "x": float(x), "y": float(y)}
    if prefab_path:
        op["prefab_path"] = prefab_path
    outcome = apply_ops([op], root=root, validate=False)  # as apply_ops: a Studio project goes the shared authoring path
    result = (outcome.get("results") or [{"ok": False, "message": outcome.get("message", "")}])[0]
    return {"ok": bool(result.get("ok")), "message": result.get("message", ""), "data": result.get("data") or {}}


def live_add_entity_from_prefab(
    prefab_id: str,
    x: float,
    y: float,
    name: str | None = None,
    scene_path: str | None = None,
    root: str = ".",
    request_id: str = "",
) -> dict[str, Any]:
    """Stage and accept one add-entity op in a running live editor session.

    ``request_id`` (optional; 1-64 letters, digits, ``-``, ``_``): send the same one again to retry safely, e.g. after
    ``outcome_unknown``: it is done at most once (#462 S3).
    """
    from engine.mcp_server.live_session_client import live_stage_and_accept_add_entity

    op: dict[str, Any] = {
        "type": "add_entity_from_prefab",
        "prefab_id": prefab_id,
        "x": float(x),
        "y": float(y),
    }
    if name:
        op["name"] = name
    if scene_path:
        op["scene_path"] = scene_path
    return live_stage_and_accept_add_entity(op, root=root, request_id=request_id)


def live_read_scene(compact: bool = False, root: str = ".") -> dict[str, Any]:
    """Read the unsaved live editor scene through the active live session."""
    from engine.mcp_server.live_session_client import live_read_scene as _live_read_scene

    return _live_read_scene(compact=compact, root=root)


def live_stage_proposal(ops: list[dict[str, Any]], root: str = ".", request_id: str = "") -> dict[str, Any]:
    """Stage an AI live-op proposal in the running editor without mutating it."""
    from engine.mcp_server.live_session_client import live_stage_proposal as _live_stage_proposal

    return _live_stage_proposal(ops, root=root, request_id=request_id)


def live_accept_proposal(proposal_id: str, root: str = ".", request_id: str = "") -> dict[str, Any]:
    """Accept a staged live proposal by id if it is still revision-current."""
    from engine.mcp_server.live_session_client import live_accept_proposal as _live_accept_proposal

    return _live_accept_proposal(proposal_id, root=root, request_id=request_id)


def live_reject_proposal(proposal_id: str, root: str = ".", request_id: str = "") -> dict[str, Any]:
    """Reject and drop a staged live proposal by id."""
    from engine.mcp_server.live_session_client import live_reject_proposal as _live_reject_proposal

    return _live_reject_proposal(proposal_id, root=root, request_id=request_id)


# -------------------------------------------------------------- batch action
def list_op_types() -> list[dict[str, Any]]:
    """List every operation `apply_ops` accepts, with required/optional fields.

    Lets a connected model see the full action surface and field shapes up
    front, so it builds well-formed operations instead of guessing.
    """
    return [
        {"type": op_type, **spec}
        for op_type, spec in sorted(OP_CATALOG.items())
    ]


def apply_ops(
    operations: list[dict[str, Any]],
    root: str = ".",
    validate: bool = True,
    validate_scene_path: str | None = None,
) -> dict[str, Any]:
    """Run a batch of operations in one call, then validate.

    ``operations`` is a list of ``{"type": <op>, ...fields}`` dicts (see
    :func:`list_op_types`). Wraps :meth:`engine.ai_ops.AIOps.apply_job`, echoing
    each operation's ``type`` into its result, and — when ``validate`` is true —
    appends a validation pass so the model gets immediate, structured feedback
    on whether the batch left the content valid.

    Returns ``{ok, results: [{type, ok, message, data}], validation?}``. Per-op
    failures are isolated (one bad op does not abort the rest); ``ok`` is the
    AND of every operation's success.
    """
    try:
        changes = _studio_changes(list(operations), root)
    except _RefusedOps as exc:
        return {"ok": False, "message": str(exc), "results": [
            {"type": op.get("type"), "ok": False, "message": str(exc), "data": {}}
            for op in operations if isinstance(op, dict)]}
    if changes is not None:  # a Studio project: the shared, validated authoring path
        return _apply_ops_through_authoring(list(operations), changes, root)
    held, refused = _own_for_files(root, "apply_ops")  # (R5: owned from before the files are read until validated)
    if refused is not None:
        return {**refused, "results": []}
    with held:
        ops_runner = _owned_ops(root, held)
        outcome = ops_runner.apply_job({"operations": list(operations)})

        annotated: list[dict[str, Any]] = []
        raw_results = outcome.get("results", []) if isinstance(outcome, dict) else []
        for op, result in zip(operations, raw_results):
            entry = dict(result) if isinstance(result, dict) else {"ok": False, "message": str(result)}
            if isinstance(op, dict):
                entry["type"] = op.get("type")
            annotated.append(entry)

        payload: dict[str, Any] = {
            "ok": bool(outcome.get("ok", False)) if isinstance(outcome, dict) else False,
            "results": annotated,
        }
        if validate:
            from engine.schema_validation import SchemaValidationError  # noqa: PLC0415

            try:
                payload["validation"] = _result_to_dict(ops_runner.run_validation(validate_scene_path))
            except (OSError, ValueError, SchemaValidationError) as exc:  # (the work is done: say what couldn't be checked)
                payload["validation"] = {"ok": False, "message": f"The result couldn't be checked: {type(exc).__name__}: {exc}",
                                         "data": {"errors": [], "warnings": [], "checked": []}}
    return payload


# ---------------------------------------------------------------- safety
def validate_scene(scene_path: str | None = None, root: str = ".") -> dict[str, Any]:
    """Validate a room of the project at ``root`` (``scene_path``: relative to ``root``, or absolute), or, with no
    ``scene_path``, every room of its world (``list_scenes``) and its cutscenes. Whatever the working folder is: the
    project is ``root``, its prefabs and assets included. ``data.checked`` lists the rooms looked at; when none could
    be, ``ok`` is false and the message says nothing was checked."""
    from engine.ai_ops import AIOps

    return _result_to_dict(AIOps(base_dir=root).run_validation(scene_path))  # (one check: a listed room whose file is gone fails it)


# ----------------------------------------------------------- playability
_ENEMY_BEHAVIOURS = ("EnemyAI", "ChaseTarget")
# Effective default target_tag per enemy behaviour when none is configured.
# (EnemyAI defaults to "player"; ChaseTarget defaults to "" i.e. targets nothing.)
_ENEMY_DEFAULT_TARGET_TAG = {"EnemyAI": "player", "ChaseTarget": ""}


def _behaviour_names(entity: dict[str, Any]) -> list[str]:
    behaviours = entity.get("behaviours")
    return [str(b) for b in behaviours] if isinstance(behaviours, list) else []


def _behaviour_config(entity: dict[str, Any], name: str) -> dict[str, Any]:
    config = entity.get("behaviour_config")
    if isinstance(config, dict):
        inner = config.get(name)
        if isinstance(inner, dict):
            return inner
    return {}


def _scene_has_tilemap(scene: dict[str, Any]) -> bool:
    if scene.get("tilemap"):
        return True
    settings = scene.get("settings")
    return bool(isinstance(settings, dict) and settings.get("tilemap"))


def playability_check(scene_path: str, root: str = ".") -> dict[str, Any]:
    """Advisory: does this scene *feel* playable (tagged player + camera + enemy)?

    Resolves prefab references (via :class:`engine.prefabs.PrefabManager`) so the
    check sees MERGED entities -- it works for AI-placed inline entities *and*
    ``prefab_id``-referenced ones. Findings are WARNINGS, never hard failures:
    ``ok`` is ``True`` only when there are no warnings, but ``ok=False`` just
    means "not fully playable yet", not an error. A missing scene returns a
    structured ``{"ok": False, "message": ...}`` rather than raising.
    """
    loaded = read_scene(scene_path, root)
    if not loaded.get("ok"):
        return {"ok": False, "message": loaded.get("message", f"Scene not found: {scene_path}")}

    scene_obj = loaded.get("scene")
    scene: dict[str, Any] = scene_obj if isinstance(scene_obj, dict) else {}
    raw_entities = scene.get("entities")
    entities = [e for e in (raw_entities or []) if isinstance(e, dict)]

    from engine.player_identity import is_player_payload
    from engine.prefabs import get_prefab_manager

    manager = get_prefab_manager()
    resolved: list[dict[str, Any]] = []
    for entity in entities:
        try:
            merged = manager.resolve(entity)
        except Exception:  # noqa: BLE001  # REASON: advisory tool must never raise on content
            merged = entity
        resolved.append(merged if isinstance(merged, dict) else entity)

    # --- player ---
    players = [e for e in resolved if is_player_payload(e)]
    has_player = bool(players)
    player_has_camera = any("CameraFollow" in _behaviour_names(e) for e in players)
    player_tags = {str(e.get("tag")) for e in players if e.get("tag")} or {"player"}

    # --- enemies able to target the player ---
    enemies_targeting = 0
    enemyai_targeting = 0
    chasetarget_targeting = 0
    for entity in resolved:
        names = _behaviour_names(entity)
        for enemy_behaviour in _ENEMY_BEHAVIOURS:
            if enemy_behaviour not in names:
                continue
            config = _behaviour_config(entity, enemy_behaviour)
            target_tag = str(
                config.get("target_tag", _ENEMY_DEFAULT_TARGET_TAG[enemy_behaviour]) or ""
            )
            if target_tag and target_tag in player_tags:
                enemies_targeting += 1
                if enemy_behaviour == "EnemyAI":
                    enemyai_targeting += 1
                else:
                    chasetarget_targeting += 1

    warnings: list[str] = []
    if not has_player:
        warnings.append(
            'No entity is tagged "player"; the camera has nothing to follow and '
            "enemies have nothing to target."
        )
    elif not player_has_camera:
        warnings.append(
            "A player is present but has no CameraFollow behaviour; the camera won't "
            "follow the player."
        )

    if enemies_targeting == 0:
        warnings.append(
            "No enemy can target the player (add an entity with EnemyAI or ChaseTarget "
            "whose target_tag matches the player's tag)."
        )
    elif chasetarget_targeting > 0 and enemyai_targeting == 0 and not _scene_has_tilemap(scene):
        warnings.append(
            "The only player-targeting enemy uses ChaseTarget but the scene has no "
            "tilemap; ChaseTarget needs a nav grid (tilemap) to path, so the chase will "
            "be inert. Use EnemyAI for collision-based chasing without a tilemap."
        )

    return {
        "ok": not warnings,
        "scene_path": scene_path,
        "warnings": warnings,
        "summary": {
            "has_player": has_player,
            "player_has_camera": player_has_camera,
            "enemies_targeting_player": enemies_targeting,
        },
    }


# ---------------------------------------------------------------- context
def list_scene_templates() -> list[str]:
    """List the template names ``create_scene`` accepts.

    Read live from the scaffold registry (:data:`engine.tooling.scaffold.TEMPLATES`)
    so the surfaced list can never drift from what the tool actually supports.
    """
    from engine.tooling_runtime.scaffold import list_scene_template_names

    return list_scene_template_names()


def playable_scene_recipe() -> list[dict[str, Any]]:
    """An ordered, engine-accurate recipe for assembling a *playable* scene.

    Every prefab id referenced here (``prefab`` field) is a real prefab in
    ``assets/prefabs.json`` (guarded by the tool contract tests), so a connected
    model can follow these steps with the existing tools/prefabs only.
    """
    return [
        {
            "step": 1,
            "tool": "create_scene",
            "prefab": None,
            "detail": "Create a scene. Pass a template from `scene_templates` (e.g. \"empty\").",
        },
        {
            "step": 2,
            "tool": "add_entity_from_prefab",
            "prefab": "player",
            "detail": (
                "Add the \"player\" prefab. It already includes PlayerController + CameraFollow "
                "and tag \"player\", so the camera follows it and enemies can target it."
            ),
        },
        {
            "step": 3,
            "tool": "add_entity_from_prefab",
            "prefab": "chaser_enemy",
            "detail": (
                "Add at least one enemy, e.g. the \"chaser_enemy\" prefab (EnemyAI chases the "
                "nearest entity tagged \"player\"; collision-based, so it works without a tilemap)."
            ),
        },
        {
            "step": 4,
            "tool": "validate_scene",
            "prefab": None,
            "detail": "Validate the scene to confirm the batch left it valid.",
        },
    ]


def engine_overview(root: str = ".") -> dict[str, Any]:
    """A compact expert briefing: scenes, prefabs, and behaviours available.

    Served as an MCP resource so a freshly-connected model is immediately
    fluent in what this engine contains, what it can build, and *how* to build a
    playable scene (the recipe + the create_scene template names).
    """
    return {
        "scenes": list_scenes(root),
        "prefabs": list_prefabs(root),
        "behaviours": list_behaviours(),
        "operations": list_op_types(),
        "scene_templates": list_scene_templates(),
        "playable_scene_recipe": playable_scene_recipe(),
    }


def engine_overview_json(root: str = ".") -> str:
    """``engine_overview`` rendered as a JSON string (for MCP resource bodies)."""
    return json.dumps(engine_overview(root), indent=2, sort_keys=True)


# ---------------------------------------------------------------- authoring (one API for Studio, AI and CLI)
#
# The same validated operations Mesh Studio uses (engine.authoring over engine.project_ops). When Mesh
# Studio has the project open, changes become a proposal the person reviews there; otherwise they
# apply to the files. Works the same for any MCP client: nothing here is specific to one AI.


def authoring_operations() -> dict[str, Any]:
    """Every change you can make to a Mesh project, with its settings and what it does.

    Generated from the engine's own operations, so it is always current. Use the names with
    propose_changes or apply_changes, e.g. {"op": "place_prefab", "prefab": "person", "x": 320, "y": 224}.
    """
    from engine import authoring_session

    return authoring_session.operations()


def read_project(root: str = ".") -> dict[str, Any]:
    """Every room of the project with its objects and map, and its Blender ``models`` (HD-2D structures).

    If Mesh Studio has it open, this is what the person sees right now (unsaved edits included)
    plus a ``revision_id`` to pass to propose_changes as ``base_revision_id`` (``revision`` is its
    number within this Studio session, for showing only). Place a model with
    {"op": "place_structure", "model": "<its id>", "x": ..., "y": ...}; models are imported by the person. A structure
    can rise or slide with a flag: set_structure/place_structure take move={"to": {"up": metres}, "seconds": s, "when": {...}}.
    An object with a ``mesh_name`` is found by that name (a quest, a follower, an arrival spot names it); ``name`` is what people see.
    """
    from engine import authoring_session

    return authoring_session.read_project(root)


def propose_changes(changes: list[dict[str, Any]], title: str = "", base_revision: int | None = None,
                    root: str = ".", request_id: str = "", base_revision_id: str | None = None) -> dict[str, Any]:
    """Propose changes to the project open in Mesh Studio; the person there accepts or rejects them.

    ``changes`` is a list of operations (see authoring_operations). Give ``base_revision_id``: the
    ``revision_id`` from read_project, so Studio can tell your changes from the person's since then: separate edits both
    survive; anything your changes would write over what the person changed since is reported as a
    conflict and nothing is applied, including a value you give that equals what you read (both x
    and y of a move_entity, say). Invalid changes are
    refused at once with the reason. A revision Studio no longer keeps is refused
    (``base_revision_unavailable``: read again), as is one that isn't a revision
    (``invalid_base_revision``) and one read in another Studio session or project
    (``revision_from_another_session``: Studio was closed and opened again since); none is replaced
    by another revision. ``base_revision`` alone (a number: older clients) is refused
    (``revision_id_required``): numbers start again at 0 each time Studio opens the project, so it
    can't say which session it was read in. Leave both out to propose against the project as it is
    now (the proposal's ``base_revision_id`` is then null). At most 20
    proposals wait for the person at once: more are refused (``too_many_pending``) until some are decided.
    Returns ``{ok, proposal_id, proposal{summary, status}}``.
    ``request_id`` (optional; 1-64 letters, digits, ``-``, ``_``): send the same one again to retry safely, e.g. after
    ``outcome_unknown``: it is done at most once (#462 S3).
    """
    from engine import authoring_session

    return authoring_session.propose(root, changes, title=title, base_revision=base_revision, source="an MCP client",
                                     request_id=request_id, base_revision_id=base_revision_id)


def apply_changes(changes: list[dict[str, Any]], root: str = ".", dry_run: bool = False,
                  request_id: str = "") -> dict[str, Any]:
    """Apply changes to the project files (all or nothing), or preview them with ``dry_run``.

    If Mesh Studio has the project open, the changes are proposed there instead: files are never
    written behind the person's back. Returns ``{ok, summary, created, written}`` or a refusal.
    ``request_id`` (optional; 1-64 letters, digits, ``-``, ``_``): for a proposal, send the same one again to retry safely, e.g. after
    ``outcome_unknown``: it is done at most once (#462 S3).
    """
    from engine import authoring_session

    return authoring_session.apply(root, changes, dry_run=dry_run, source="an MCP client", request_id=request_id)


def proposal_status(proposal_id: str, root: str = ".") -> dict[str, Any]:
    """What happened to a proposal: pending, accepted (with the ids it created), rejected or conflict."""
    from engine import authoring_session

    return authoring_session.proposal_status(root, proposal_id)


def withdraw_proposal(proposal_id: str, root: str = ".", request_id: str = "") -> dict[str, Any]:
    """Take back a proposal that is still waiting in Mesh Studio.

    ``request_id`` (optional; 1-64 letters, digits, ``-``, ``_``): send the same one again to retry safely, e.g. after
    ``outcome_unknown``: it is done at most once (#462 S3).
    """
    from engine import authoring_session

    return authoring_session.withdraw(root, proposal_id, request_id=request_id)


def request_status(request_id: str, root: str = ".") -> dict[str, Any]:
    """What became of a change sent to Mesh Studio that answered ``reason: "outcome_unknown"`` (with a ``request_id``).

    ``state``: ``"queued"`` (not started yet), ``"started"`` (running now), ``"finished"`` (``result`` is its answer,
    e.g. a proposal's id) or ``"cancelled"`` (it never ran and never will; nothing changed). Ask this before sending
    the change again, so it isn't done twice. A change Studio answered ``reason: "timeout"`` was cancelled, and is
    safe to send again. Studio remembers ended requests for 10 minutes.
    """
    from engine import authoring_session

    return authoring_session.request_status(root, request_id)


def debug_runtime_snapshot(events: int = 20, root: str = ".") -> dict[str, Any]:
    """What the game running in Mesh Studio's play-test is doing now, read from the running game (not the files).

    ``status`` is ``"playing"`` or ``"not_playing"`` (Studio is editing: nothing runs). While playing:
    ``scene`` (the room running), ``player`` (its position, pixels), ``game_state`` (flags, counters
    and the game's other values: its variables), ``quests`` (each quest's status and stages), ``events`` (the play-test's
    events in order: ``seq``, ``type``, ``entity``, ``payload``; the last ``events``, at most 50) and
    ``diagnostics``: ``items`` are the errors the engine caught since the play-test started, by catch ``site``
    (``count``, ``last_seen``, and the newest one's exception ``type`` and ``message``); ``reported`` is what the
    engine reported since then, newest first (``level``, ``code``, ``message``, ``source``, e.g. a behaviour that
    failed to start: ``behaviours.construction_failed``). ``studio`` is what the
    person has open in the editor, which play-testing never changes. A part the game doesn't have reads
    ``{"available": false, "reason": ...}``. Reading changes nothing. Compare ``events.last_seq`` and
    ``sequence`` between calls to see what happened in between.
    """
    from engine import runtime_debug

    return runtime_debug.request_snapshot(root, events)


def debug_interaction(entity_id: str, root: str = ".") -> dict[str, Any]:
    """Why the player can or can't use one object in Mesh Studio's running play-test, from the running game.

    ``entity_id``: the object's id (a snapshot's ``nearby`` lists them). Returns ``how`` it is used
    (``interact`` or ``touch``), ``available`` (usable now; a touch door: the player is in its doorway, while
    ``touch.on_contact`` says whether walking into it would use it), ``blocking`` (the first condition that
    fails: ``in_room``, ``flag_gate``, ``shown``, ``behaviours``, ``distance``, ``facing``, ``selection``, or a
    touch door's own rules, such as ``triggered_by`` and ``overlapping``), ``observed`` (every condition checked,
    with its values), ``flags`` (their current values), ``flag_sources`` (where the project sets them: dialogue
    choices, SetGameStateOnEvent, quest rewards), ``dialogue`` (a conversation's choices: ``conditions_met`` apart
    from ``selectable_now``, which also needs the choice's node showing; a choice refused for items or a counter lists
    ``items_short`` / ``counters_short``: which, needed, held), ``not_analysed`` (behaviours whose own
    rules aren't explained) and ``possible_causes`` (hypotheses, kept apart from what was observed).
    Reading changes nothing and needs no permission.
    """
    from engine import runtime_diagnose

    return runtime_diagnose.request(root, entity_id)


def debug_inspect(entity_id: str, root: str = ".") -> dict[str, Any]:
    """What one character is doing now in Mesh Studio's running play-test, and why: why an enemy stands still, why a blow missed or
    did nothing, what an attack is about to do. The player can be asked about too.

    ``entity_id``: the object's id (a snapshot's ``nearby`` lists them) or its unique name. Returns ``entity``, ``player_m`` (how far
    the player is, metres), ``waits`` (what stops all of it: paused, game over, hidden, frozen, or "") and ``behaviours``, each with
    ``doing`` in words and its numbers: PatternAttacker and AutoAttack (target, whether it is seen, the blow under way and its time
    left, rests, cooldowns, route, the last blow: whom it ``missed`` and why, why it did ``no_damage``), Health (protections, the last
    5 blows taken: ``came``, ``after_defence``, ``guard``, ``took``; ``at_s`` against the answer's ``now_s``, the game's own clock) and
    FloorRoute. Any other, a game's own too, shows its plain ``fields``. Not in the room: ``in_room`` false, ``why``, what was
    ``observed`` and ``possible_causes``. At most 20 KB. Reading changes nothing and needs no permission.
    """
    from engine import runtime_diagnose

    return runtime_diagnose.request(root, entity_id, "inspect")


def debug_look(width: int = 960, box: list[float] | None = None, picture: bool = True, root: str = ".") -> dict[str, Any]:
    """See the game running in Mesh Studio's play-test: a picture of it as the player sees it, and the same moment in words.

    ``width``: the picture's, 320 to 1280 px (its height follows the game's window). ``box``: only that part of the whole
    picture at ``width``, ``[left, top, right, bottom]`` in its px, as sharp as the game drew it: to read small text or look
    closely at one thing. ``picture=False``: the words alone.

    Returns the image, and ``size`` (its px), ``on_screen`` (the objects in it, nearest the viewer first, at most 40 of
    ``on_screen_total`` and the player always: ``id``, ``name`` as shown, ``game_name`` where quests and events call it
    something else, ``tag``, and ``box``: left, top, right, bottom in this image's px, from its top left; an object may still be
    behind something, and in a 2D room one with a collision shape of its own (``collision_poly``) has that shape's box; an HD-2D
    room's buildings are in the picture only), ``screen`` (``dialogue``, ``messages``, ``panels``), ``game`` (``paused``,
    ``game_over``, ``room_changing``: a door's fade is running, look again in a moment; ``cutscene``), ``scene`` (the room) and
    ``frame_number`` (one more each frame). Only the game itself: nothing of Studio or the desktop. Looking
    changes nothing in the game; the person sees a note that an AI looked. Refused with
    ``not_playing``, ``too_soon`` (four pictures a second at most), ``not_drawn`` (the window isn't drawn, perhaps
    minimised), ``pictures_off`` (the person's choice for this project: the words still work, and only they can change it) and
    ``invalid_box``. ``picture_failed``: why there is no picture beside the words.
    """
    from engine import runtime_debug

    return runtime_debug.request_look(root, width, box, picture)


def look_at_room(room: str = "", at: str | list[float] = "player_start", width: int = 960, box: list[float] | None = None,
                 picture: bool = True, root: str = ".") -> dict[str, Any]:
    """See a room as it is being edited in Mesh Studio, unsaved changes included: a picture through the game's own camera, as a
    player standing there would see it, and the objects on it in words. To check what you built, and before and after a change:
    the same room gives the same picture.

    ``room``: its key or name (``read_project`` lists them); empty: the one open in Studio. ``at``: what the camera looks at:
    ``player_start`` (the room's middle without a player), an object's id or name, a structure's id, or ``[x, y]`` in px.
    ``width``, ``box``, ``picture`` and the image, ``size`` and ``on_screen`` in the answer are as ``debug_look``'s. No HUD, no
    Studio panels, no grid; what the room's flags hide at the start of a game is hidden. ``structures``: an HD-2D room's
    buildings and props in the picture (``id``, ``model``, ``box`` round all of it, so its empty corners too). Also ``revision`` (the project's, as
    ``read_project``) and ``unsaved_changes``; ``hd2d_error``: why an HD-2D room was drawn flat. Nothing is changed, and the
    person sees that an AI looked. Each look halts their Studio for a moment, also with ``picture=False``, so the next one waits
    ten times as long (``too_soon``, ``wait_s``). Refused too with ``playing`` (use ``debug_look``), ``studio_busy`` (the person
    is typing, dragging or moving the view), ``pictures_off`` (as ``debug_look``), ``unknown_room``, ``unknown_place``,
    ``room_refused`` (the room can't be entered: why) and ``not_drawn``.
    """
    from engine import runtime_debug

    spot = at if isinstance(at, str) else ",".join(f"{float(v):g}" for v in at)
    return runtime_debug.request_look(root, width, box, picture, room=(str(room), spot))


def debug_start_playtest(root: str = ".", request_id: str = "") -> dict[str, Any]:
    """Start a play-test in Mesh Studio (as its Play button), if the person allowed AI play-test control.

    Refused with ``playtest_control_off`` until the person turns it on (Studio: AI panel), and with
    ``studio_busy`` while they are typing, dragging or answering a question. Never saves or changes the
    project. Already playing: ``status: "already_playing"``. A room that can't be entered (it isn't valid, or fails
    while it is built): ``play_failed``, with Studio's ``message`` naming the error; Studio is back to editing.
    ``request_id`` (optional; 1-64 letters, digits, ``-``, ``_``): send the same one again to retry safely, e.g. after
    ``outcome_unknown``: it is done at most once (#462 S3).
    """
    from engine import runtime_debug

    return runtime_debug.request_play(root, request_id)


def debug_stop_playtest(root: str = ".", request_id: str = "") -> dict[str, Any]:
    """Stop Mesh Studio's play-test (as its Stop button): back to editing, the project as the person left it.

    Needs the same permission as debug_start_playtest. Not playing: ``status: "not_playing"``. Refused with ``person_playing``
    once the person plays in a play-test you started and may play: they stop it, or click "Let the AI go on".
    ``request_id`` (optional; 1-64 letters, digits, ``-``, ``_``): send the same one again to retry safely, e.g. after
    ``outcome_unknown``: it is done at most once (#462 S3).
    """
    from engine import runtime_debug

    return runtime_debug.request_stop(root, request_id)


def debug_play_action(action: str, direction: str = "", frames: int = 30, choice: int | str | None = None,
                      root: str = ".", request_id: str = "", until: list[str] | None = None, hold: bool = False,
                      look: bool = False) -> dict[str, Any]:
    """Play the running Mesh Studio play-test with the player's own controls, one bounded action at a time.

    ``action``: ``"move"`` (hold ``direction`` up/down/left/right for ``frames``, 1 to 120), ``"interact"``
    (press the interact key: talk to or use what's in front of the player), ``"advance"`` (the next line of a
    conversation), ``"attack"`` (press the attack key once; the game's Combat cooldown and aim apply, so standing
    still it aims as the game aims it, and a defeated enemy is gone from the snapshot's ``nearby``) or
    ``"choose"`` (a conversation's choice: its ``index`` or its exact words, as listed in a
    snapshot's ``dialogue.choices``). The game's rules apply, as for a player. ``"wait"`` presses nothing and lets the game run
    for ``frames`` (1 to 600, 60 a second), also during a conversation, a cutscene or a door's fade.

    ``hold=True`` (any action): the game stands still afterwards, until your next action, so you can look and think as long as
    you need and it is still the same moment; an action without it lets the game run on. ``until`` (``move``, ``wait``): end in
    the frame in which one of these happens: ``"hit"`` (anyone is hit), ``"talk"`` (a conversation opens), ``"room"`` (another
    room is there, its fade over). ``action`` then also has ``stopped_by`` (one of them, or ``time``), the hit's ``event``, and
    ``held``. Only a play-test you started is held (``debug_start_playtest``): once the person plays in it, a running action with
    ``hold`` is cancelled and ``hold`` is refused with ``person_playing`` until they click "Let the AI go on"
    (``debug_stop_playtest`` is refused then too). A hold ends after five minutes without an action.

    ``look=True``: what ``debug_look`` shows after the action, in one call: the image, and its words as ``look`` instead of
    ``snapshot`` (``no_picture``: why there is none, for example because the person turned pictures off). With ``hold`` the
    picture is the moment the game stands still in.

    Returns ``{ok, action{status, before, after, dialogue}, snapshot}``: where the player was and is, the
    conversation now, and a snapshot of the game (``nearby`` lists what's around the player). Refused with
    ``gameplay_control_off`` until the person allows AI play in Studio's AI panel (separate from starting
    play-tests), and with a reason when it doesn't fit (``not_playing``, ``dialogue_open``, ``no_dialogue``,
    ``choice_needed``, ``no_choices``, ``choice_not_available``, ``game_paused``, ``input_locked``,
    ``person_using_controls``, ``action_running``, ``invalid_action``, ``choice_ambiguous`` (two choices have those words:
    use the index), ``panel_open`` (a panel such as the inventory holds the key: a person closes it), ``room_changing``
    (a door's fade is running: wait a moment and try again), ``game_over``, ``no_key``, ``action_not_found``). An action the person interrupts
    (taking back the permission, stopping, pausing) comes back ``cancelled``.
    ``request_id`` (optional; 1-64 letters, digits, ``-``, ``_``): starting the action: send the same one again to retry safely, e.g. after
    ``outcome_unknown``: it is done at most once (#462 S3).
    """
    from engine import runtime_play

    request: dict[str, Any] = {"action": action}
    if action == "move":
        request.update(direction=direction, frames=frames)
    if action == "wait":
        request["frames"] = frames
    if action == "choose":
        request["choice"] = choice
    request.update({"until": until} if until else {}, **({"hold": True} if hold else {}))
    return runtime_play.request_action(root, request, request_id=request_id, look=look)


# The everyday apply_ops operations, on a Mesh Studio project, run through the same validated
# authoring path (and so never overwrite an open Studio's unsaved work). Others keep using AIOps.
_ADAPTED_OPS = {"add_entity_from_prefab", "delete_entity", "set_behaviour_params", "paint_tiles",
                "add_light", "update_light", "delete_light"}


class _RefusedOps(Exception):
    """An apply_ops batch refused before any change was built."""


def _room_path(text: Any, strict: bool = True) -> str:
    """A room's path as the world lists it: ``./`` dropped; a path that climbs out (``../``) is refused, never dropped."""
    path = posixpath.normpath(str(text or "").replace("\\", "/")).removeprefix("./").lstrip("/") if text else ""
    if strict and (path == ".." or path.startswith("../")):
        raise _RefusedOps(f"The path '{text}' is outside the project; nothing was written.")
    return path


# The old quest tools. While Mesh Studio has the project open they are the same operations as Studio's and the AI
# authoring tools (``add_quest``, ``set_quest``, ``remove_quest``), so they are proposed there like the rest; with nothing
# open they still write the quests file themselves (``AIOps``, which uses the same operations).
_QUEST_TOOLS = {"add_quest_definition", "update_quest_definition", "edit_quest", "delete_quest_definition"}
_QUESTS_FILE = "assets/data/quests.json"


def _studio_is_live(root: str) -> bool:
    from engine import authoring_session

    state = authoring_session.studio_state(root)
    return bool(state["state"] == "live" and state["host"] == authoring_session.STUDIO_HOST)


def _quest_changes(op: dict[str, Any], known: set[str]) -> dict[str, Any]:
    """One old quest tool as the authoring change that does it (``known``: the quests there are, kept up to date)."""
    quest_id = op.get("quest_id")
    if not isinstance(quest_id, str) or not quest_id.strip():
        raise _RefusedOps(f"{op['type']} needs a quest_id (the quest's id, as list_quests shows it).")
    quest_id = quest_id.strip()
    if op["type"] == "delete_quest_definition":
        known.discard(quest_id)
        return {"op": "remove_quest", "quest": quest_id}
    if op["type"] == "edit_quest":
        return {"op": "set_quest", "quest": quest_id, "fields": op.get("patch", {})}
    exists = quest_id in known
    known.add(quest_id)
    return ({"op": "set_quest", "quest": quest_id, "fields": op.get("quest", {})} if exists
            else {"op": "add_quest", "quest_id": quest_id, "fields": op.get("quest", {})})


def _studio_changes(operations: list[dict[str, Any]], root: str) -> list[dict[str, Any]] | None:
    """apply_ops operations as authoring changes, if they all target rooms of a Studio project (or are quest tools, while
    Mesh Studio has the project open)."""
    if not operations or not all(isinstance(op, dict) and op.get("type") in _ADAPTED_OPS | _QUEST_TOOLS for op in operations):
        return None
    quest_ops = [op for op in operations if op["type"] in _QUEST_TOOLS]
    if quest_ops and (any(op.get("quests_path", _QUESTS_FILE) != _QUESTS_FILE for op in quest_ops)
                      or not _studio_is_live(root)):
        return None  # (another file, or nothing has the project open: the quests file itself, as before)
    from engine import authoring, authoring_session

    rooms: dict[str, str] = {}
    if len(quest_ops) < len(operations):
        try:
            project = authoring_session.open_project(root)
        except authoring.ChangeError:
            return None
        rooms = {_room_path(path, False): key for key, _label, path in project.rooms()}
    known: set[str] = set()
    if quest_ops:  # (the quests as Studio has them now, unsaved ones included)
        listing = authoring_session.read_project(root)
        if not listing.get("ok"):
            return None
        known = {str(q.get("id")) for q in listing.get("quests") or [] if isinstance(q, dict) and not q.get("readonly")}
    changes: list[dict[str, Any]] = []
    for op in operations:
        if op["type"] in _QUEST_TOOLS:
            changes.append(_quest_changes(op, known))
            continue
        room = rooms.get(_room_path(op.get("scene_path")))
        if room is None:
            return None
        kind = op["type"]
        if kind == "add_entity_from_prefab":
            changes.append({"op": "place_prefab", "room": room, "prefab": op.get("prefab_name"),
                            "x": op.get("x", 0), "y": op.get("y", 0)})
        elif kind == "delete_entity":
            changes.append({"op": "remove_entity", "room": room, "entity_id": op.get("entity_id")})
        elif kind == "set_behaviour_params":
            # (one change, decided when it runs against the room as it is then: it adds the behaviour if missing, and
            # merges objects, as the file path does: `project_ops.set_behaviour_params`)
            changes.append({"op": "set_behaviour_params", "room": room, "entity_id": op.get("entity_id"),
                            "behaviour": op.get("behaviour_name"), "params": op.get("params") or {}})
        elif kind == "add_light":
            light = dict(op.get("light") or {})
            changes.append({"op": "add_light", "room": room, "x": light.pop("x", 0.0), "y": light.pop("y", 0.0),
                            "color": light.pop("color", "#ffddaa"), "radius": light.pop("radius", 160.0)})
            if light:  # the rest as update_light takes it, on the light just added
                changes.append({"op": "set_light", "room": room, "index": f"@{len(changes) - 1}", **light})
        elif kind == "update_light":
            changes.append({"op": "set_light", "room": room, "index": int(op.get("index", 0)), **(op.get("patch") or {})})
        elif kind == "delete_light":
            changes.append({"op": "remove_light", "room": room, "index": int(op.get("index", 0))})
        else:  # paint_tiles: one change per (layer, tile)
            from engine.ai_ops import validate_paint_ops

            cells_in = op.get("ops") or []
            # (out-of-map cells are ignored by project_ops.paint_tiles, so no map bound here)
            error = validate_paint_ops(cells_in)
            if error:
                raise _RefusedOps(error)
            groups: dict[tuple[str, int], list[list[int]]] = {}
            for cell in cells_in:
                groups.setdefault((cell.get("layer", "ground"), cell.get("gid", 0)), []).append(
                    [cell.get("col", 0), cell.get("row", 0)])
            for (layer, gid), cells in groups.items():
                changes.append({"op": "paint_tiles", "room": room, "layer": layer, "cells": cells, "tile": gid})
    return changes


def _apply_ops_through_authoring(operations: list[dict[str, Any]], changes: list[dict[str, Any]],
                                 root: str) -> dict[str, Any]:
    from engine import authoring_session

    outcome = authoring_session.apply(root, changes, source="an MCP client (apply_ops)")
    message = outcome.get("message") or "; ".join(outcome.get("summary") or []) or "applied"
    results: list[dict[str, Any]] = [{"type": op.get("type"), "ok": bool(outcome.get("ok")), "message": message, "data": {}}
                                     for op in operations]
    payload = {"ok": bool(outcome.get("ok")), "results": results, "mode": outcome.get("source") or outcome.get("mode"),
               "authoring": outcome}
    payload["validation"] = {"ok": bool(outcome.get("ok")), "message": "checked by each operation (scene schema)"}
    return payload
