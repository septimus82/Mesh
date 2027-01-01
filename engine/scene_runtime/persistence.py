from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any, Callable, Container, Dict, Iterator

from engine.log_utils import get_logger
from engine.scene_entity_gating import entity_passes_flag_gates, is_player_entity_payload
from engine.scene_runtime.saved_world import AUTHORED, carried
from engine.swallowed_exceptions import _log_swallow

logger = get_logger(__name__)

if TYPE_CHECKING:
    from ..scene_controller_core import SceneController


def build_scene_snapshot(controller: SceneController, compact: bool = False, *, for_save: bool = False) -> Dict[str, Any]:
    """Build a JSON-serializable snapshot of the current scene state. ``for_save``: without what a save leaves to its room
    (``saved_world.slim``: the map, the settings ...), which is then never copied."""
    from ..scene_serializer import compact_scene_payload, strip_runtime_tilemap_fields

    filled_in_room = getattr(controller, "filled_in_room", None)
    # A scene filled in for this call is ours: its parts, and the live objects' own data, go into it as they are, and
    # apply_scene_defaults (below) copies the whole once. Anything else is the game's, and is copied before it's touched.
    ours = for_save and callable(filled_in_room) and callable(getattr(controller.window.scene_loader, "filled_in", None))
    if ours:
        authored_payload = controller.filled_in_room((*AUTHORED, "settings"))
        ours = isinstance(authored_payload, dict) and authored_payload is not controller._loaded_scene_source_data \
            and authored_payload is not controller._loaded_from_save
    else:
        authored_payload = filled_in_room() if callable(filled_in_room) else getattr(controller, "_loaded_scene_source_data", None)
    if not isinstance(authored_payload, dict):
        authored_payload = getattr(controller, "loaded_scene_data", {})

    # Start from the authored scene, not the runtime scene. Runtime scene data can
    # contain resolved encounter placeholders, injected lighting state, and other
    # transient values that are not valid authored scene JSON.
    snapshot = (authored_payload if ours else copy.deepcopy(authored_payload)) if isinstance(authored_payload, dict) else {}

    # Update settings
    if "settings" not in snapshot:
        snapshot["settings"] = {}

    # Update camera state in settings. With no camera block (or one that isn't an object) a new one is attached to the
    # snapshot before the live zoom is written into it (a detached default dict would drop the zoom on save).
    camera_settings = snapshot["settings"].get("camera")
    if not isinstance(camera_settings, dict):
        camera_settings = {}
        snapshot["settings"]["camera"] = camera_settings

    camera_settings["zoom"] = {
        "initial": controller.window.camera_controller.zoom_state.current,
        "target": controller.window.camera_controller.zoom_state.target,
        "speed": controller.window.camera_controller.zoom_state.speed,
        "min": controller.window.camera_controller.zoom_state.min_zoom,
        "max": controller.window.camera_controller.zoom_state.max_zoom,
    }

    # Update global state
    game_state_controller = getattr(controller.window, "game_state_controller", None)
    if game_state_controller is not None:
        snapshot["state"] = game_state_controller.export_state()
    else:
        snapshot["state"] = controller.window.game_state.snapshot()

    authored_entities = snapshot.get("entities")
    entities = ([e if ours else copy.deepcopy(e) for e in authored_entities if isinstance(e, dict)]
                if isinstance(authored_entities, list) else [])

    room_counts = getattr(controller, "_room_idless", None)  # (None: not loaded from a save: nothing is save-only)
    from_save_only = (carried(entities, room_counts, getattr(controller, "_room_file_ids", None))
                      if room_counts is not None else set())
    updated_entity_indexes: set[int] = set()
    for _sprite, index, live in list(live_objects(controller, entities, from_save_only, shared=ours)):
        if index is None:
            entities.append(live)
        else:
            entities[index] = live
            updated_entity_indexes.add(index)

    getter = getattr(controller.window, "get_flag", None)
    kept_entities: list[dict[str, Any]] = []
    for place, entity in enumerate(entities):
        if place not in updated_entity_indexes:
            # B-09: an object only the last save carried, with no live sprite, is gone as it is in play (a projectile
            # that expired, a monster defeated since: another may use its id); a flag-gated one has no sprite for another
            # reason and stays.
            if place in from_save_only and entity_passes_flag_gates(entity, get_flag=getter if callable(getter) else None):
                continue
            _remove_runtime_only_entity_fields(entity)
        kept_entities.append(entity)

    snapshot["entities"] = kept_entities

    # Tilemap overrides (inline painted tiles)
    if not ours and controller.tilemap_instance and controller.tilemap_instance.layer_data:
        tilemap = snapshot.get("tilemap") or {}
        if not isinstance(tilemap, dict):
            tilemap = {}
        if isinstance(tilemap.get("tile_layers"), list):
            # The inline-layers format has no "overrides": its tiles are the painted data.
            for entry in tilemap["tile_layers"]:
                tiles = controller.tilemap_instance.layer_data.get(str(entry.get("id"))) if isinstance(entry, dict) else None
                if tiles is not None:
                    entry["tiles"] = list(tiles)
        else:
            overrides = tilemap.get("overrides") or {}
            if not isinstance(overrides, dict):
                overrides = {}
            overrides["layers"] = dict(controller.tilemap_instance.layer_data)
            tilemap["overrides"] = overrides
        snapshot["tilemap"] = tilemap
    strip_runtime_tilemap_fields(snapshot)

    # Normalize using SceneLoader to ensure valid schema
    # We use a temporary loader instance or the existing one
    snapshot = controller.window.scene_loader.apply_scene_defaults(snapshot)

    if compact:
        snapshot = compact_scene_payload(snapshot)

    return snapshot


