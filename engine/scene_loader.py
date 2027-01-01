"""Utility helpers for reading JSON scene definitions."""

from __future__ import annotations

import copy
import difflib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set

from engine.swallowed_exceptions import _log_swallow

from .behaviours import load_builtin_behaviours
from .behaviours.base import param_kind
from .behaviours.dialogue import choice_item_errors, choice_when_unmet_errors
from .behaviours.registry import get_behaviour_info, get_behaviour_param_defs
from .behaviours.utils import build_behaviour_config_map
from .diagnostics import error as diag_error
from .diagnostics import warn as diag_warn
from .json_io import copy_json as copy_json
from .migrations import migrate_payload
from .paths import resolve_path
from .persistence_io import without_broken_numbers
from .player_identity import primary_player_payload
from .prefabs import get_prefab_manager
from .scene_entity_gating import gate_flags, is_player_entity_payload
from .schema_validation import check_feet_lines, not_in_the_format, validate

DEFAULT_LAYERS = [
    {"name": "background"},
    {"name": "entities"},
    {"name": "foreground"},
]

# No "music" here: a room without a music setting keeps the music playing, one with "music": null is silent
# (engine.scene_music). A default of None made the two the same: every room without music stopped it (M21A).
# Black around a room smaller than the window, as HD-2D rooms show their dark sky: it was dark_blue_gray, a purple
# no room asked for, framing every small 2D room (#422 H8). A room that names a colour keeps it.
DEFAULT_SETTINGS = {
    "background_color": "black",
    "music_volume": 1.0,
}

DEFAULT_ENTITY: dict[str, Any] = {
    "sprite": None,
    "sprite_sheet": {},
    "scale": 1.0,
    "rotation": 0,
    "layer": "entities",
    "behaviours": [],
    "behaviour_config": {},
    "solid": False,
    "patrol_points": [],
    "patrol_speed": 80.0,
    "follow_target": None,
    "follow_speed": 100.0,
    "animations": {},
    "animation_state": "idle",
    "animation_frame_rate": 8.0,
    "animation_blend": 0.0,
    "animation_root_motion": False,
    "dialogue": {},
    "dialogue_lines": [],
    "trigger_radius": None,
    "trigger_target": None,
    "on_trigger": None,
}

KNOWN_EXTRA_FIELDS = {
    "placed_from",
    "cast_shadow",
    "shadow_enabled",
    "picture_hidden",
    "door_style",
    "name",
    "mesh_name",
    "tag",
    "behaviours",
    "solid",
    "x",
    "y",
    "spawn_id",
    "tags",
    "type",
    "prefab_id",
    "prefab_overrides",
    "variant_id",
    "id",
    "require_flags",
    "forbid_flags",
    "collision_poly",
    "occluder_poly",
    "components",  # the movement collider (schema-documented; Studio's Footprint and Circle write it)
    "elevation",  # HD-2D scenes only: height above the ground (engine.hd2d); 2D ignores it
    "respawn",  # back each time its room is entered: never remembered as removed (engine.scene_runtime.room_memory)
    "feet",  # where the picture stands: "pixels" or "frame" (physics_model.feet_y)
    "feet_up",  # how many of its picture's rows lie below its feet (physics_model.feet_line)
}
KNOWN_ENTITY_FIELDS: Set[str] = set(DEFAULT_ENTITY.keys()) | KNOWN_EXTRA_FIELDS

# If an entity uses `prefab_id`, these fields must come from the prefab (and variant patches),
# not from per-scene overrides.
PREFAB_OWNED_FIELDS: Set[str] = {"sprite", "name"}


@dataclass(slots=True)
class ValidationReport:
    """Aggregates validation errors and warnings."""

    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    behaviour_details: Dict[str, Dict[str, List[str]]] = field(default_factory=dict)

    def add_error(self, message: str) -> None:
        self.errors.append(str(message))

    def add_warning(self, message: str) -> None:
        self.warnings.append(str(message))

    def add_behaviour_detail(self, entity_label: str, behaviour: str, message: str) -> None:
        entity_key = str(entity_label)
        behaviour_key = str(behaviour)
        behaviours = self.behaviour_details.setdefault(entity_key, {})
        behaviours.setdefault(behaviour_key, []).append(str(message))

    def extend(self, other: "ValidationReport") -> None:
        self.errors.extend(other.errors)
        self.warnings.extend(other.warnings)
        for entity, behaviours in other.behaviour_details.items():
            bucket = self.behaviour_details.setdefault(entity, {})
            for behaviour, messages in behaviours.items():
                bucket.setdefault(behaviour, []).extend(messages)

    @property
    def ok(self) -> bool:
        return not self.errors


SCENE_TOP_LEVEL_KEYS = frozenset({
    "name", "version", "schema_version", "description", "settings", "state", "layers",
    "collision_rules", "entities", "tilemap", "background_layers", "background_planes", "foreground_layers",
    "lights", "occluders",
})


class SceneValidationFailed(ValueError):
    """``load_scene(..., strict=True)``: the scene failed validation (where a plain load gives the empty fallback)."""

    def __init__(self, scene_path: str, errors: List[str]) -> None:
        super().__init__(f"Scene '{scene_path}' failed validation: {'; '.join(errors[:3])}")
        self.errors = list(errors)


class SavedRoomMissing(FileNotFoundError):
    """A save file that exists, made in a room this game no longer has: the save can't be loaded (it isn't missing)."""


def document_key(path: Path | str) -> str:
    """Normalised key for an open scene document (case- and separator-insensitive on Windows)."""
    return str(Path(path).resolve()).replace("\\", "/").lower()



def _dialogues_of(*entities: dict[str, Any]) -> list[Any]:
    """Every dialogue config an object (or what its prefab makes of it) carries: its own ``dialogue``/``dialogue_nodes``,
    ``behaviour_config`` and each ``behaviours`` entry's inline ``params`` (or keys) for a Dialogue."""
    found: list[Any] = []
    for entity in entities:
        config = entity.get("behaviour_config")
        configured = config.get("Dialogue") if isinstance(config, dict) else None
        found += [entity.get("dialogue"), {"nodes": entity.get("dialogue_nodes")}, configured.get("dialogue") if isinstance(configured, dict) else None]
        behaviours = entity.get("behaviours")
        for entry in behaviours if isinstance(behaviours, list) else []:
            if isinstance(entry, dict) and entry.get("type") == "Dialogue":
                params = entry.get("params")
                inline = {**entry, **(params if isinstance(params, dict) else {})}
                found += [inline.get("dialogue"), {"nodes": inline.get("dialogue_nodes")}]
    return found


