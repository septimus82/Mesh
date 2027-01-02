"""AI-friendly operations layer for Mesh."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from . import json_io
from .prefabs import DEFAULT_PREFAB_PATH, load_prefab_palette

# TD4 L-a: the prefab builder lives in engine.project_ops_base; the same object here, for its importers.
from .project_ops_base import build_prefab_entity_definition as build_prefab_entity_definition
from .project_ops_quests import deep_merge
from .scene_loader import SceneLoader
from .schema_validation import SchemaValidationError


def _cutscene_step_types() -> set[str]:
    """Every step ``type`` ``cutscene.schema.json`` accepts (each step shape's ``type`` const)."""
    schema = _load_json(Path(__file__).with_name("schemas") / "cutscene.schema.json")
    return {str(d["properties"]["type"]["const"]) for d in schema.get("$defs", {}).values()
            if isinstance(d, dict) and "const" in d.get("properties", {}).get("type", {})}


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"File not found: {path}") from exc
    except json.JSONDecodeError as exc:  # pragma: no cover - defensive
        raise ValueError(f"Invalid JSON in {path}: {exc}") from exc


def default_world_path(base_dir: str | Path) -> str:
    """The world file the world ops (and MCP ``read_world``) use when given none: the project's own, ``config.json``'s
    ``world_file`` (TD4 A1), else the older ``worlds/main_world.json``. An unreadable ``config.json`` raises (ValueError):
    no guessing which world to write."""
    path = Path(base_dir) / "config.json"
    config = _load_json(path) if path.is_file() else None
    world_file = config.get("world_file") if isinstance(config, dict) else None
    return str(world_file) if world_file else "worlds/main_world.json"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    json_io.write_json_atomic(path, payload)


_deep_merge = deep_merge  # (the one merge: the editor's and the quest operations')


def _unknown_light_settings(settings: dict[str, Any]) -> str | None:
    """A refusal naming settings a light doesn't have (the canonical set_light's), or None."""
    import inspect

    from . import project_ops as ops

    known = [name for name in inspect.signature(ops.set_light).parameters if name not in ("scene", "index")]
    unknown = sorted(set(settings) - set(known))
    return f"Lights have no setting {', '.join(map(repr, unknown))}. They have: {', '.join(known)}." if unknown else None


def world_scene_paths(base_dir: str | Path, *, existing_only: bool = True, problems: list[str] | None = None) -> list[str]:
    """The room files of the project at ``base_dir`` (relative to it): the rooms of its world (``config.json``'s
    ``world_file``, start room first), then any other ``scenes/*.json``. ``existing_only`` False: a world room whose file
    is missing is listed too (a validation must see it). ``problems``: given a list, a config or world file that exists but
    can't be read is added to it (said, not skipped)."""
    from .project_ops import world_rooms

    base = Path(base_dir)
    rooms: list[str] = []
    reading = "config.json"
    try:
        world_file = json.loads((base / "config.json").read_text(encoding="utf-8")).get("world_file")
        reading = str(world_file)
        world = json.loads((base / str(world_file)).read_text(encoding="utf-8")) if world_file else {}
        rooms = [path for _key, _label, path in world_rooms(world) if path and (not existing_only or (base / path).is_file())]
    except (OSError, ValueError, AttributeError) as exc:  # (no project, or an unreadable one: only scenes/)
        if problems is not None and (base / reading).is_file():
            problems.append(f"{reading} can't be read ({exc}): the world's rooms can't be listed, so none was checked through it.")
    scenes_dir = base / "scenes"
    loose = sorted(path.relative_to(base).as_posix() for path in scenes_dir.glob("*.json")) if scenes_dir.is_dir() else []
    return list(dict.fromkeys(rooms + loose))


def find_prefab_palette_entry(
    palette: list[dict[str, Any]],
    prefab_name: str,
    *,
    include_id: bool = False,
) -> dict[str, Any] | None:
    """Find a prefab palette entry using the same keys as AIOps by default."""
    for entry in palette:
        if not isinstance(entry, dict):
            continue
        if entry.get("display_name") == prefab_name or entry.get("name") == prefab_name:
            return entry
        if include_id and entry.get("id") == prefab_name:
            return entry
    return None


# paint_tiles limits. No engine-wide map-size limit exists; these bound one AI/MCP edit.
# 1024x1024 cells (~1M ints, a few MB of JSON) is far above any shipped map. Used for the
# coordinate bound only when the tilemap's own width/height are unknown.
MAX_PAINT_TILE_COORD = 1024
MAX_PAINT_TILE_OPS = 10_000
# Layers one batch may create (names not already in overrides.layers); each allocates a full layer.
MAX_PAINT_TILE_NEW_LAYERS = 8


def validate_paint_ops(ops: Any, *, known_layers: Any = None, bound_col: int | None = None,
                       bound_row: int | None = None) -> str | None:
    """The refusal message for a ``paint_tiles`` batch, or None if it is valid (shared by the direct and Studio paths).

    ``known_layers`` (existing layer names) enables the new-layer cap; ``bound_*`` (exclusive) the in-map check.
    """
    if not isinstance(ops, list):
        return "paint_tiles ops must be a list"
    if len(ops) > MAX_PAINT_TILE_OPS:
        return f"paint_tiles: {len(ops)} ops exceeds the limit of {MAX_PAINT_TILE_OPS}"
    new_layers: set[str] = set()
    for i, op in enumerate(ops):
        if not isinstance(op, dict):
            return f"paint_tiles op {i}: must be an object"
        name = op.get("layer", "ground")
        if not isinstance(name, str) or not name:
            return f"paint_tiles op {i}: layer={name!r} must be a non-empty string"
        if known_layers is not None and name not in known_layers:
            new_layers.add(name)
            if len(new_layers) > MAX_PAINT_TILE_NEW_LAYERS:
                return (f"paint_tiles op {i}: layer={name!r} would create more than "
                        f"{MAX_PAINT_TILE_NEW_LAYERS} new layers in one batch")
        for key, limit in (("col", bound_col), ("row", bound_row), ("gid", None)):
            val = op.get(key, 0)
            if type(val) is not int or val < 0:
                return f"paint_tiles op {i}: {key}={val!r} must be a non-negative integer"
            if limit is not None and val >= limit:
                return f"paint_tiles op {i}: {key}={val} is outside the map (must be < {limit})"
    return None