def live_objects(controller: Any, entities: list[dict[str, Any]],
                 from_save_only: Container[int] = (), *, shared: bool = False) -> Iterator[tuple[Any, int | None, dict[str, Any]]]:
    """Each live object a save holds: ``(sprite, index, object)``, as it is now. ``entities``: the room's objects, filled
    in; ``index`` is the one the sprite is (each is one sprite's at most), None for an object play made.
    ``from_save_only``: the indexes of those that only a loaded save has (``saved_world.carried``). ``shared``: each object
    is a new dict, but what its fields hold is the game's own, not a copy: for a caller that copies the whole at once."""
    take: Callable[[Any], Any] = (lambda value: value) if shared else copy.deepcopy

    def _coerce_scene_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except Exception:
            _log_swallow("scene_snapshot_float", "Error coercing scene float")
            return float(default)

    authored_entity_by_key: dict[tuple[str, str], list[int]] = {}
    for entity_index, entity in enumerate(entities):
        has_id = isinstance(entity.get("id"), str) and entity["id"].strip()
        for key_name in ("id",) if has_id else ("name", "mesh_name", "prefab_id"):
            value = entity.get(key_name)
            if isinstance(value, str) and value.strip():
                authored_entity_by_key.setdefault((key_name, value.strip()), []).append(entity_index)

    updated_entity_indexes: set[int] = set()
    # A sprite whose own data equals an authored entry is that entry (claimed first, so a clone listed before its
    # original cannot take the original's entry); each entry is claimed by at most one sprite.
    exact_entry: dict[int, int] = {}
    reserved: set[int] = set()
    for sprite in controller.all_sprites:
        own = getattr(sprite, "mesh_entity_data", None)
        if isinstance(own, dict):
            index = next((i for i in _authored_candidates(own, authored_entity_by_key)
                          if i not in reserved and entities[i] == own), None)
            if index is not None:
                exact_entry[id(sprite)] = index
                reserved.add(index)

    for sprite in controller.all_sprites:
        if getattr(sprite, "mesh_unsaved", False):
            continue  # (never saved: a dropped coin, engine.behaviours.coin_pickup)
        # Start with the original entity data if available
        entity_data = getattr(sprite, "mesh_entity_data", {})
        if not isinstance(entity_data, dict):
            entity_data = {}

        authored_entity_index = exact_entry.get(id(sprite))
        if authored_entity_index is None:
            authored_entity_index = _find_authored_entity_index_for_sprite(
                entity_data, authored_entity_by_key, updated_entity_indexes | reserved
            )
        # An entry only a save carries is this object's own, or that of one gone whose id it uses: written from the object
        # alone, or a chest spawned under a defeated monster's id would come back as the monster.
        current_data = {}
        if authored_entity_index is not None and authored_entity_index not in from_save_only:
            current_data = dict(entities[authored_entity_index]) if shared else copy.deepcopy(entities[authored_entity_index])
        _merge_authored_entity_fields(current_data, entity_data, take)

        # Update core transform properties
        current_data["x"] = _coerce_scene_float(getattr(sprite, "center_x", 0.0))
        current_data["y"] = _coerce_scene_float(getattr(sprite, "center_y", 0.0))
        scale = getattr(sprite, "scale", 1.0)
        if isinstance(scale, tuple):  # (arcade 3: (x, y), as editor_runtime/state.py reads it)
            # ponytail: the schema holds one number, so y is dropped for a non-uniform sprite; a per-axis
            # scale field in the schema would be the upgrade.
            scale = scale[0] if scale else 1.0
        current_data["scale"] = _coerce_scene_float(scale, 1.0)
        current_data["rotation"] = _coerce_scene_float(getattr(sprite, "angle", 0.0))

        # Update layer if changed
        # We need to find which layer this sprite is currently in
        found_layer = None
        for layer_name, layer in controller.layers.items():
            if sprite in layer:
                found_layer = layer_name
                break
        if found_layer:
            current_data["layer"] = found_layer

        # Update behaviour config
        # The sprite.mesh_behaviour_configs list holds the runtime config
        # We should sync this back to the entity data
        behaviour_configs = getattr(sprite, "mesh_behaviour_configs", [])
        if behaviour_configs:
            normalized_behaviours: list[dict[str, Any]] = []
            for cfg in behaviour_configs:
                if not isinstance(cfg, dict):
                    continue
                behaviour_type = cfg.get("type")
                if not behaviour_type:
                    continue
                params_raw = cfg.get("params")
                params: dict[str, Any] = dict(params_raw) if isinstance(params_raw, dict) else {}
                normalized_behaviours.append(
                    {
                        "type": behaviour_type,
                        "params": params,
                    }
                )
            if normalized_behaviours:
                current_data["behaviours"] = normalized_behaviours

        _remove_runtime_only_entity_fields(current_data)

        if authored_entity_index is not None:
            updated_entity_indexes.add(authored_entity_index)
        yield sprite, authored_entity_index, current_data


