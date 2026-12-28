from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from ..pathfinding import NavGrid
from ..scene_entity_gating import flag_names as flag_names  # (moved there: the room's loader reads it too)
from .registry import get_behaviour_info

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

BEHAVIOUR_META_EXPLICIT = "__explicit_behaviour_keys__"

TRIGGER_ZONE_CANONICAL = {"trigger_zone", "triggerzone"}
HITBOX_CANONICAL = {"hitbox"}
TRIGGER_ZONE_CLASSNAMES = {"TriggerZoneBehaviour"}
HITBOX_CLASSNAMES = {"Hitbox"}
ZONE_TARGET_TRIGGER = "trigger"
ZONE_TARGET_HITBOX = "hitbox"

def format_param_value(value: Any) -> str:
    """Helper to format values for console output."""
    if isinstance(value, str):
        return f"'{value}'"
    return str(value)

def format_behaviour_config_summary(config: Any) -> str:
    if not isinstance(config, dict) or not config:
        return ""
    parts = []
    for key in sorted(config):
        parts.append(f"{key}={format_param_value(config[key])}")
    return f"({', '.join(parts)})"

def normalize_behaviour_entry(entry: Any) -> dict[str, Any] | None:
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
            if key in {"type", "params", BEHAVIOUR_META_EXPLICIT}:
                continue
            params.setdefault(key, value)
        return {"type": behaviour_type, "params": params}

    return None