class SceneLoader:
    """Loads JSON scene files and validates minimal entity data.

    ``documents`` maps :func:`document_key` paths to scene dicts the editor has open.
    They take precedence over the file on disk, so play-testing and scene transitions
    see unsaved edits (including rooms that exist only in the editor so far).
    """

    def __init__(self) -> None:
        self.documents: Dict[str, Dict[str, Any]] = {}
        self._room_read: Any = None  # (path, time, size) of the room file has_saved_room last read
        self.last_saved_from: str | None = None  # the room the last loaded save slot was made in
        self.last_room_idless: dict[tuple[Any, Any], int] | None = None
        self.last_player_facing: str | None = None  # the way the last loaded save slot's player faced (E18)
        self.last_player_height_lost = False  # the last loaded save slot's player had a damaged height
        self._last_as_read: tuple[Any, Dict[str, Any] | None, Dict[str, Any] | None] | None = None  # (take_as_read)

    def apply_scene_defaults(self, raw_scene: Dict[str, Any]) -> Dict[str, Any]:
        """Public wrapper so tooling can reuse the defaulting logic."""

        return self._apply_scene_defaults(raw_scene)

    def apply_entity_defaults(self, raw_entity: Dict[str, Any]) -> Dict[str, Any]:
        """Public wrapper for entity defaulting."""

        return self._apply_entity_defaults(raw_entity)

    def load_scene(self, scene_path: str, *, strict: bool = False) -> Dict[str, Any]:
        """Return the full scene dictionary from an open document or a JSON file. ``strict``: a scene that fails
        validation raises SceneValidationFailed instead of giving the empty fallback (F7: a hot reload checks the
        scene this way before it takes the running one down)."""
        full_path = resolve_path(scene_path)
        document = self.documents.get(document_key(full_path))
        if document is not None:
            raw_scene: Dict[str, Any] = copy.deepcopy(document)
        elif not full_path.exists():
            diag_warn(
                "scene_loader.scene_missing",
                f"Missing scene file '{scene_path}'",
                "engine.scene_loader",
                location=str(scene_path),
            )
            raise FileNotFoundError(f"Scene file not found: {scene_path}")
        else:
            raw_scene = json.loads(full_path.read_text(encoding="utf-8"))
        room_as_read: Dict[str, Any] | None = raw_scene  # (a room is its own; for a save slot, set below)
        saved_from: str | None = None  # the room a save slot was made in
        self.last_room_idless = None  # (B-09) set below for a save slot: its room's id-less objects, by name and prefab
        self.last_player_facing = None  # (E18) set below for a save slot that recorded it (in its meta)
        self.last_player_height_lost = False
        if isinstance(raw_scene, dict) and "save_format_version" in raw_scene:
            # A save slot is a scene snapshot plus save metadata (restored separately by
            # SaveManager before it loads the slot as a scene); keep only the scene part.
            meta = raw_scene.get("meta")
            saved_from = meta.get("scene_path") if isinstance(meta, dict) else None
            from engine.scene_runtime.saved_world import (  # noqa: PLC0415
                dict_entities,
                height_lost,
                saved_facing,
                sound_places,
            )

            self.last_player_facing = saved_facing(raw_scene)
            self.last_player_height_lost = height_lost(raw_scene)
            raw_scene = without_broken_numbers(sound_places(raw_scene))
            room = room_as_read = self.saved_room(saved_from)
            if room is None and isinstance(raw_scene, dict):
                from engine.scene_runtime.saved_world import needs_its_room  # noqa: PLC0415

                if needs_its_room(raw_scene):  # (no copy of its room: refused, never loaded half-built)
                    raise SavedRoomMissing(f"The room '{saved_from}' this save was made in is missing; "
                                            "the save was not loaded")
            if room is not None:  # (#390: the room as it is now, with what play changed: engine.scene_runtime.saved_world)
                from engine.scene_runtime.saved_world import compose, room_idless  # noqa: PLC0415

                self.last_room_idless = room_idless(room.get("entities"))
                raw_scene = compose(raw_scene, room, str(saved_from))
            for entity in dict_entities(raw_scene):  # (one that isn't the room's, its place damaged: the save's record of
                entity.setdefault("x", 0.0)  # it may still say where it was)
                entity.setdefault("y", 0.0)
            raw_scene = {k: v for k, v in raw_scene.items() if k in SCENE_TOP_LEVEL_KEYS}
        self.last_saved_from = saved_from if isinstance(saved_from, str) and saved_from.strip() else None
        migrated_scene = migrate_payload("scene", raw_scene)
        validate(migrated_scene, "scene.schema.json", full_path)
        with get_prefab_manager().roots_checked():
            for index, entity in enumerate(migrated_scene.get("entities") or []):
                whole = get_prefab_manager().resolve(entity)
                if whole is not entity:  # (a prefab's object)
                    check_feet_lines(whole, f"/entities/{index}", full_path)
        scene = self._apply_scene_defaults(migrated_scene, migrated=True)

        scene_report = self.validate_scene(scene, validate_entities=False)
        self._log_validation_report(scene_report, context=f"Scene '{scene.get('name', '<unnamed>')}'")
        if not scene_report.ok:
            if strict:
                raise SceneValidationFailed(scene_path, scene_report.errors)
            print(
                f"[Mesh][SceneLoader] ERROR: Scene '{scene.get('name', '<unnamed>')}' failed validation; "
                "loading empty fallback",
            )
            diag_error(
                "scene_loader.scene_validation_failed",
                f"Scene '{scene.get('name', '<unnamed>')}' failed validation; loading empty fallback",
                "engine.scene_loader",
                location=str(scene_path),
            )
            return self._default_scene()

        # A save slot lives in saves/, but its map path is relative to the room it was saved
        # from; resolving it from saves/ lost the map on every load.
        has_origin = isinstance(saved_from, str) and saved_from.strip()
        tilemap_base = resolve_path(str(saved_from)).parent if has_origin else full_path.parent
        self._fill_in(scene, tilemap_base)

        print(
            "[Mesh][SceneLoader] Loaded scene "
            f"'{scene.get('name', '<unnamed>')}' with {len(scene['entities'])} entities",
        )
        from_save = raw_scene if room_as_read is not raw_scene else None
        self._last_as_read = (scene, room_as_read, from_save)
        return scene

    def _fill_in(self, scene: Dict[str, Any], tilemap_base: Path, *, log: bool = True) -> None:
        """Make ``scene``, its scene defaults applied, what the game builds: each object resolved against its prefab
        and given the entity defaults (one that isn't valid is left out), the tilemap normalised."""
        # Normalize entity list after validation messaging.
        normalized_entities = []
        with get_prefab_manager().roots_checked():
            for index, entity in enumerate(scene.get("entities", [])):
                entity_report = self.validate_entity(entity, index=index)
                if log:
                    self._log_validation_report(
                        entity_report,
                        context=f"Entity[{index}] {entity.get('name', '<unnamed>')}",
                    )
                if not entity_report.ok:
                    continue
                normalized = self._apply_entity_defaults(entity)
                normalized_entities.append(normalized)

        scene["entities"] = normalized_entities

        normalized_tilemap = self._normalize_tilemap_section(scene.get("tilemap"), base_path=tilemap_base)
        if normalized_tilemap is not None:
            scene["tilemap"] = normalized_tilemap
        else:
            scene.pop("tilemap", None)

    def filled_in(self, as_read: Dict[str, Any], room_path: str) -> Dict[str, Any]:
        """The scene the game builds from ``as_read``, a scene as its file has it (the room's at ``room_path``):
        prefabs and defaults filled in, as ``load_scene`` does. A new scene; ``as_read`` is left as it is."""
        scene = self._apply_scene_defaults(as_read)
        self._fill_in(scene, resolve_path(room_path).parent, log=False)
        return scene

    def take_as_read(self, scene: Any) -> tuple[Dict[str, Any] | None, Dict[str, Any] | None] | None:
        """What the last load read for ``scene``, the filled-in scene it returned: ``(room, from_save)``, before any
        prefab or default was filled in. ``room`` is the room as its file has it (None: a save whose room can't be
        read); ``from_save`` is, for a save slot only, that room with what play changed. Once; None for a scene the
        last load didn't return."""
        held, self._last_as_read = self._last_as_read, None
        return held[1:] if held is not None and held[0] is scene else None

    def saved_room(self, saved_from: Any, *, warn: bool = True) -> Dict[str, Any] | None:
        """The room a save was made in, as it is now (an open document, else its file); None (with a warning) if it
        can't be read (engine.scene_runtime.saved_world: an older save then loads its own copy; a newer one is
        refused)."""
        if not isinstance(saved_from, str) or not saved_from.strip():
            return None
        path = resolve_path(saved_from)
        document = self.documents.get(document_key(path))
        if document is not None:
            return copy.deepcopy(document)
        try:
            room = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            if not warn:
                return None
            diag_warn("scene_loader.saved_room_missing", f"The room '{saved_from}' this save was made in can't be read "
                      f"({exc})", "engine.scene_loader", location=str(saved_from))
            return None
        return room if isinstance(room, dict) else None

    def has_saved_room(self, saved_from: Any) -> bool:
        """Whether ``saved_room`` gives a room. Every save asks: a file whose time and size are as they were
        isn't read again (should one have changed unseen after all, the save lacks nothing: the room's part is the room's)."""
        if not isinstance(saved_from, str) or not saved_from.strip():
            return False
        path = resolve_path(saved_from)
        if self.documents.get(document_key(path)) is not None:
            return True
        try:
            now = os.stat(path)
        except OSError:
            return False
        mark = (path, now.st_mtime_ns, now.st_size)
        if self._room_read != mark:
            self._room_read = mark if self.saved_room(saved_from, warn=False) is not None else None
        return self._room_read is not None

    def validate_scene_file(self, scene_path: str, strict: bool = False) -> ValidationReport:
        """Validate a scene JSON file without loading it into the engine."""

        load_builtin_behaviours()
        report = ValidationReport()
        full_path = resolve_path(scene_path)
        if not full_path.exists():
            report.add_error(f"Scene file '{scene_path}' does not exist")
            return report

        try:
            with full_path.open("r", encoding="utf-8") as handle:
                raw_scene: Dict[str, Any] = json.load(handle)
        except json.JSONDecodeError as exc:
            report.add_error(f"JSON parse failure in '{scene_path}': {exc}")
            return report
        except OSError as exc:
            report.add_error(f"Could not read '{scene_path}': {exc}")
            return report

        scene = self.apply_scene_defaults(raw_scene)
        report = self.validate_scene(scene, strict=strict)
        for entity in scene.get("entities") or []:  # (a misspelt when_unmet fails validate only: on load it greys, the person stays)
            if not isinstance(entity, dict):
                continue
            where = f"Entity '{entity.get('name') or entity.get('id')}'"
            for problem in dict.fromkeys(p for d in _dialogues_of(self.apply_entity_defaults(entity)) for p in choice_when_unmet_errors(d)):
                report.add_error(f"{where}: {problem}")
        for problem in environment_problems(scene):  # (checked here, not on load: there each is set aside instead)
            report.add_error(problem)
        for warning in setting_warnings(scene, self):
            report.add_warning(warning)
        return report

    def validate_scene(
        self,
        scene: Dict[str, Any],
        *,
        validate_entities: bool = True,
        strict: bool = False,
    ) -> ValidationReport:
        """Validate the top-level structure (and optionally each entity)."""

        report = ValidationReport()
        if not isinstance(scene, dict):
            report.add_error("Scene root must be a JSON object (dictionary)")
            return report

        for key in scene.keys():
            if key not in SCENE_TOP_LEVEL_KEYS:
                report.add_warning(f"Unknown top-level key '{key}' will be ignored")

        settings = scene.get("settings")
        if settings is not None and not isinstance(settings, dict):
            report.add_error("Scene 'settings' must be an object if provided")
        elif isinstance(settings, dict):
            self._validate_settings(settings, report)

        state = scene.get("state")
        if state is not None and not isinstance(state, dict):
            report.add_error("Scene 'state' must be an object if provided")

        layers = scene.get("layers")
        if layers is not None and not isinstance(layers, list):
            report.add_error("Scene 'layers' must be an array")
        elif isinstance(layers, list):
            self._validate_layers(layers, report)

        collision_rules = scene.get("collision_rules")
        if collision_rules is not None and not isinstance(collision_rules, dict):
            report.add_error("Scene 'collision_rules' must be an object")
        elif isinstance(collision_rules, dict):
            self._validate_collision_rules(collision_rules, report)

        tilemap_section = scene.get("tilemap")
        self._validate_tilemap_section(tilemap_section, report)

        backgrounds_section = scene.get("background_layers")
        self._validate_background_layers_section(backgrounds_section, report)

        planes = scene.get("background_planes")
        if planes is not None and not isinstance(planes, list):
            report.add_error("Scene 'background_planes' must be an array if provided")

        lights = scene.get("lights")
        if lights is not None and not isinstance(lights, list):
            report.add_error("Scene 'lights' must be an array if provided")

        occluders = scene.get("occluders")
        if occluders is not None and not isinstance(occluders, list):
            report.add_error("Scene 'occluders' must be an array if provided")

        entities = scene.get("entities")
        if entities is None:
            report.add_warning("Scene missing 'entities'; defaulting to an empty list")
            entities = []
        if not isinstance(entities, list):
            report.add_error("Scene 'entities' must be an array of entity objects")
        elif validate_entities:
            # Behaviour names are checked against the registry; an unloaded registry
            # would reject every valid scene (it did for every mesh_cli validator).
            load_builtin_behaviours()
            for index, entity in enumerate(entities):
                entity_report = self.validate_entity(entity, index=index, strict=strict)
                report.extend(entity_report)

        return report

    def _validate_background_layers_section(self, background_layers: Any, report: ValidationReport) -> None:
        if background_layers is None:
            return
        if not isinstance(background_layers, list):
            report.add_error("Scene 'background_layers' must be an array when provided")
            return

        seen: set[str] = set()
        for idx, entry in enumerate(background_layers):
            if not isinstance(entry, dict):
                report.add_error(f"background_layers[{idx}] must be an object")
                continue
            layer_id = entry.get("id")
            if not isinstance(layer_id, str) or not layer_id.strip():
                report.add_error(f"background_layers[{idx}].id must be a non-empty string")
                continue
            layer_id = layer_id.strip()
            if layer_id in seen:
                report.add_error(f"background_layers has duplicate id '{layer_id}'")
            seen.add(layer_id)

            path_value = entry.get("path")
            if not isinstance(path_value, str) or not path_value.strip():
                report.add_error(f"background_layers[{idx}].path must be a non-empty string")

            z_value = entry.get("z")
            if not isinstance(z_value, int):
                report.add_error(f"background_layers[{idx}].z must be an int")

            parallax_value = entry.get("parallax")
            if parallax_value is not None and not self._is_number(parallax_value):
                report.add_error(f"background_layers[{idx}].parallax must be a number if provided")
            elif parallax_value is not None:
                parallax = float(parallax_value)
                if not (0.0 <= parallax <= 2.0):
                    report.add_error("background_layers[].parallax must be within [0, 2] when provided")

            repeat_x_value = entry.get("repeat_x")
            if repeat_x_value is not None and not isinstance(repeat_x_value, bool):
                report.add_error(f"background_layers[{idx}].repeat_x must be a boolean if provided")

            repeat_y_value = entry.get("repeat_y")
            if repeat_y_value is not None and not isinstance(repeat_y_value, bool):
                report.add_error(f"background_layers[{idx}].repeat_y must be a boolean if provided")

            # Backward compatibility: accept legacy `repeat` boolean (treated as repeat_x).
            repeat_value = entry.get("repeat")
            if repeat_value is not None and not isinstance(repeat_value, bool):
                report.add_error(f"background_layers[{idx}].repeat must be a boolean if provided")

    def validate_entity(self, entity: Dict[str, Any], index: Optional[int] = None, strict: bool = False) -> ValidationReport:
        """Ensure required coordinate fields exist before sprite creation."""

        report = ValidationReport()
        if not isinstance(entity, dict):
            report.add_error(
                f"Entity[{index if index is not None else '?'}]: must be an object, got {self._type_name(entity)}",
            )
            return report

        label = self._format_entity_label(index, entity)

        prefab_id = entity.get("prefab_id")
        if prefab_id:
            for field_name in PREFAB_OWNED_FIELDS:
                if field_name in entity and entity.get(field_name) is not None:
                    entity_name = entity.get("mesh_name") or entity.get("name") or entity.get("id") or label
                    if field_name == "name":
                        message = (
                            f"Entity '{entity_name}' uses prefab_id '{prefab_id}' and must not set 'name'. "
                            "Use mesh_name for instance naming or variant_id for display changes."
                        )
                    else:
                        message = (
                            f"Entity '{entity_name}' uses prefab_id '{prefab_id}' and must not set '{field_name}'. "
                            f"Move {field_name} to prefab or variant patch."
                        )
                    if strict:
                        report.add_error(message)
                    else:
                        report.add_warning(message)

        # Sprite is optional if it's a logic entity or marker
        self._require_string(entity, "sprite", report, label, required=False)
        self._require_number(entity, "x", report, label, required=True)
        self._require_number(entity, "y", report, label, required=True)
        self._require_string(entity, "layer", report, label, required=False)
        self._require_number(entity, "scale", report, label, required=False)
        self._require_number(entity, "rotation", report, label, required=False)
        self._require_number(entity, "patrol_speed", report, label, required=False)
        self._require_number(entity, "follow_speed", report, label, required=False)
        self._require_number(entity, "animation_frame_rate", report, label, required=False)
        self._require_number(entity, "animation_blend", report, label, required=False)
        self._validate_root_motion(entity.get("animation_root_motion"), report, label)
        self._require_number(entity, "trigger_radius", report, label, required=False)
        self._require_string(entity, "trigger_target", report, label, required=False)
        self._require_string(entity, "on_trigger", report, label, required=False)

        for flag_field in ("require_flags", "forbid_flags"):
            value = entity.get(flag_field)
            if value is None:
                continue
            if not isinstance(value, list):
                report.add_error(f"{label}: field '{flag_field}' must be an array of strings when present")
                continue
            for entry in value:
                if not isinstance(entry, str) or not entry.strip():
                    report.add_error(f"{label}: field '{flag_field}' must contain non-empty strings")
                    break

        for poly_field in ("collision_poly", "occluder_poly"):
            value = entity.get(poly_field)
            if value is None:
                continue
            if not isinstance(value, list):
                report.add_error(f"{label}: field '{poly_field}' must be an array of points")
                continue
            for point in value:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    report.add_error(f"{label}: field '{poly_field}' must contain [x,y] point pairs")
                    break
                if not isinstance(point[0], (int, float)) or not isinstance(point[1], (int, float)):
                    report.add_error(f"{label}: field '{poly_field}' must contain numeric [x,y] point pairs")
                    break

        sprite_sheet = entity.get("sprite_sheet")
        if sprite_sheet is not None:
            if not isinstance(sprite_sheet, dict):
                report.add_error(f"{label}: field 'sprite_sheet' must be an object")
            else:
                if sprite_sheet:
                    self._require_positive_int(sprite_sheet, "frame_width", report, label)
                    self._require_positive_int(sprite_sheet, "frame_height", report, label)
                    self._require_int(sprite_sheet, "margin", report, label, allow_zero=True, required=False)
                    self._require_int(sprite_sheet, "spacing", report, label, allow_zero=True, required=False)
                    self._require_positive_int(sprite_sheet, "columns", report, label, required=False)
                    self._require_positive_int(sprite_sheet, "rows", report, label, required=False)

        tag_value = entity.get("tag")
        if tag_value is not None and not isinstance(tag_value, str):
            report.add_error(f"{label}: field 'tag' must be a string when present")

        solid_value = entity.get("solid")
        if solid_value is not None and not isinstance(solid_value, bool):
            report.add_error(f"{label}: field 'solid' must be a boolean when present")

        patrol_points = entity.get("patrol_points")
        if patrol_points is not None and not isinstance(patrol_points, list):
            report.add_error(f"{label}: field 'patrol_points' must be an array of coordinates")

        animations = entity.get("animations")
        if animations is not None and not isinstance(animations, dict):
            report.add_error(f"{label}: field 'animations' must be an object")

        behaviour_fields = self._validate_behaviours(entity.get("behaviours"), label, report, entity)
        self._validate_behaviour_config_section(entity.get("behaviour_config"), label, report)
        self._warn_choice_items(entity.get("dialogue"), label, report)
        self._warn_choice_items({"nodes": entity.get("dialogue_nodes")}, label, report)

        allowed_fields = set(KNOWN_ENTITY_FIELDS)
        allowed_fields.update(behaviour_fields)
        for key in entity.keys():
            if key not in allowed_fields:
                msg = f"{label}: unknown field '{key}' will be copied verbatim"
                if strict:
                    report.add_error(msg)
                else:
                    report.add_warning(msg)

        return report

    def _validate_root_motion(self, value: Any, report: ValidationReport, label: str) -> None:
        if value is None:
            return
        if isinstance(value, (bool, int, float)):
            return
        if isinstance(value, dict):
            labels = value.get("labels")
            if labels is not None and not isinstance(labels, (list, tuple, set, str)):
                report.add_error(f"{label}: animation_root_motion.labels must be string or array when provided")
            space = value.get("space")
            if space is not None and not isinstance(space, str):
                report.add_error(f"{label}: animation_root_motion.space must be a string when provided")
            collision = value.get("collision")
            if collision is not None and not isinstance(collision, bool):
                report.add_error(f"{label}: animation_root_motion.collision must be boolean when provided")
            scale = value.get("scale")
            if scale is not None and not self._is_number(scale):
                report.add_error(f"{label}: animation_root_motion.scale must be numeric when provided")
            enabled = value.get("enabled")
            if enabled is not None and not isinstance(enabled, bool):
                report.add_error(f"{label}: animation_root_motion.enabled must be boolean when provided")
            return
        report.add_error(
            f"{label}: field 'animation_root_motion' must be a boolean, number, or object when present",
        )

    def _apply_scene_defaults(self, raw_scene: Dict[str, Any], *, migrated: bool = False) -> Dict[str, Any]:
        if not migrated:
            raw_scene = migrate_payload("scene", raw_scene)

        scene: Dict[str, Any] = copy_json(raw_scene)
        scene.setdefault("name", "<unnamed>")
        scene.setdefault("version", 1)
        scene.setdefault("schema_version", 1)
        settings = scene.setdefault("settings", {})
        for key, value in DEFAULT_SETTINGS.items():
            settings.setdefault(key, value)
        if "layers" not in scene:
            scene["layers"] = copy.deepcopy(DEFAULT_LAYERS)
        if "entities" not in scene:
            scene["entities"] = []
        return scene

    def _apply_entity_defaults(self, raw_entity: Dict[str, Any]) -> Dict[str, Any]:
        entity = dict(raw_entity)
        if entity.get("prefab_id"):
            try:
                entity = get_prefab_manager().resolve(entity)
            except Exception:  # noqa: BLE001  # REASON: prefab resolution failures should fall back to the raw authored entity payload
                _log_swallow("SCEN-001", "engine/scene_loader.py pass-only blanket swallow")
                pass
        for key, value in DEFAULT_ENTITY.items():
            entity.setdefault(key, copy.deepcopy(value) if isinstance(value, list) else value)
        # Ensure behaviours is always a list even if someone passed None.
        if not isinstance(entity.get("behaviours"), list):
            entity["behaviours"] = []
        else:
            normalized_behaviours: list[dict[str, Any]] = []
            for entry in entity["behaviours"]:
                normalized = self._normalize_behaviour_entry(entry)
                if normalized is not None:
                    normalized_behaviours.append(normalized)
            entity["behaviours"] = normalized_behaviours
        if not isinstance(entity.get("behaviour_config"), dict):
            entity["behaviour_config"] = {}
        if not isinstance(entity.get("patrol_points"), list):
            entity["patrol_points"] = []
        if not isinstance(entity.get("animations"), dict):
            entity["animations"] = {}
        if not isinstance(entity.get("sprite_sheet"), dict):
            entity["sprite_sheet"] = {}
        entity["solid"] = bool(entity.get("solid", False))
        return entity

    def _normalize_behaviour_entry(self, entry: Any) -> dict[str, Any] | None:
        if isinstance(entry, str):
            behaviour_type = entry.strip()
            if not behaviour_type:
                return None
            return {"type": behaviour_type, "params": {}}

        if isinstance(entry, dict):
            behaviour_type = str(entry.get("type", "")).strip()
            if not behaviour_type:
                return None
            params_source = entry.get("params")
            params: dict[str, Any] = {}
            if isinstance(params_source, dict):
                params.update(params_source)
            for key, value in entry.items():
                if key in {"type", "params"}:
                    continue
                params.setdefault(key, value)
            return {"type": behaviour_type, "params": params}

        return None

    def _default_scene(self) -> Dict[str, Any]:
        return {
            "name": "<missing>",
            "version": 1,
            "settings": copy.deepcopy(DEFAULT_SETTINGS),
            "layers": copy.deepcopy(DEFAULT_LAYERS),
            "entities": [],
        }

    def _log_validation_report(self, report: ValidationReport, *, context: str) -> None:
        for warning in report.warnings:
            print(f"[Mesh][SceneLoader] WARNING ({context}): {warning}")
        for error in report.errors:
            print(f"[Mesh][SceneLoader] ERROR ({context}): {error}")

    def _validate_settings(self, settings: Dict[str, Any], report: ValidationReport) -> None:
        color = settings.get("background_color")
        if color is not None and not isinstance(color, str):
            report.add_error("settings.background_color must be a string if provided")

        width = settings.get("world_width")
        if width is not None and not self._is_number(width):
            report.add_error("settings.world_width must be a number when provided")

        height = settings.get("world_height")
        if height is not None and not self._is_number(height):
            report.add_error("settings.world_height must be a number when provided")

        music = settings.get("music")
        if music is not None and not isinstance(music, str):
            report.add_error("settings.music must be a string (path) if provided")

        music_vol = settings.get("music_volume")
        if music_vol is not None and not self._is_number(music_vol):
            report.add_error("settings.music_volume must be a number if provided")

    def _validate_layers(self, layers: List[Any], report: ValidationReport) -> None:
        for index, layer in enumerate(layers):
            if not isinstance(layer, dict):
                report.add_error(f"layers[{index}] must be an object with a 'name' field")
                continue
            name = layer.get("name")
            if not isinstance(name, str) or not name.strip():
                report.add_error(f"layers[{index}] must define a non-empty string 'name'")

    def _validate_collision_rules(self, rules: Dict[str, Any], report: ValidationReport) -> None:
        for key, value in rules.items():
            if not isinstance(key, str) or ":" not in key:
                report.add_error(
                    f"collision_rules key '{key}' must look like 'tag_a:tag_b' (with ':' separator)",
                )
                continue
            if not isinstance(value, bool):
                report.add_error(f"collision_rules['{key}'] must be a boolean")

    def _validate_tilemap_section(self, tilemap: Any, report: ValidationReport) -> None:
        if tilemap is None:
            return
        if not isinstance(tilemap, dict):
            report.add_error("Scene 'tilemap' must be an object when provided")
            return

        path_value = tilemap.get("path")
        has_path = isinstance(path_value, str) and bool(path_value.strip())

        width_value = tilemap.get("width")
        height_value = tilemap.get("height")
        tilewidth_value = tilemap.get("tilewidth")
        tileheight_value = tilemap.get("tileheight")

        internal_dims_present = all(v is not None for v in (width_value, height_value, tilewidth_value, tileheight_value))
        if internal_dims_present:
            for key, raw in (("width", width_value), ("height", height_value), ("tilewidth", tilewidth_value), ("tileheight", tileheight_value)):
                if not isinstance(raw, int) or int(raw) <= 0:
                    report.add_error(f"tilemap.{key} must be a positive int when provided")

        if not has_path:
            if internal_dims_present:
                report.add_warning("tilemap.path missing; tilemap will not render unless runtime supports in-scene grids")
            else:
                report.add_error("tilemap.path must be a non-empty string")

        collision_layer_id = tilemap.get("collision_layer_id")
        if collision_layer_id is not None and not isinstance(collision_layer_id, str):
            report.add_error("tilemap.collision_layer_id must be a string when provided")

        tile_layers_value = tilemap.get("tile_layers")
        layers_value = tilemap.get("layers")
        if tile_layers_value is None and layers_value is None:
            report.add_warning("tilemap.layers missing; no tile layers will be processed")
            return

        if tile_layers_value is not None:
            if not isinstance(tile_layers_value, list):
                report.add_error("tilemap.tile_layers must be an array when provided")
            else:
                seen: set[str] = set()
                for index, entry in enumerate(tile_layers_value):
                    if not isinstance(entry, dict):
                        report.add_error(f"tilemap.tile_layers[{index}] must be an object")
                        continue
                    layer_id = entry.get("id")
                    if not isinstance(layer_id, str) or not layer_id.strip():
                        report.add_error(f"tilemap.tile_layers[{index}] must define a non-empty 'id'")
                        continue
                    layer_id = layer_id.strip()
                    if layer_id in seen:
                        report.add_error(f"tilemap.tile_layers has duplicate id '{layer_id}'")
                    seen.add(layer_id)

                    z_value = entry.get("z")
                    if not isinstance(z_value, int):
                        report.add_error(f"tilemap.tile_layers[{index}].z must be an int")

                    parallax_value = entry.get("parallax")
                    if parallax_value is not None and not self._is_number(parallax_value):
                        report.add_error(f"tilemap.tile_layers[{index}].parallax must be a number if provided")
                    elif parallax_value is not None:
                        parallax = float(parallax_value)
                        if not (0.0 <= parallax <= 2.0):
                            report.add_error(
                                f"tilemap.tile_layers[{index}].parallax must be within [0, 2] when provided",
                            )

                    tiles_value = entry.get("tiles")
                    if tiles_value is not None:
                        if not isinstance(tiles_value, list):
                            report.add_error(f"tilemap.tile_layers[{index}].tiles must be an array when provided")
                        else:
                            for tile_index, tile in enumerate(tiles_value):
                                if not isinstance(tile, int):
                                    report.add_error(
                                        f"tilemap.tile_layers[{index}].tiles[{tile_index}] must be an int",
                                    )
                                    break

        # `tilemap.layers` is the legacy configuration for selecting layers from the underlying Tiled map.
        # When scenes provide `tilemap.tile_layers`, the legacy `layers` section is optional.
        if layers_value is None:
            return

        pairs: list[tuple[str, Any]] = []
        if isinstance(layers_value, dict):
            pairs = [(str(name), cfg) for name, cfg in layers_value.items()]
        elif isinstance(layers_value, list):
            for index, entry in enumerate(layers_value):
                if not isinstance(entry, dict):
                    report.add_error(f"tilemap.layers[{index}] must be an object")
                    continue
                layer_name = entry.get("name")
                if not isinstance(layer_name, str) or not layer_name.strip():
                    report.add_error(f"tilemap.layers[{index}] must define a non-empty 'name'")
                    continue
                pairs.append((layer_name, entry))
        else:
            report.add_error("tilemap.layers must be an object or array")
            return

        for name, cfg in pairs:
            if not isinstance(name, str) or not name.strip():
                report.add_error("tilemap layer names must be non-empty strings")
                continue
            if not isinstance(cfg, dict):
                report.add_error(f"tilemap layer '{name}' must be an object")
                continue
            z_value = cfg.get("z")
            if z_value is not None:
                if isinstance(z_value, int):
                    pass
                else:
                    z_normalized = str(z_value).lower()
                    if z_normalized not in {"background", "foreground"}:
                        report.add_warning(
                            f"tilemap layer '{name}' uses unknown z bucket '{z_value}', defaulting to background",
                        )

            parallax_value = cfg.get("parallax")
            if parallax_value is not None and not self._is_number(parallax_value):
                report.add_error(f"tilemap layer '{name}'.parallax must be a number if provided")
            elif parallax_value is not None:
                parallax = float(parallax_value)
                if not (0.0 <= parallax <= 2.0):
                    report.add_error(f"tilemap layer '{name}'.parallax must be within [0, 2] when provided")

            properties_value = cfg.get("properties") if isinstance(cfg, dict) else None
            if properties_value is not None and not isinstance(properties_value, dict):
                report.add_warning(
                    f"tilemap layer '{name}' has non-object 'properties'; ignoring",
                )

    def _normalize_tilemap_section(
        self,
        tilemap: Any,
        *,
        base_path: Path,
    ) -> dict[str, Any] | None:
        if not isinstance(tilemap, dict):
            return None
        path_value = tilemap.get("path")
        has_path = isinstance(path_value, str) and bool(path_value.strip())

        normalized: dict[str, Any] = {}
        for key in ("width", "height", "tilewidth", "tileheight"):
            value = tilemap.get(key)
            if isinstance(value, int):
                normalized[key] = int(value)

        normalized_layers: list[dict[str, Any]] = []
        if has_path:
            for name, cfg in self._iter_tilemap_layers(tilemap.get("layers")):
                properties = cfg.get("properties")
                prop_dict = dict(properties) if isinstance(properties, dict) else {}
                normalized_layers.append(
                    {
                        "name": name,
                        "draw": bool(cfg.get("draw", True)),
                        "collision": bool(cfg.get("collision", False)),
                        "z": cfg.get("z", "background"),
                        "parallax": cfg.get("parallax", 1.0),
                        "collision_tag": cfg.get("collision_tag"),
                        "properties": prop_dict,
                    }
                )

        normalized_tile_layers: list[dict[str, Any]] = []
        raw_tile_layers = tilemap.get("tile_layers")
        if isinstance(raw_tile_layers, list):
            for entry in raw_tile_layers:
                if not isinstance(entry, dict):
                    continue
                layer_id = entry.get("id")
                if not isinstance(layer_id, str) or not layer_id.strip():
                    continue
                properties = entry.get("properties")
                prop_dict = dict(properties) if isinstance(properties, dict) else {}
                tiles = entry.get("tiles")
                normalized_entry: dict[str, Any] = {
                    "id": layer_id.strip(),
                    "z": entry.get("z", -100),
                    "parallax": entry.get("parallax", 1.0),
                    "draw": bool(entry.get("draw", True)),
                    "collision": bool(entry.get("collision", False)),
                    "collision_tag": entry.get("collision_tag"),
                    "properties": prop_dict,
                }
                if isinstance(tiles, list):
                    normalized_entry["tiles"] = list(tiles)
                normalized_tile_layers.append(normalized_entry)

        if has_path:
            resolved_path = Path(str(path_value))
            if not resolved_path.is_absolute():
                resolved_path = (base_path / resolved_path).resolve()
            normalized["path"] = str(path_value)
            normalized["resolved_path"] = str(resolved_path)
            normalized["layers"] = normalized_layers

        overrides_value = tilemap.get("overrides")
        if isinstance(overrides_value, dict):
            normalized["overrides"] = copy.deepcopy(overrides_value)

        collision_layer_id = tilemap.get("collision_layer_id")
        if isinstance(collision_layer_id, str) and collision_layer_id.strip():
            normalized["collision_layer_id"] = collision_layer_id.strip()

        if normalized_tile_layers:
            normalized["tile_layers"] = normalized_tile_layers

        if not normalized:
            return None

        return normalized

    def _iter_tilemap_layers(self, raw_layers: Any) -> Iterable[tuple[str, dict[str, Any]]]:
        if isinstance(raw_layers, dict):
            for name, cfg in raw_layers.items():
                if isinstance(name, str) and isinstance(cfg, dict) and name.strip():
                    yield name.strip(), cfg
        elif isinstance(raw_layers, list):
            for entry in raw_layers:
                if not isinstance(entry, dict):
                    continue
                layer_name = entry.get("name")
                if isinstance(layer_name, str) and layer_name.strip():
                    yield layer_name.strip(), entry

    def _validate_behaviours(
        self,
        behaviours_value: Any,
        entity_label: str,
        report: ValidationReport,
        entity: Dict[str, Any],
    ) -> Set[str]:
        allowed_fields: Set[str] = set()
        if behaviours_value is None:
            return allowed_fields
        if not isinstance(behaviours_value, list):
            report.add_error(f"{entity_label}: 'behaviours' must be an array")
            return allowed_fields

        for index, entry in enumerate(behaviours_value):
            entry_label = f"{entity_label} behaviour[{index}]"
            normalized = self._normalize_behaviour_entry(entry)
            if normalized is None:
                report.add_error(f"{entry_label}: behaviour entries must define a type")
                continue

            behaviour_type = normalized.get("type")
            if not behaviour_type:
                report.add_error(f"{entry_label}: missing behaviour type")
                continue

            info = get_behaviour_info(behaviour_type)
            if info is None:
                report.add_error(f"{entry_label}: behaviour '{behaviour_type}' is not registered")
                continue

            field_names = {
                str(field.get("name"))
                for field in info.config_fields
                if field.get("name")
            }
            allowed_fields.update(field_names)

            params = normalized.get("params", {})
            # Settings given elsewhere on the object: its behaviour_config, or a field of its own. (Checked there.)
            elsewhere = {key: value for key, value in build_behaviour_config_map(entity, [normalized]).get(
                behaviour_type, {}).items() if key not in params and value is not None}
            self._validate_behaviour_params(
                entity_label,
                entry_label,
                behaviour_type,
                params,
                report,
                elsewhere,
            )
            kinds = {str(field.get("name")): str(field.get("type", "string")) for field in info.config_fields}
            for key, value in elsewhere.items():
                state = ("UNKNOWN PARAM" if key not in kinds else "OK" if self._value_matches_type(value, kinds[key])
                         else f"TYPE MISMATCH expected {kinds[key]}")
                shown = f"{len(value)} entries" if isinstance(value, (dict, list)) else self._format_param_value(value)
                report.add_behaviour_detail(entity_label, behaviour_type, f"param {key} = {shown} ({state})")

        return allowed_fields

    def _validate_behaviour_params(
        self,
        entity_label: str,
        entry_label: str,
        behaviour_type: str,
        params: Any,
        report: ValidationReport,
        elsewhere: Dict[str, Any],
    ) -> None:
        if not isinstance(params, dict):
            report.add_error(f"{entry_label}: params must be an object when provided")
            report.add_behaviour_detail(
                entity_label,
                behaviour_type,
                "params value must be an object",
            )
            return

        if not params and not elsewhere:
            report.add_behaviour_detail(entity_label, behaviour_type, "no params provided")
        param_defs = get_behaviour_param_defs(behaviour_type)
        provided_keys = {*params, *elsewhere}
        if param_defs:
            missing_required = [k for k, spec in param_defs.items() if spec.default is None and k not in provided_keys]
            if missing_required:
                report.add_warning(f"{entry_label}: missing required params: {', '.join(missing_required)}")
                for key in missing_required:
                    report.add_behaviour_detail(
                        entity_label,
                        behaviour_type,
                        f"param {key} missing (REQUIRED)",
                    )
        if not params:
            return

        if not param_defs and params:
            report.add_behaviour_detail(entity_label, behaviour_type, "behaviour does not declare PARAM_DEFS")
        for key, value in params.items():
            spec = param_defs.get(key)
            display_value = self._format_param_value(value)
            if spec is None:
                suggestion = self._suggest_param_name(key, param_defs)
                message = f"{entry_label}: unknown param '{key}'"
                if suggestion:
                    message += f" (did you mean '{suggestion}'?)"
                report.add_warning(message)
                detail = f"param {key} = {display_value} (UNKNOWN PARAM"
                if suggestion:
                    detail += f", did you mean {suggestion}?"
                detail += ")"
                report.add_behaviour_detail(entity_label, behaviour_type, detail)
                continue
            expected = param_kind(getattr(spec, "type", None))
            if not self._value_matches_type(value, expected):
                report.add_error(
                    f"{entry_label}: param '{key}' must be of type {expected}, got {self._type_name(value)}",
                )
                detail = f"param {key} = {display_value} (TYPE MISMATCH expected {expected})"
                report.add_behaviour_detail(entity_label, behaviour_type, detail)
                continue
            report.add_behaviour_detail(
                entity_label,
                behaviour_type,
                f"param {key} = {display_value} (OK)",
            )

    def _validate_behaviour_config(
        self,
        entry_label: str,
        config: Dict[str, Any],
        info,
        report: ValidationReport,
    ) -> None:
        spec_by_name = {
            str(field.get("name")): field
            for field in info.config_fields
            if field.get("name")
        }
        for key, value in config.items():
            if key == "type":
                continue
            spec = spec_by_name.get(key)
            if spec is None:
                report.add_warning(f"{entry_label}: unknown config field '{key}'")
                continue
            expected_type = str(spec.get("type", "string"))
            if not self._value_matches_type(value, expected_type):
                report.add_error(
                    f"{entry_label}: field '{key}' must be of type {expected_type}, got {self._type_name(value)}",
                )

    @staticmethod
    def _warn_choice_items(dialogue: Any, where: str, report: ValidationReport) -> None:
        """A malformed ``give_item`` / ``take_item`` / ``require_items`` is a warning: the runtime ignores it (it never
        drops the entity or blocks a save)."""
        for problem in choice_item_errors(dialogue):
            report.add_warning(f"{where}: {problem}")

    def _validate_behaviour_config_section(
        self,
        config_value: Any,
        entity_label: str,
        report: ValidationReport,
    ) -> None:
        if config_value is None:
            return
        if not isinstance(config_value, dict):
            report.add_error(f"{entity_label}: 'behaviour_config' must be an object when provided")
            return

        for behaviour_name, config in config_value.items():
            if not isinstance(behaviour_name, str) or not behaviour_name.strip():
                report.add_error(f"{entity_label}: behaviour_config keys must be non-empty strings")
                continue
            info = get_behaviour_info(behaviour_name)
            if info is None:
                report.add_error(
                    f"{entity_label}: behaviour_config references unknown behaviour '{behaviour_name}'",
                )
                continue
            if not isinstance(config, dict):
                report.add_error(
                    f"{entity_label}: behaviour_config['{behaviour_name}'] must be an object",
                )
                continue
            self._validate_behaviour_config(
                f"{entity_label} behaviour_config[{behaviour_name}]",
                config,
                info,
                report,
            )
            if behaviour_name == "Dialogue":
                self._warn_choice_items(config.get("dialogue"), f"{entity_label} behaviour_config[Dialogue]", report)

    def _require_string(
        self,
        entity: Dict[str, Any],
        field: str,
        report: ValidationReport,
        label: str,
        *,
        required: bool,
    ) -> None:
        value = entity.get(field)
        if value is None:
            if required:
                report.add_error(f"{label}: missing required field '{field}'")
            return
        if not isinstance(value, str):
            report.add_error(f"{label}: field '{field}' must be a string")

    def _require_number(
        self,
        entity: Dict[str, Any],
        field: str,
        report: ValidationReport,
        label: str,
        *,
        required: bool,
    ) -> None:
        value = entity.get(field)
        if value is None:
            if required:
                report.add_error(f"{label}: missing required field '{field}'")
            return
        if not self._is_number(value):
            report.add_error(f"{label}: field '{field}' must be a number")

    def _require_int(
        self,
        entity: Dict[str, Any],
        field: str,
        report: ValidationReport,
        label: str,
        *,
        required: bool = True,
        allow_zero: bool = False,
    ) -> None:
        value = entity.get(field)
        if value is None:
            if required:
                report.add_error(f"{label}: missing required field '{field}'")
            return
        if not isinstance(value, int):
            report.add_error(f"{label}: field '{field}' must be an integer")
            return
        if allow_zero:
            if value < 0:
                report.add_error(f"{label}: field '{field}' must be >= 0")
        elif value <= 0:
            report.add_error(f"{label}: field '{field}' must be > 0")

    def _require_positive_int(
        self,
        entity: Dict[str, Any],
        field: str,
        report: ValidationReport,
        label: str,
        *,
        required: bool = True,
    ) -> None:
        self._require_int(entity, field, report, label, required=required, allow_zero=False)

    def _format_entity_label(self, index: Optional[int], entity: Dict[str, Any]) -> str:
        name = entity.get("name", "<unnamed>")
        if index is None:
            return f"Entity '{name}'"
        return f"Entity[{index}] '{name}'"

    def _type_name(self, value: Any) -> str:
        return type(value).__name__

    def _is_number(self, value: Any) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool)

    def _value_matches_type(self, value: Any, expected: str) -> bool:
        expected = expected.lower()
        if expected == "bool":
            return isinstance(value, bool)
        if expected in {"float", "int"}:
            if not self._is_number(value):
                return False
            if expected == "int" and not isinstance(value, int):
                return False
            return True
        if expected == "string":
            return isinstance(value, str)
        if expected == "array":
            return isinstance(value, (list, tuple))
        if expected == "object":
            return isinstance(value, dict)
        return True

    @staticmethod
    def _format_param_value(value: Any) -> str:
        if isinstance(value, str):
            return f'"{value}"'
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return str(value)
        if value is None:
            return "null"
        return repr(value)

    def _suggest_param_name(self, candidate: str, param_defs: Dict[str, Any]) -> str | None:
        if not param_defs:
            return None
        names = list(param_defs.keys())
        matches = difflib.get_close_matches(candidate, names, n=1, cutoff=0.7)
        return matches[0] if matches else None