_AUTHORED_ENTITY_FIELDS = {
    "alpha",
    "animation_blend",
    "animation_frame_rate",
    "animation_root_motion",
    "animation_state",
    "animations",
    "behaviour_config",
    "behaviours",
    "collision_poly",
    "components",  # e.g. a feet collider: without it a loaded player collides with its whole sprite
    "depth_z",
    "dialogue",
    "dialogue_lines",
    "elevation",  # HD-2D height (engine.hd2d): without it a loaded NPC on a platform drops to the ground
    "encounter_cost",
    "encounter_group",
    "feet",  # E40: without it a runtime-spawned frame-footed entity floats again after a load
    "feet_up",
    "facing",  # an arrival spot's facing (E18); never the player's live one (_merge_authored_entity_fields)
    "flip_x",
    "follow_speed",
    "follow_target",
    "forbid_flags",
    "id",
    "layer",
    "mesh_name",
    "name",
    "occluder_poly",
    "on_trigger",
    "patrol_points",
    "patrol_speed",
    "prefab_id",
    "prefab_overrides",
    "render_layer",
    "require_flags",
    "rotation",
    "scale",
    "solid",
    "spawn_id",
    "sprite",
    "sprite_sheet",
    "tag",
    "tags",
    "tint",
    "trigger_radius",
    "trigger_target",
    "type",
    "variant_id",
    "x",
    "y",
}


_SPRITE_SYNC_ENTITY_FIELDS = {
    "alpha",
    "behaviour_config",
    "behaviours",
    "collision_poly",
    "depth_z",
    "elevation",  # changes as an HD-2D character climbs stairs: the floor it stands on is saved with it
    "layer",
    "mesh_name",
    "occluder_poly",
    "prefab_overrides",
    "render_layer",
    "rotation",
    "scale",
    "solid",
    "tag",
    "tags",
    "tint",
    "x",
    "y",
}

_PREFAB_OWNED_ENTITY_FIELDS = {"name", "sprite"}


def _authored_candidates(
    entity_data: dict[str, Any], authored_entity_by_key: dict[tuple[str, str], list[int]]
) -> list[int]:
    """The authored entries that may be this sprite's (authored order): those with its id; for a sprite without one,
    those without one that share the first of name/mesh_name/prefab_id that matches any. Never one with another id: that
    is another object, and the sprite was spawned in play (a dropped potion like the one picked up from the room)."""
    own_id = entity_data.get("id")
    if isinstance(own_id, str) and own_id.strip():
        return authored_entity_by_key.get(("id", own_id.strip()), [])
    for key_name in ("name", "mesh_name", "prefab_id"):
        value = entity_data.get(key_name)
        if isinstance(value, str) and value.strip():
            candidates = authored_entity_by_key.get((key_name, value.strip()))
            if candidates:
                return candidates
    return []