def prepare_behaviour_configs(
    behaviours: list[Any],
    include_metadata: bool = False,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for entry in behaviours:
        normalized = normalize_behaviour_entry(entry)
        if normalized is not None:
            results.append(normalized)
    return results

def strip_behaviour_metadata(config: dict[str, Any]) -> dict[str, Any]:
    if BEHAVIOUR_META_EXPLICIT in config:
        copy = dict(config)
        copy.pop(BEHAVIOUR_META_EXPLICIT, None)
        return copy
    return config

def prune_optional_behaviour_defaults(config: dict[str, Any]) -> dict[str, Any]:
    # Placeholder for future optimization
    return config

def build_behaviour_config_map(
    entity_data: dict[str, Any],
    behaviours: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    existing = entity_data.get("behaviour_config")
    if isinstance(existing, dict):
        for key, value in existing.items():
            if not isinstance(key, str):
                continue
            if isinstance(value, dict):
                merged[key] = dict(value)
            else:
                merged[key] = {}

    for entry in behaviours:
        behaviour_type = entry.get("type")
        if not isinstance(behaviour_type, str):
            continue
        params = entry.get("params")
        if isinstance(params, dict) and params:
            target = merged.setdefault(behaviour_type, {})
            target.update(params)

        info = get_behaviour_info(behaviour_type)
        if info and info.config_fields:
            for field in info.config_fields:
                field_name = field.get("name")
                if not field_name:
                    continue
                field_target = merged.get(behaviour_type)
                if isinstance(field_target, dict) and field_name in field_target:
                    continue
                if field_name in entity_data:
                    field_target = merged.setdefault(behaviour_type, {})
                    field_target[field_name] = entity_data[field_name]

    return merged

def ensure_behaviour_config_root(entity_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    root = entity_data.get("behaviour_config")
    if not isinstance(root, dict):
        root = {}
        entity_data["behaviour_config"] = root
        return root

    invalid_keys: list[Any] = []
    for key, value in root.items():
        if not isinstance(key, str):
            invalid_keys.append(key)
            continue
        if not isinstance(value, dict):
            root[key] = {}
    for key in invalid_keys:
        root.pop(key, None)
    return root

def is_trigger_behaviour(behaviour: Any) -> bool:
    behaviour_type = getattr(behaviour, "mesh_behaviour_type", None)
    canonical = str(behaviour_type or "").lower().replace("-", "_")
    class_name = behaviour.__class__.__name__
    return canonical in TRIGGER_ZONE_CANONICAL or class_name in TRIGGER_ZONE_CLASSNAMES

def is_hitbox_behaviour(behaviour: Any) -> bool:
    behaviour_type = getattr(behaviour, "mesh_behaviour_type", None)
    canonical = str(behaviour_type or "").lower().replace("-", "_")
    class_name = behaviour.__class__.__name__
    return canonical in HITBOX_CANONICAL or class_name in HITBOX_CLASSNAMES

def infer_zone_target_from_behaviour(behaviour: Any) -> str:
    if behaviour is None:
        return ZONE_TARGET_TRIGGER
    if is_hitbox_behaviour(behaviour):
        return ZONE_TARGET_HITBOX
    return ZONE_TARGET_TRIGGER

def describe_zone_behaviour(behaviour: Any) -> str:
    if behaviour is None:
        return "Zone"
    label = getattr(behaviour, "mesh_behaviour_type", None) or behaviour.__class__.__name__
    if label.endswith("Behaviour"):
        label = label[:-9]
    label = label.replace("_", " ").strip()
    return label or "Zone"

def parse_flag_list(text: str) -> list[str]:
    entries = []
    for chunk in str(text or "").split(","):
        cleaned = chunk.strip()
        if cleaned:
            entries.append(cleaned)
    return entries


GATE_FLAG_KEYS = ("require_flags", "forbid_flags", "forbidden_flags")


def without_gate_flags(data: dict[str, Any]) -> dict[str, Any]:
    """``data`` without the flags that say whether the object is in the room."""
    return {key: value for key, value in data.items() if key not in GATE_FLAG_KEYS}


def merge_entity_data(entity: Any, config: dict[str, Any] | None) -> dict[str, Any]:
    """A behaviour's settings: the entity's own fields, then what its behaviour config says."""
    return {**(getattr(entity, "mesh_entity_data", {}) or {}), **(config or {})}


def _object_passes(entity: Any, window: BehaviourWindow) -> bool:
    """Whether the object's own flags (its ``require_flags`` / ``forbid_flags``, or its Show when) hold now."""
    from ..scene_entity_gating import entity_passes_flag_gates  # noqa: PLC0415

    data = getattr(entity, "mesh_entity_data", None)
    return not isinstance(data, dict) or bool(entity_passes_flag_gates(data, get_flag=window.get_flag))


def object_allows(behaviour: Any) -> bool:
    """Whether a behaviour of a room object that its conditions keep (engine.scene_runtime.live_conditions) may act. Its
    object's flags are no condition of its behaviours (they are what keeps the object in the room, and the event that took
    them away still has to be answered), but once an act of its own has taken them away (``acted``) it does not act
    again until they are back: a reward that stops itself pays once. Anything else (a game's own object, the player)
    is not held."""
    if getattr(behaviour.entity, "mesh_live_gated", False) is not True or not getattr(behaviour, "_mesh_flags_taken", False):
        return True
    if _object_passes(behaviour.entity, behaviour.window):
        behaviour._mesh_flags_taken = False
        return True
    return False


def acted(behaviour: Any) -> None:
    """A behaviour of a kept object has acted: did that take its object's flags away?"""
    if getattr(behaviour.entity, "mesh_live_gated", False) is True and not _object_passes(behaviour.entity, behaviour.window):
        behaviour._mesh_flags_taken = True


def payload_matches(wanted: dict[str, Any], payload: dict[str, Any]) -> bool:
    """Whether an event's payload has every value an event filter asks for (an empty filter asks for none)."""
    return all(payload.get(key) == value for key, value in wanted.items())


def try_rumble(window: BehaviourWindow, intensity: float, duration_s: float) -> None:
    """Shake the pad, if there is one: a pad that fails is no reason to stop the game."""
    manager = getattr(window.input_controller, "manager", None)
    rumble = getattr(manager, "rumble", None)
    if callable(rumble):
        try:
            rumble(float(intensity), float(duration_s), 0)
        except Exception:
            return


def play_blocked(window: BehaviourWindow) -> bool:
    """Whether combat waits: paused, game over, a conversation showing or input locked (a cutscene: SequencePlayer locks
    input by default)."""
    if window.paused or window.game_over:
        return True
    is_dialogue = window.is_dialogue_active
    if callable(is_dialogue) and is_dialogue():
        return True
    locked = window.is_input_locked
    return bool(callable(locked) and locked() is True)


def scene_sprites(window: BehaviourWindow) -> list[Any]:
    """Every object in the room."""
    scene = window.scene_controller
    getter = getattr(scene, "get_all_entities", None)
    if callable(getter):
        return list(getter())
    sprites = getattr(scene, "all_sprites", None)
    return [] if sprites is None else list(sprites)


def chased_id(sprite: Any) -> str:
    """How ChaseTarget and PatrolChase name a target: its authored id, else its name."""
    data = getattr(sprite, "mesh_entity_data", None)
    if isinstance(data, dict):
        raw = data.get("id") or data.get("entity_id")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
    raw = getattr(sprite, "mesh_name", None)
    return str(raw).strip() if raw is not None else ""


def path_grid(window: BehaviourWindow) -> NavGrid | None:
    """The room's walkable grid, or None when it has no tilemap to make one from."""
    getter = getattr(window.scene_controller, "get_nav_grid", None)
    grid = getter() if callable(getter) else None
    if isinstance(grid, NavGrid) or all(callable(getattr(grid, name, None)) for name in ("world_to_tile", "tile_center_world")):
        return cast(NavGrid, grid)
    return None