_FLAG_LISTS = ("set_flags", "clear_flags", "require_flags", "forbid_flags")


def _odd_flags(settings: Any, *, nested: bool = False) -> Iterable[tuple[str, str]]:
    """``(setting, flag)`` for each flag name with a "," or ";" in it, anywhere in ``settings``. Text in place of a list
    counts where the game takes it (``nested``: a dialogue's choice, a picture's rule); elsewhere it is an error already."""
    if isinstance(settings, list):
        for item in settings:
            yield from _odd_flags(item, nested=True)
    if not isinstance(settings, dict):
        return
    for key, value in settings.items():
        if key not in _FLAG_LISTS:
            yield from _odd_flags(value, nested=True)
            continue
        if isinstance(value, str):  # (set_flags takes text as one flag, the others split it on ",")
            value = [] if not nested else [value] if key == "set_flags" else value.split(",")
        for name in value if isinstance(value, (list, tuple, dict)) else ():
            if isinstance(name, str) and ("," in name or ";" in name):
                yield key, name


def _player_stats_on() -> bool:
    """Whether the project's config.json leaves the player stats on (they give the player's Health its maximum)."""
    from .config import load_config_json  # noqa: PLC0415
    from .paths import project_root  # noqa: PLC0415

    return bool(load_config_json(str(project_root() / "config.json")).get("player_stats_enabled", True))