def _find_authored_entity_index_for_sprite(
    entity_data: dict[str, Any],
    authored_entity_by_key: dict[tuple[str, str], list[int]],
    claimed: set[int],
) -> int | None:
    """The first unclaimed authored entry sharing the sprite's key, or None. An entry is claimed by at most one sprite.
    When the key matches only claimed entries the sprite is another entity sharing it (e.g. a console clone): it gets
    no entry, so the caller emits it as its own record instead of merging it into the first, and that is logged."""
    candidates = _authored_candidates(entity_data, authored_entity_by_key)
    free = [i for i in candidates if i not in claimed]
    if candidates and not free:
        logger.warning("scene snapshot: %s is shared by more live entities than authored entries; "
                       "the extra one is saved as its own entity", entity_data.get("id") or entity_data.get("name"))
    return free[0] if free else None


def _merge_authored_entity_fields(target: dict[str, Any], source: dict[str, Any],
                                  take: Callable[[Any], Any] = copy.deepcopy) -> None:
    is_existing_authored_entity = bool(target)
    has_prefab = isinstance(target.get("prefab_id"), str) and bool(str(target.get("prefab_id")).strip())
    for key, value in source.items():
        if key.startswith("x_"):
            target[key] = take(value)
            continue
        if key not in _AUTHORED_ENTITY_FIELDS:
            continue
        if key == "facing" and is_player_entity_payload(source):
            continue  # (PlayerController writes the player's every frame: play, not the room's; saves keep it in meta)
        if is_existing_authored_entity:
            if key not in _SPRITE_SYNC_ENTITY_FIELDS:
                continue
            if has_prefab and key in _PREFAB_OWNED_ENTITY_FIELDS:
                continue
        if key in _AUTHORED_ENTITY_FIELDS:
            target[key] = take(value)


def _remove_runtime_only_entity_fields(entity: dict[str, Any]) -> None:
    for key in list(entity.keys()):
        if key.startswith("_"):
            entity.pop(key, None)
            continue
        if key not in _AUTHORED_ENTITY_FIELDS and not key.startswith("x_"):
            entity.pop(key, None)
    if isinstance(entity.get("prefab_id"), str) and str(entity.get("prefab_id")).strip():
        for key in _PREFAB_OWNED_ENTITY_FIELDS:
            entity.pop(key, None)


def apply_scene_state(controller: SceneController, state_block: Any) -> None:
    if not isinstance(state_block, dict):
        return
    game_state_controller = controller.window.game_state_controller
    if game_state_controller is None:
        return
    game_state_controller.import_state(state_block)


def snapshot_player_state(controller: SceneController) -> dict[str, Any] | None:
    player = controller._find_player_sprite()
    if player is None:
        return None
    return {
        "position": (float(player.center_x), float(player.center_y)),
    }


def restore_player_state(controller: SceneController, snapshot: dict[str, Any] | None) -> None:
    if not snapshot:
        return
    player = controller._find_player_sprite()
    if player is None:
        return
    position = snapshot.get("position")
    if isinstance(position, (tuple, list)) and len(position) == 2:
        controller.apply_entity_mutation(player, x=float(position[0]), y=float(position[1]))


def snapshot_camera_state(controller: SceneController) -> dict[str, Any] | None:
    camera = controller.window.camera
    if camera is None:
        return None
    return {
        "position": controller.window.get_camera_center(),
        "zoom": controller.window.camera_controller.zoom_state.current,
        "target": controller.window.camera_controller.zoom_state.target,
    }


def restore_camera_state(controller: SceneController, snapshot: dict[str, Any] | None) -> None:
    if not snapshot:
        return
    camera = controller.window.camera
    if camera is None:
        return

    controller.window.camera_controller.arrival_at = None  # (put back on purpose: the first follow doesn't cut it)
    pos = snapshot.get("position")
    if pos:
        move_to = getattr(camera, "move_to", None)
        if callable(move_to):
            move_to(pos, speed=1.0)
        else:
            setattr(camera, "position", pos)

    zoom = snapshot.get("zoom")
    target_zoom = snapshot.get("target")
    if zoom is not None:
        controller.window.camera_controller.zoom_state.current = float(zoom)
    if target_zoom is not None:
        controller.window.camera_controller.zoom_state.target = float(target_zoom)