@dataclass
class AIOpsResult:
    ok: bool
    message: str
    data: dict[str, Any] | None = None


class AIOps:
    """Small, stable set of scene/content operations for AI tools."""

    def __init__(self, base_dir: str | Path = ".", *, owner: Any = None, bare: bool = False,
                 quest_uses_of: Callable[[Any], list[dict[str, Any]]] | None = None) -> None:
        """``owner``: the ``project_ownership.Ownership`` its caller holds (#462 R4/R5): a file it doesn't cover
        (``Ownership.owns``: outside its project, in a project nested in it, or once that project changed) is
        refused, never read for a write or written. ``bare``: ``base_dir`` is in no Mesh project, so nothing is held
        (#917 T1c-2): a file that is in a project (one nested in the folder) is refused the same way."""
        self.base_dir = Path(base_dir)
        self.owner = owner
        self.quest_uses_of = quest_uses_of  # (what the rooms and templates say of a quest: given by a caller above the core)
        self.bare = bare

    def _contain(self, path: Path, original: str | None) -> Path:
        resolved_base = self.base_dir.resolve()
        resolved_path = path.resolve()
        if not resolved_path.is_relative_to(resolved_base):
            raise ValueError(f"path escapes workspace: {original or path}")
        settings = resolved_base / "config.json"
        if settings.exists() and resolved_path.exists() and resolved_path.samefile(settings):  # (ai_pictures among them)
            raise ValueError("config.json holds the project's settings: a person changes them (in Mesh Studio, or in the file)")
        if self.owner is not None and not self.owner.owns(resolved_path):
            raise ValueError(f"path is in another Mesh project than the one held ({self.owner.root}): {original or path}")
        if self.bare:
            from engine.project_ownership import owner_of  # noqa: PLC0415

            if owner_of(resolved_path) is not None:
                raise ValueError(f"path is in a Mesh project, but {self.base_dir} is in none, so none is held: {original or path}")
        return resolved_path

    # ------------------------------------------------------------------ world helpers
    def _world_path(self, world_path: str | None) -> Path:
        named = world_path or default_world_path(self.base_dir)
        path = Path(named)
        if not path.is_absolute():
            path = self.base_dir / path
        return self._contain(path, named)

    def _load_world_json(self, world_path: str | None) -> tuple[Path, dict[str, Any]]:
        path = self._world_path(world_path)
        payload = _load_json(path)
        if not isinstance(payload, dict):
            raise ValueError(f"World root must be an object: {path}")
        if payload and "scenes" not in payload:
            raise ValueError(f"{path} isn't a world file (it holds no 'scenes'); it was left as it is.")
        payload.setdefault("scenes", {})
        payload.setdefault("links", [])
        return path, payload

    def _save_world_json(self, path: Path, payload: dict[str, Any]) -> None:
        _write_json(path, payload)

    # ------------------------------------------------------------------ scene helpers
    def _scene_path(self, scene_path: str) -> Path:
        path = Path(scene_path)
        if not path.is_absolute():
            path = self.base_dir / path
        return self._contain(path, scene_path)

    def _load_scene(self, scene_path: str) -> tuple[Path, dict[str, Any]]:
        path = self._scene_path(scene_path)
        payload = _load_json(path)
        if not isinstance(payload, dict):
            raise ValueError(f"Scene root must be an object: {path}")
        if "entities" not in payload and payload.keys() & {"quests", "world_file", "scenes", "links", "cutscenes"}:
            raise ValueError(f"{path} isn't a room (it holds {', '.join(sorted(payload))}); it was left as it is.")
        if "entities" not in payload:
            payload["entities"] = []
        return path, payload

    def _save_scene(self, path: Path, payload: dict[str, Any], compact: bool = True) -> None:
        if compact:
            from .scene_serializer import compact_scene_payload
            payload = compact_scene_payload(payload)
        _write_json(path, payload)

    # ------------------------------------------------------------------ cutscene helpers
    def _cutscene_path(self, cutscenes_path: str | None) -> Path:
        path = Path(cutscenes_path or "cutscenes.json")
        if not path.is_absolute():
            path = self.base_dir / path
        return self._contain(path, cutscenes_path)

    def _load_cutscene_store(self, cutscenes_path: str | None) -> tuple[Path, dict[str, Any]]:
        path = self._cutscene_path(cutscenes_path)
        if path.exists():
            raw = _load_json(path)
        else:
            raw = {}
        if isinstance(raw, list):
            payload = {"cutscenes": raw}
        elif isinstance(raw, dict):
            payload = raw
        else:
            raise ValueError(f"Cutscene file must be an object or array: {path}")
        payload.setdefault("cutscenes", [])
        if not isinstance(payload["cutscenes"], list):
            raise ValueError(f"Cutscene file 'cutscenes' must be an array: {path}")
        return path, payload

    @staticmethod
    def _twin_cutscenes(payload: dict[str, Any], cutscene_id: str) -> AIOpsResult | None:
        """The refusal when two cutscenes have the id (which one is meant can't be told; as the quests say it)."""
        twins = sum(1 for e in payload.get("cutscenes") or [] if isinstance(e, dict) and e.get("id") == cutscene_id)
        if twins > 1:
            return AIOpsResult(False, f"{twins} cutscenes are called '{cutscene_id}'; use an id. Nothing was written.")
        return None

    def _cutscene_players(self, cutscene_id: str) -> AIOpsResult | None:
        """The refusal when an object of a room still plays the cutscene (a CutsceneTrigger), naming it; None: none does."""
        root = (self.owner.root if self.owner is not None else self.base_dir).resolve()
        for rel in world_scene_paths(root):
            try:
                room = json.loads((root / rel).read_text(encoding="utf-8"))
                for entity in room.get("entities") or []:
                    config = (entity.get("behaviour_config") or {}).get("CutsceneTrigger") or {}
                    if "CutsceneTrigger" in (entity.get("behaviours") or []) and config.get("cutscene_id") == cutscene_id:
                        return AIOpsResult(False, f"Cutscene '{cutscene_id}' is still played by {entity.get('name') or entity.get('id')} "
                                                  f"(CutsceneTrigger) in {rel}. It wasn't removed: change that object first.")
            except (OSError, ValueError, AttributeError):
                return AIOpsResult(False, f"{rel} can't be read, so it can't be told whether it plays '{cutscene_id}'. Nothing was removed.")
        return None

    def _save_cutscene_store(self, path: Path, payload: dict[str, Any]) -> None:
        _write_json(path, payload)

    def _cutscene_refusal(self, path: Path, payload: dict[str, Any]) -> AIOpsResult | None:
        """The refusal for a cutscene document the game couldn't load (``cutscene.schema.json``, as
        ``CutsceneController.load_from_file`` checks it), or None. Checked before writing: refused, nothing is written
        (#642: a write that reported success made the project unable to start)."""
        from .schema_validation import SchemaValidationError, validate

        try:
            validate(payload, "cutscene.schema.json", path.relative_to(self.base_dir.resolve()).as_posix())
        except SchemaValidationError as exc:
            # (#676: a step of an unknown type fails every step shape, and the schema's own message names a field of
            # one of them, e.g. "'duration' is a required property": say the type instead)
            unknown = sorted({str(step.get("type")) for entry in payload.get("cutscenes") or [] if isinstance(entry, dict)
                              for step in entry.get("steps") or [] if isinstance(step, dict)} - _cutscene_step_types())
            if unknown:
                exc.message = (f"unknown step type {', '.join(map(repr, unknown))} "
                               f"(known: {', '.join(sorted(_cutscene_step_types()))})")
            return AIOpsResult(False, f"Refused, nothing written: {exc} (list_op_types gives each step type's fields)")
        return None

    # ------------------------------------------------------------------ operations
    def create_scene(self, name: str, template: str = "empty") -> AIOpsResult:
        from .tooling_runtime import scaffold

        scene_name = name if name.endswith(".json") else f"{name}.json"
        requested = Path(scene_name) if Path(scene_name).is_absolute() else self.base_dir / scene_name
        # The requested entry itself, in its folder inside the workspace: never where a link there points (resolving
        # the whole path made a broken link's destination the target, and the scene was written through the link).
        path = self._contain(requested.parent, scene_name) / requested.name
        if os.path.lexists(path):  # (F14: never taken for a scene just made, and never replaced)
            what = "a link" if path.is_symlink() else "a folder" if path.is_dir() else "a scene file"
            return AIOpsResult(False, f"Scene '{scene_name}' wasn't created: there is already {what} at {path}, "
                                      "left as it is. Choose another name (or read and edit that scene instead).",
                               {"path": str(path), "reason": "already_exists"})
        templates = scaffold.list_scene_template_names()
        if template not in templates:
            return AIOpsResult(False, f"Scene '{scene_name}' wasn't created: there is no scene template '{template}' "
                                      f"(templates: {', '.join(templates)}).",
                               {"path": str(path), "reason": "unknown_template"})
        if not scaffold.create_scene(str(path), template_name=template):
            if os.path.lexists(path):  # (something was put there meanwhile: left as it is, never taken as created)
                return AIOpsResult(False, f"Scene '{scene_name}' wasn't created: something appeared at {path} while "
                                          "it was being created, and was left as it is. Choose another name.",
                                   {"path": str(path), "reason": "already_exists"})
            return AIOpsResult(False, f"Scene '{scene_name}' wasn't created: writing {path} failed; see the log. "
                                      "Nothing else was changed.",
                               {"path": str(path), "reason": "write_failed"})
        return AIOpsResult(True, f"Created scene '{scene_name}'")

    @contextmanager
    def _in_project(self) -> Iterator[None]:
        """Inside, the files a room names (prefabs, pictures, models) are read from THIS project, as its game reads them,
        not from the project the process's working folder is in (an MCP tool is given a ``root``)."""
        from . import project_context  # noqa: PLC0415
        from .paths import project_content_roots, using_content_roots  # noqa: PLC0415

        base = self.base_dir.resolve()
        with project_context.editing(base), using_content_roots(project_content_roots(base)):
            from .prefabs import reload_from_disk  # noqa: PLC0415

            try:
                reload_from_disk()  # (a long-running server: the prefab file as it is now, not as it was first read)
            except (SchemaValidationError, ValueError, OSError):
                pass  # (a damaged prefab file: said where a prefab object is changed; plain objects still work)
            yield

    def add_entity_from_prefab(
        self,
        scene_path: str,
        prefab_name: str,
        x: float,
        y: float,
        *,
        prefab_path: Optional[str] = None,
    ) -> AIOpsResult:
        scene_file, scene = self._load_scene(scene_path)
        # No path: the project's prefab catalogue (an empty path would name the project folder itself)
        # (no path: THIS project's catalogue, whatever the working folder is)
        if prefab_path:  # (a relative path is this project's, not the working folder's)
            prefab_path = str(self.base_dir.resolve() / prefab_path)
        palette = load_prefab_palette(prefab_path or str(self.base_dir.resolve() / DEFAULT_PREFAB_PATH), strict=False)
        match = find_prefab_palette_entry(palette, prefab_name)
        if match is None and prefab_path:
            try:
                raw = _load_json(Path(prefab_path))
                if isinstance(raw, list):
                    match = find_prefab_palette_entry(raw, prefab_name)
            except Exception:
                match = None
        if match is None:
            return AIOpsResult(False, f"Prefab '{prefab_name}' not found")
        entity_def = build_prefab_entity_definition(match, prefab_name, x, y, scene)
        scene.setdefault("entities", []).append(entity_def)
        self._save_scene(scene_file, scene)
        return AIOpsResult(True, f"Added prefab '{prefab_name}' to {scene_path}", {"entity_name": entity_def["name"]})

    def _edit_scene(self, scene_path: str, change: Callable[[dict[str, Any]], dict[str, Any]], done: str,
                    data: Callable[[dict[str, Any]], dict[str, Any]] | None = None) -> AIOpsResult:
        """One edit of one scene file through the canonical, validated operations (``project_ops``, as Mesh
        Studio and the authoring API use): the same result and the same refusals whoever asks."""
        from . import project_ops as ops

        scene_file, scene = self._load_scene(scene_path)
        if any(isinstance(e, dict) and not e.get("id") for e in ops.entities(scene)):
            scene = ops.ensure_entity_ids(scene, scene_file.stem)  # older scenes: objects are edited by id
        try:
            with self._in_project():  # (a prefab's values are this project's, whatever the working folder is)
                out = change(scene)
        except (ops.OpError, TypeError) as exc:
            return AIOpsResult(False, str(exc))
        except SchemaValidationError as exc:  # (a damaged prefab file: said, not raised)
            return AIOpsResult(False, f"assets/prefabs.json can't be read, so no object of a prefab can be changed: {exc}")
        self._save_scene(scene_file, out)
        return AIOpsResult(True, done, data(out) if data else {})

    def delete_entity(self, scene_path: str, entity_id: str) -> AIOpsResult:
        from . import project_ops as ops

        return self._edit_scene(scene_path, lambda s: ops.remove_entity(s, ops.entity_ref(s, entity_id)),
                                f"Deleted entity '{entity_id}'")

    def set_behaviour_params(
        self,
        scene_path: str,
        entity_id: str,
        behaviour_name: str,
        params: dict[str, Any],
    ) -> AIOpsResult:
        """Give the object the behaviour if it lacks it, then set each param. An object value is merged into the
        current one (so a partial dialogue patch keeps the rest): ``project_ops.set_behaviour_params``, the one
        change Mesh Studio's proposals and ``apply_changes`` run too."""
        from . import project_ops as ops

        def change(scene: dict[str, Any]) -> dict[str, Any]:
            target = ops.entity_ref(scene, entity_id)
            if ops.find_entity(scene, target).get("prefab_id") == ops.PLAYER_PREFAB:
                raise ops.OpError("The player is shared by every room, and a room file only says where it starts: this "
                                  "operation would write over its behaviours there. Change the player with apply_changes "
                                  "(set_behaviour_params, add_behaviour on its id), which edits the shared player.")
            return ops.set_behaviour_params(scene, target, behaviour_name, params or {})

        return self._edit_scene(scene_path, change, f"Updated {behaviour_name} on '{entity_id}'")

    def edit_dialogue(self, scene_path: str, entity_id: str, patch: dict[str, Any]) -> AIOpsResult:
        return self.set_behaviour_params(scene_path, entity_id, "Dialogue", {"dialogue": patch})

    @staticmethod
    def _quest_index(quests: Any) -> tuple[dict[str, int] | None, str]:
        """For a list-form ``quests`` (a form the runtime loader accepts): ``({id: position}, "")``, else ``(None, why)``."""
        index: dict[str, int] = {}
        for position, entry in enumerate(quests):
            entry_id = entry.get("id") if isinstance(entry, dict) else None
            if not isinstance(entry_id, str) or not entry_id.strip():
                return None, f"quests entry {position} is not an object with an id; refusing to touch quests.json"
            if entry_id in index:
                return None, f"quests.json has duplicate quest id '{entry_id}'; refusing to touch it"
            index[entry_id] = position
        return index, ""

    @staticmethod
    def _quest_refusal(payload: Any, quest_id: str) -> AIOpsResult | None:
        """Why the quests file can't have the quest ``quest_id`` edited or removed (None: it can): not an object holding quests,
        a list with an entry that has no id or two with one, or no such quest. The shared operations
        (``engine.project_ops_quests``) do the editing; these are the old tools' own refusals, kept as they were."""
        from . import project_ops as ops  # noqa: PLC0415

        quests = payload.get("quests") if isinstance(payload, dict) else None
        if isinstance(quests, list):
            index, why = AIOps._quest_index(quests)
            if index is None:
                return AIOpsResult(False, why)
        elif not isinstance(quests, dict):
            return AIOpsResult(False, "quests.json missing quests object")
        try:
            ops.find_quest(payload, quest_id, by_key=True)
        except ops.OpError as err:
            return AIOpsResult(False, str(err) if not str(quest_id or "").strip() else f"Quest '{quest_id}' not found")
        return None

    @staticmethod
    def _quest_ref(payload: Any, quest_id: str) -> str:
        """The id of the quest ``quest_id`` names, found by ``ops.find_quest`` (the id decides; the name an object holding
        quests by id gives it only when no quest has that id; never a title), else ``quest_id``."""
        from . import project_ops as ops  # noqa: PLC0415

        try:
            return ops.find_quest(payload, quest_id, by_key=True)[0]
        except ops.OpError:
            return quest_id

    def edit_quest(self, quest_id: str, patch: dict[str, Any], quests_path: str = "assets/data/quests.json") -> AIOpsResult:
        from . import project_ops as ops  # noqa: PLC0415

        path = self._scene_path(quests_path)
        payload = _load_json(path)
        refused = self._quest_refusal(payload, quest_id)
        if refused is not None:
            return refused
        try:  # (the one operation Studio and the AI tools use: a reward the game would drop is refused there, #755)
            edited = ops.set_quest_in(payload, self._quest_ref(payload, quest_id), fields=patch)
        except ops.OpError as err:
            return AIOpsResult(False, str(err))
        _write_json(path, edited)
        return AIOpsResult(True, f"Updated quest '{quest_id}'")

    def add_or_update_quest_definition(
        self,
        quest_id: str,
        quest_data: dict[str, Any],
        quests_path: str = "assets/data/quests.json",
    ) -> AIOpsResult:
        from . import project_ops as ops  # noqa: PLC0415

        path = self._scene_path(quests_path)
        # A project's first quest makes its quest list (#655); new projects have none.
        payload = _load_json(path) if os.path.lexists(path) else {"quests": []}
        if not isinstance(payload, dict):
            return AIOpsResult(False, "quests root must be an object")
        if not str(quest_id or "").strip():
            return AIOpsResult(False, "A quest is named by its id: none was given.")
        if payload and "quests" not in payload:
            return AIOpsResult(False, f"{quests_path} isn't a quests file (it holds no 'quests'); it was left as it is.")
        payload.setdefault("quests", {})
        quests = payload["quests"]
        if isinstance(quests, list):  # the runtime loads a list of {"id": ...} too: keep it a list
            index, why = self._quest_index(quests)
            if index is None:
                return AIOpsResult(False, why)
        elif not isinstance(quests, dict):
            return AIOpsResult(False, "quests must be an object or a list; refusing to touch quests.json")
        try:  # (the one operation Studio and the AI tools use: it adds the quest, or merges into the one that has the id)
            ref = self._quest_ref(payload, quest_id)
            if any(found == ref for found, _key, _entry in ops.quests_of(payload)):
                upserted = ops.set_quest_in(payload, ref, fields=quest_data)
            else:
                upserted = ops.add_quest_to(payload, quest_id=quest_id, fields=quest_data)[0]
        except ops.OpError as err:
            return AIOpsResult(False, str(err))
        _write_json(path, upserted)
        return AIOpsResult(True, f"Upserted quest '{quest_id}'")

    def _quest_uses(self, payload: Any, quests_path: str) -> list[dict[str, Any]]:
        """Where the project's rooms and templates name a quest (what ``Studio`` checks before it removes one); none for
        another quests file or a folder that isn't a project."""
        root = (self.owner.root if self.owner is not None else self.base_dir).resolve()  # (a root inside a project: the project)
        given, own = self._scene_path(quests_path), root / "assets" / "data" / "quests.json"
        if given != own.resolve() and not (given.exists() and own.exists() and os.path.samefile(given, own)):
            try:  # (a pack's own quests file is read by the game as the project's is: its quests are looked for too)
                parts = given.relative_to(root).parts
            except ValueError:
                parts = ()
            if not (len(parts) == 5 and parts[0] == "packs" and parts[2:] == ("assets", "data", "quests.json")):
                return []  # (another file: the resolved files are compared, not how the path was written)
        return self.quest_uses_of(payload) if self.quest_uses_of is not None else []

    def delete_quest_definition(self, quest_id: str, quests_path: str = "assets/data/quests.json") -> AIOpsResult:
        from . import project_ops as ops  # noqa: PLC0415

        path = self._scene_path(quests_path)
        payload = _load_json(path)
        refused = self._quest_refusal(payload, quest_id)
        if refused is not None:
            return refused
        try:  # (what still names the quest refuses, as it does in Studio: an object, an event filter, a step, an answer)
            ref = self._quest_ref(payload, quest_id)
            deleted = ops.find_quest(payload, ref)[2]
            removed = ops.remove_quest_from(payload, ref, self._quest_uses(payload, quests_path))
        except ops.OpError as err:
            return AIOpsResult(False, str(err))
        _write_json(path, removed)
        return AIOpsResult(True, f"Deleted quest '{quest_id}'", {"deleted": deleted})

    # --- world -------------------------------------------------------
    def add_world_scene(
        self,
        scene_key: str,
        path: str,
        *,
        world_path: str | None = None,
        label: str | None = None,
        tags: list[str] | None = None,
    ) -> AIOpsResult:
        world_file, world = self._load_world_json(world_path)
        scenes = world.setdefault("scenes", {})
        held = scenes.get(scene_key)
        if isinstance(held, dict) and held.get("path") != path:
            return AIOpsResult(False, f"The world already has a scene '{scene_key}' (path {held.get('path')}); it was left as it is.")
        if isinstance(held, dict) and label is not None and label != held.get("label"):
            return AIOpsResult(False, f"The world already has a scene '{scene_key}' labelled '{held.get('label')}'; it was left as it is "
                                      "(to rename a room, rename it in Studio).")
        if isinstance(held, dict):
            return AIOpsResult(True, f"World scene '{scene_key}' is already there", {"scene_key": scene_key, "world_path": str(world_file)})
        if self._scene_path(path).exists():
            self._load_scene(path)  # (a file that isn't a room, config.json among them, is refused as by the room's own operations)
        scenes[scene_key] = {
            "path": path,
            "label": label or scene_key,
            "tags": tags or [],
        }
        self._save_world_json(world_file, world)
        return AIOpsResult(True, f"Added world scene '{scene_key}'", {"scene_key": scene_key, "world_path": str(world_file)})

    def link_world_scenes(
        self,
        from_key: str,
        to_key: str,
        *,
        world_path: str | None = None,
        via: str | None = None,
        bidirectional: bool = True,
    ) -> AIOpsResult:
        world_file, world = self._load_world_json(world_path)
        links = world.setdefault("links", [])
        if not isinstance(links, list):
            links = []
            world["links"] = links

        def _append(a: str, b: str, v: str | None) -> None:
            links.append({"from": a, "to": b, "via": v})

        _append(from_key, to_key, via)
        if bidirectional:
            _append(to_key, from_key, via)
        self._save_world_json(world_file, world)
        unknown = [k for k in (from_key, to_key) if k not in (world.get("scenes") or {})]
        warning = "".join(f" Warning: the world has no scene '{k}'." for k in unknown)
        return AIOpsResult(True, f"Linked {from_key}->{to_key}{warning}", {"world_path": str(world_file)})

    def set_world_start(
        self,
        *,
        world_path: str | None = None,
        start_scene: str | None = None,
        start_spawn: str | None = None,
    ) -> AIOpsResult:
        """The world's start room (one it lists, by ``project_ops.set_start_room``'s rule and message; an unlisted
        room writes nothing; ``""`` clears it) and start spawn; ``None`` leaves either as it is."""
        from . import project_ops as ops

        world_file, world = self._load_world_json(world_path)
        if start_scene == "":
            world["start_scene"] = ""  # cleared: the world's "start" tag or config.json decides, as before
        elif start_scene is not None:
            try:
                world = ops.set_start_room(world, start_scene)
            except ops.OpError as exc:
                return AIOpsResult(False, str(exc))
        if start_spawn is not None:
            world["start_spawn"] = start_spawn
        self._save_world_json(world_file, world)
        return AIOpsResult(True, "Updated world start scene", {"world_path": str(world_file)})

    def paint_tiles(self, scene_path: str, ops: list[dict[str, Any]]) -> AIOpsResult:
        scene_file, scene = self._load_scene(scene_path)
        tilemap = scene.setdefault("tilemap", {})
        if not isinstance(tilemap, dict):
            return AIOpsResult(False, "tilemap must be an object")
        overrides = tilemap.setdefault("overrides", {})
        if not isinstance(overrides, dict):
            tilemap["overrides"] = {}
            overrides = tilemap["overrides"]
        layers = overrides.setdefault("layers", {})
        if not isinstance(layers, dict):
            overrides["layers"] = {}
            layers = overrides["layers"]

        # Determine map dimensions from the tilemap file if present.
        width = height = None
        map_path = tilemap.get("path")
        if isinstance(map_path, str):
            resolved = (scene_file.parent / map_path).resolve()
            try:
                map_json = _load_json(resolved)
                width = int(map_json.get("width", 0)) or None
                height = int(map_json.get("height", 0)) or None
            except Exception as exc:  # noqa: BLE001  # REASON: map dimension inference warning fallback
                if not getattr(self, "_mesh_paint_tiles_map_dim_error_logged", False):
                    print(f"[Mesh][AIOps] WARNING: Failed to infer map dimensions from '{resolved}': {exc}")
                    setattr(self, "_mesh_paint_tiles_map_dim_error_logged", True)

        # Validate the whole batch before touching anything: a bad op refuses all of it.
        error = validate_paint_ops(
            ops, known_layers=layers,
            bound_col=width if width and height else MAX_PAINT_TILE_COORD,
            bound_row=height if width and height else MAX_PAINT_TILE_COORD)
        if error:
            return AIOpsResult(False, error)

        for op in ops:
            layer = op.get("layer", "ground")
            col = op.get("col", 0)
            row = op.get("row", 0)
            gid = op.get("gid", 0)
            data = layers.get(layer)
            if not isinstance(data, list):
                # Build a new layer sized by known map dims or minimal required size
                w = width or (col + 1)
                h = height or (row + 1)
                size = max(1, w * h)
                data = [0] * size
                layers[layer] = data
            if width and height:
                size = width * height
                if len(data) < size:
                    data.extend([0] * (size - len(data)))
                index = row * width + col
            else:
                # Best-effort: infer width from current data length if square-ish
                inferred_width = int((len(data) ** 0.5)) or (col + 1)
                inferred_width = max(inferred_width, col + 1)
                needed = inferred_width * (row + 1)
                if len(data) < needed:
                    data.extend([0] * (needed - len(data)))
                index = row * inferred_width + col
            if index >= len(data):
                data.extend([0] * (index - len(data) + 1))
            data[index] = gid

        self._save_scene(scene_file, scene)
        return AIOpsResult(True, f"Painted {len(ops)} tile op(s)")

    # --- lights ------------------------------------------------------
    def add_light(self, scene_path: str, light: dict[str, Any]) -> AIOpsResult:
        """A point light; settings beyond position, size and colour as ``update_light`` takes them."""
        from . import project_ops as ops

        rest = {k: v for k, v in light.items() if k not in ("x", "y", "radius", "color")}
        if unknown := _unknown_light_settings(rest):
            return AIOpsResult(False, unknown)

        def change(scene: dict[str, Any]) -> dict[str, Any]:
            out, index = ops.add_light(scene, float(light.get("x", 0.0)), float(light.get("y", 0.0)),
                                       color=light.get("color", "#ffddaa"), radius=light.get("radius", 160.0))
            return ops.set_light(out, index, **rest) if rest else out

        return self._edit_scene(scene_path, change, "Added light", lambda s: {
            "index": len(s["lights"]) - 1, "light": s["lights"][-1]})

    def update_light(self, scene_path: str, index: int, patch: dict[str, Any]) -> AIOpsResult:
        from . import project_ops as ops

        if unknown := _unknown_light_settings(patch):
            return AIOpsResult(False, unknown)

        return self._edit_scene(scene_path, lambda s: ops.set_light(s, index, **patch), f"Updated light {index}",
                                lambda s: {"index": index, "light": s["lights"][index]})

    def delete_light(self, scene_path: str, index: int) -> AIOpsResult:
        from . import project_ops as ops

        _scene_file, before = self._load_scene(scene_path)
        lights = ops.lights(before)
        deleted = lights[index] if 0 <= index < len(lights) else None
        return self._edit_scene(scene_path, lambda s: ops.remove_light(s, index), f"Deleted light {index}",
                                lambda _s: {"deleted": deleted, "index": index})

    # ------------------------------------------------------------------ cutscene operations
    def add_or_update_cutscene(
        self,
        cutscene_id: str,
        steps: list[dict[str, Any]] | None = None,
        *,
        cutscenes_path: str | None = None,
    ) -> AIOpsResult:
        path, payload = self._load_cutscene_store(cutscenes_path)
        if (twins := self._twin_cutscenes(payload, cutscene_id)) is not None:
            return twins
        steps = steps or []
        cutscene_list = payload.setdefault("cutscenes", [])
        verb = "Added"
        for entry in cutscene_list:
            if isinstance(entry, dict) and entry.get("id") == cutscene_id:
                entry["steps"] = steps
                verb = "Updated"
                break
        else:
            cutscene_list.append({"id": cutscene_id, "steps": steps})
        refusal = self._cutscene_refusal(path, payload)
        if refusal is not None:
            return refusal
        self._save_cutscene_store(path, payload)
        return AIOpsResult(True, f"{verb} cutscene '{cutscene_id}'", {"id": cutscene_id})

    def delete_cutscene(self, cutscene_id: str, *, cutscenes_path: str | None = None) -> AIOpsResult:
        path, payload = self._load_cutscene_store(cutscenes_path)
        if (twins := self._twin_cutscenes(payload, cutscene_id)) is not None:
            return twins
        cutscene_list = payload.get("cutscenes") or []
        for idx, entry in enumerate(cutscene_list):
            if isinstance(entry, dict) and entry.get("id") == cutscene_id:
                if (playing := self._cutscene_players(cutscene_id)) is not None:
                    return playing
                deleted = cutscene_list.pop(idx)
                self._save_cutscene_store(path, payload)
                return AIOpsResult(True, f"Deleted cutscene '{cutscene_id}'", {"deleted": deleted})
        return AIOpsResult(False, f"Cutscene '{cutscene_id}' not found")

    def insert_cutscene_step(
        self,
        cutscene_id: str,
        step: dict[str, Any],
        *,
        index: int | None = None,
        cutscenes_path: str | None = None,
    ) -> AIOpsResult:
        path, payload = self._load_cutscene_store(cutscenes_path)
        if (twins := self._twin_cutscenes(payload, cutscene_id)) is not None:
            return twins
        cutscene = self._find_cutscene(payload, cutscene_id)
        if cutscene is None:
            return AIOpsResult(False, f"Cutscene '{cutscene_id}' not found")
        steps = cutscene.setdefault("steps", [])
        if not isinstance(steps, list):
            return AIOpsResult(False, f"Cutscene '{cutscene_id}' steps must be a list")
        if "type" not in step:
            return AIOpsResult(False, "Step must include 'type'")
        insert_at = len(steps) if index is None else max(0, min(int(index), len(steps)))
        steps.insert(insert_at, step)
        refusal = self._cutscene_refusal(path, payload)
        if refusal is not None:
            return refusal
        self._save_cutscene_store(path, payload)
        return AIOpsResult(True, f"Inserted step at {insert_at}", {"index": insert_at, "step": step})

    def update_cutscene_step(
        self,
        cutscene_id: str,
        index: int,
        patch: dict[str, Any],
        *,
        cutscenes_path: str | None = None,
    ) -> AIOpsResult:
        path, payload = self._load_cutscene_store(cutscenes_path)
        if (twins := self._twin_cutscenes(payload, cutscene_id)) is not None:
            return twins
        cutscene = self._find_cutscene(payload, cutscene_id)
        if cutscene is None:
            return AIOpsResult(False, f"Cutscene '{cutscene_id}' not found")
        steps = cutscene.get("steps")
        if not isinstance(steps, list):
            return AIOpsResult(False, f"Cutscene '{cutscene_id}' steps must be a list")
        if index < 0 or index >= len(steps):
            return AIOpsResult(False, f"Step index {index} out of range")
        target = steps[index]
        if not isinstance(target, dict):
            return AIOpsResult(False, f"Step at {index} is not an object")
        target.update(patch)
        refusal = self._cutscene_refusal(path, payload)
        if refusal is not None:
            return refusal
        self._save_cutscene_store(path, payload)
        return AIOpsResult(True, f"Updated step {index}", {"index": index, "step": target})

    def delete_cutscene_step(
        self,
        cutscene_id: str,
        index: int,
        *,
        cutscenes_path: str | None = None,
    ) -> AIOpsResult:
        path, payload = self._load_cutscene_store(cutscenes_path)
        if (twins := self._twin_cutscenes(payload, cutscene_id)) is not None:
            return twins
        cutscene = self._find_cutscene(payload, cutscene_id)
        if cutscene is None:
            return AIOpsResult(False, f"Cutscene '{cutscene_id}' not found")
        steps = cutscene.get("steps")
        if not isinstance(steps, list):
            return AIOpsResult(False, f"Cutscene '{cutscene_id}' steps must be a list")
        if index < 0 or index >= len(steps):
            return AIOpsResult(False, f"Step index {index} out of range")
        deleted = steps.pop(index)
        self._save_cutscene_store(path, payload)
        return AIOpsResult(True, f"Deleted step {index}", {"deleted": deleted, "index": index})

    def _find_cutscene(self, payload: dict[str, Any], cutscene_id: str) -> dict[str, Any] | None:
        cutscene_list = payload.get("cutscenes") or []
        for entry in cutscene_list:
            if isinstance(entry, dict) and entry.get("id") == cutscene_id:
                return entry
        return None

    def run_validation(self, scene_path: str | None = None) -> AIOpsResult:
        """The room at ``scene_path`` and the project's ``cutscenes.json`` (if it has one, #642); with no ``scene_path``,
        every room of the project's world (a listed room whose file is missing is an error) and its cutscenes. ``data.
        checked`` lists the rooms looked at. When nothing could be checked it is not ok: it says so."""
        from .schema_validation import SchemaValidationError, validate

        errors: list[str] = []
        warnings: list[str] = []
        cutscenes = self.base_dir / "cutscenes.json"
        has_cutscenes = cutscenes.is_file()
        if has_cutscenes:
            try:
                validate(_load_json(cutscenes), "cutscene.schema.json", "cutscenes.json")
            except (SchemaValidationError, ValueError) as exc:
                errors.append(str(exc))
        rooms = [scene_path] if scene_path is not None else world_scene_paths(self.base_dir, existing_only=False, problems=errors)
        if not rooms and not has_cutscenes:
            return AIOpsResult(False, f"Nothing was checked: no room was given and {self.base_dir.resolve()} has no rooms "
                                      "(a world's, or scenes/*.json) and no cutscenes.json. " + " ".join(errors),
                               {"errors": errors, "warnings": [], "checked": []})
        for room in rooms:  # (the room of THIS project, its files read as its game reads them, from any folder)
            where = "" if scene_path is not None else f"{room}: "
            path = self.base_dir.resolve() / room
            try:
                root_is_object = not path.is_file() or isinstance(json.loads(path.read_text(encoding="utf-8")), dict)
            except (OSError, ValueError):
                root_is_object = True  # (the loader says what is wrong with it)
            if not root_is_object:
                errors.append(f"{where}Scene root must be a JSON object (dictionary)")
                continue
            with self._in_project():
                report = SceneLoader().validate_scene_file(str(path))
            errors += [where + e for e in report.errors]
            warnings += [where + w for w in report.warnings]
            try:  # (a quest nobody has: said, as an item nobody has is)
                from .project_ops_quests import missing_quest_warnings  # noqa: PLC0415

                warnings += [where + w for w in missing_quest_warnings(self.base_dir.resolve(), json.loads(path.read_text(encoding="utf-8")), path.stem)]
            except (OSError, ValueError, AttributeError):
                pass  # (a room that can't be read, or isn't an object: the loader's report above says so)
        ok = not errors
        message = (f"ok ({len(rooms)} room(s) checked)" if scene_path is None else "ok") if ok else f"{len(errors)} error(s)"
        return AIOpsResult(ok, message, {"errors": errors, "warnings": warnings, "checked": rooms})

    # ------------------------------------------------------------------ job runner
    def apply_job(self, job_payload: dict[str, Any]) -> dict[str, Any]:
        operations = job_payload.get("operations")
        if not isinstance(operations, list):
            raise ValueError("job.operations must be a list")
        results: list[dict[str, Any]] = []
        overall_ok = True
        for op in operations:
            if not isinstance(op, dict) or "type" not in op:
                results.append({"ok": False, "message": "Operation missing type"})
                overall_ok = False
                continue
            op_type = str(op["type"])
            try:
                if op_type == "create_scene":
                    res = self.create_scene(op["name"], op.get("template", "empty"))
                elif op_type == "add_entity_from_prefab":
                    res = self.add_entity_from_prefab(
                        op["scene_path"],
                        op["prefab_name"],
                        op.get("x", 0),
                        op.get("y", 0),
                        prefab_path=op.get("prefab_path"),
                    )
                elif op_type == "delete_entity":
                    res = self.delete_entity(op["scene_path"], op["entity_id"])
                elif op_type == "set_behaviour_params":
                    res = self.set_behaviour_params(
                        op["scene_path"],
                        op["entity_id"],
                        op["behaviour_name"],
                        op.get("params", {}),
                    )
                elif op_type == "edit_dialogue":
                    res = self.edit_dialogue(op["scene_path"], op["entity_id"], op.get("patch", {}))
                elif op_type == "edit_quest":
                    res = self.edit_quest(op["quest_id"], op.get("patch", {}), quests_path=op.get("quests_path", "assets/data/quests.json"))
                elif op_type == "add_quest_definition":
                    res = self.add_or_update_quest_definition(
                        op["quest_id"],
                        op.get("quest", {}),
                        quests_path=op.get("quests_path", "assets/data/quests.json"),
                    )
                elif op_type == "update_quest_definition":
                    res = self.add_or_update_quest_definition(
                        op["quest_id"],
                        op.get("quest", {}),
                        quests_path=op.get("quests_path", "assets/data/quests.json"),
                    )
                elif op_type == "delete_quest_definition":
                    res = self.delete_quest_definition(op["quest_id"], quests_path=op.get("quests_path", "assets/data/quests.json"))
                elif op_type == "paint_tiles":
                    res = self.paint_tiles(op["scene_path"], op.get("ops", []))
                elif op_type == "add_light":
                    res = self.add_light(op["scene_path"], op.get("light", {}))
                elif op_type == "update_light":
                    res = self.update_light(op["scene_path"], int(op.get("index", 0)), op.get("patch", {}))
                elif op_type == "delete_light":
                    res = self.delete_light(op["scene_path"], int(op.get("index", 0)))
                elif op_type == "run_validation":
                    res = self.run_validation(op.get("scene_path"))
                elif op_type == "add_world_scene":
                    res = self.add_world_scene(
                        op["scene_key"],
                        op["path"],
                        world_path=op.get("world_path"),
                        label=op.get("label"),
                        tags=op.get("tags"),
                    )
                elif op_type == "link_world_scenes":
                    res = self.link_world_scenes(
                        op["from_key"],
                        op["to_key"],
                        world_path=op.get("world_path"),
                        via=op.get("via"),
                        bidirectional=op.get("bidirectional", True),
                    )
                elif op_type == "set_world_start":
                    res = self.set_world_start(
                        world_path=op.get("world_path"),
                        start_scene=op.get("start_scene"),
                        start_spawn=op.get("start_spawn"),
                    )
                elif op_type == "add_cutscene":
                    res = self.add_or_update_cutscene(
                        op["id"],
                        op.get("steps"),
                        cutscenes_path=op.get("cutscenes_path"),
                    )
                elif op_type == "update_cutscene":
                    res = self.add_or_update_cutscene(
                        op["id"],
                        op.get("steps"),
                        cutscenes_path=op.get("cutscenes_path"),
                    )
                elif op_type == "delete_cutscene":
                    res = self.delete_cutscene(op["id"], cutscenes_path=op.get("cutscenes_path"))
                elif op_type == "insert_cutscene_step":
                    res = self.insert_cutscene_step(
                        op["id"],
                        op.get("step", {}),
                        index=op.get("index"),
                        cutscenes_path=op.get("cutscenes_path"),
                    )
                elif op_type == "update_cutscene_step":
                    res = self.update_cutscene_step(
                        op["id"],
                        int(op.get("index", 0)),
                        op.get("patch", {}),
                        cutscenes_path=op.get("cutscenes_path"),
                    )
                elif op_type == "delete_cutscene_step":
                    res = self.delete_cutscene_step(
                        op["id"],
                        int(op.get("index", 0)),
                        cutscenes_path=op.get("cutscenes_path"),
                    )
                else:
                    res = AIOpsResult(False, f"Unknown operation type '{op_type}'")
            except Exception as exc:  # noqa: BLE001  # REASON: apply_job operation isolation for batch execution
                res = AIOpsResult(False, f"{op_type} failed: {exc}")
            results.append({"ok": res.ok, "message": res.message, "data": res.data})
            overall_ok = overall_ok and res.ok
        return {"ok": overall_ok, "results": results}


def load_job(path: str | Path) -> dict[str, Any]:
    job_path = Path(path)
    payload = _load_json(job_path)
    if not isinstance(payload, dict):
        raise ValueError(f"Job root must be an object: {job_path}")
    return payload