def setting_warnings(scene: Dict[str, Any], loader: SceneLoader) -> list[str]:
    """What the game would silently do nothing with, or refuse, although the room's objects are valid each by itself:
    fields the room format doesn't have, flags written in one piece, and a name no object of the room has. For
    ``mesh validate``, never on load."""
    saved = "save_format_version" in scene  # (a save slot: its game state is no part of the room, as load_scene takes it)
    refused = not_in_the_format({key: value for key, value in scene.items() if not saved or key in SCENE_TOP_LEVEL_KEYS},
                                "scene.schema.json")
    out = [f"the game refuses this {'save' if saved else 'room'}: {refused}"] if refused else []
    from .lighting.cookies import OLD_EDITOR_COOKIES  # noqa: PLC0415

    lights = scene.get("lights")
    out += [f"light {i}: its cookie '{light['cookie_id']}' is no picture the game can find (it draws without one)"
            for i, light in enumerate(lights if isinstance(lights, list) else [])
            if isinstance(light, dict) and isinstance(light.get("cookie_id"), str) and light["cookie_id"]
            and light["cookie_id"] not in OLD_EDITOR_COOKIES and not resolve_path(light["cookie_id"]).exists()]
    hd2d = (scene.get("settings") or {}).get("hd2d") if isinstance(scene.get("settings"), dict) else None
    placed = hd2d.get("structures") if isinstance(hd2d, dict) else None
    out += [f"structure '{st.get('id')}': its move goes nowhere (every offset is 0 metres)"
            for st in (placed if isinstance(placed, list) else [])
            if isinstance(st, dict) and isinstance(st.get("move"), dict) and isinstance(st["move"].get("to"), dict)
            and not any(isinstance(v, (int, float)) and v for v in st["move"]["to"].values())]
    objects = scene.get("entities")
    objects = [entity for entity in objects if isinstance(entity, dict)] if isinstance(objects, list) else []
    built = [loader.apply_entity_defaults(entity) for entity in objects]
    names = {str(entity.get("mesh_name") or entity.get("name") or entity.get("prefab_id") or "") for entity in built} - {""}
    player = primary_player_payload(built)
    away: dict[str, frozenset[str]] = {}  # name -> the flags every object of that name waits for (none: one is there)
    for entity in built:
        called = str(entity.get("mesh_name") or entity.get("name") or entity.get("prefab_id") or "")
        waits = frozenset() if is_player_entity_payload(entity) else frozenset(gate_flags(entity)[0])
        away[called] = away[called] & waits if called in away else waits
    for index, entity in enumerate(built):
        raw = objects[index]
        label = loader._format_entity_label(index, raw)
        if raw.get("prefab_id"):  # (the room's file has nothing wrong; what the object gets from its prefab has)
            whole = {**{key: value for key, value in entity.items() if key != "prefab_id"}, "name": raw.get("name", "<unnamed>")}
            known = loader.validate_entity(raw, index=index).errors
            out += [f"{error} (from its prefab '{raw['prefab_id']}')"
                    for error in loader.validate_entity(whole, index=index).errors if error not in known]
        listed = {row["type"] for row in entity["behaviours"]}  # (settings left from a removed behaviour do nothing)
        config = {name: settings for name, settings in build_behaviour_config_map(entity, entity["behaviours"]).items()
                  if name in listed}
        own = {key: value for key, value in entity.items() if key not in ("behaviours", "behaviour_config")}
        for settings in (own, *config.values()):
            out += [f"{label}: {key} has a flag called '{name}'; give each flag its own entry"
                    for key, name in _odd_flags(settings)]
        for behaviour, settings in config.items():
            for key in ("target_name", "collect_by_name"):
                name = settings.get(key)
                # (one that waits for the same flags as this is there whenever this is)
                if isinstance(name, str) and away.get(name) and not away[name] <= set(gate_flags(entity)[0]):
                    out.append(f"{label}: {behaviour}'s {key} is '{name}', which is only in the room once flags are set: "
                               "it finds nothing until then")
                if not isinstance(name, str) or not name.strip() or name in names:
                    continue
                if name.casefold() == "player" and (player is None or behaviour in ("DamageOnTouch", "Collectible")):
                    continue  # (whoever is the player: player_identity.targets_named)
                near = difflib.get_close_matches(name.casefold(), [n.casefold() for n in names], n=1)
                hint = next((f" (did you mean '{n}'?)" for n in sorted(names) if near and n.casefold() == near[0]), "")
                out.append(f"{label}: {behaviour}'s {key} is '{name}', and nothing in this room has that name{hint}")
    if player is not None and not _player_stats_on():
        health = (build_behaviour_config_map(player, player["behaviours"]) or {}).get("Health")
        if health is not None and "Health" in {row["type"] for row in player["behaviours"]} and "max_hp" not in health:
            out.append("the player's Health names no maximum and the player stats are switched off (player_stats_enabled "
                       "in config.json): the player has 1 hit point out of 1; set Health's max_hp")
    return list(dict.fromkeys(out))


def environment_problems(scene: Dict[str, Any]) -> list[str]:
    """What of a room's weather, wind, water, campfires and HD-2D settings the game can't use, checked strictly as the
    operations check them (``mesh validate``, AI validation). A room loading sets each such part aside, or plays a
    fire's or river's number at its limit, and plays on (said in Studio and logged), so these are reported here rather
    than refusing the room."""
    from engine import room_name_card  # noqa: PLC0415
    from engine.fire import DEFAULTS, FireError, parse_fire  # noqa: PLC0415
    from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d  # noqa: PLC0415
    from engine.scene_particles import SceneParticlesError, parse_exposure, parse_particles  # noqa: PLC0415
    from engine.water import WaterError, parse_water  # noqa: PLC0415
    from engine.wind import WindError, parse_wind  # noqa: PLC0415

    problems: list[str] = []
    raw = scene.get("settings")
    settings: Dict[str, Any] = raw if isinstance(raw, dict) else {}
    wind = None
    try:
        wind = parse_wind(settings.get("wind"))
    except WindError as exc:
        problems.append(str(exc))
    try:
        parse_particles(settings.get("particles"), wind)
        parse_exposure(settings.get("weather_exposure"))
    except SceneParticlesError as exc:
        problems.append(f"settings.particles: {exc}")
    if not isinstance(settings.get("wet_ground", False), bool):
        problems.append(f"settings.wet_ground must be true or false (got {settings.get('wet_ground')!r})")
    try:
        room_name_card.check(settings.get("room_name_card"), room=True)
    except room_name_card.CardError as exc:
        problems.append(str(exc))
    if not isinstance(settings.get("minimap", True), bool):
        problems.append(f"settings.minimap must be true or false (got {settings.get('minimap')!r})")
    if settings.get("hd2d") is not None:
        w, h = settings.get("world_width"), settings.get("world_height")
        size = (float(w), float(h)) if isinstance(w, (int, float)) and isinstance(h, (int, float)) else None
        try:
            parse_hd2d(settings.get("hd2d"), map_size_px=size)
        except Hd2dSettingsError as exc:
            problems.append(str(exc))
    for k, entity in enumerate(scene.get("entities") or []):
        behaviours = entity.get("behaviours") if isinstance(entity, dict) else None
        if not isinstance(behaviours, list):
            continue
        configs = entity.get("behaviour_config")  # (not an object: validate_entity says so)
        water, fire = ((c if isinstance(c, dict) else {}) for c in (
            configs.get(name) if isinstance(configs, dict) else None for name in ("WaterSurface", "Campfire")))
        who = f"entities[{k}] ({entity.get('name') or entity.get('id')})"
        try:
            if "WaterSurface" in behaviours:
                parse_water(water)
        except WaterError as exc:
            problems.append(f"{who} water: {exc}")
        try:
            if "Campfire" in behaviours:  # (the game reads only its settings)
                parse_fire({key: value for key, value in fire.items() if key in DEFAULTS})
        except FireError as exc:
            problems.append(f"{who} campfire: {exc}")
    return problems
