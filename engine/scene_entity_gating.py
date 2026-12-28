from __future__ import annotations

from typing import Any, Callable, Iterable

from engine.player_identity import is_player_payload

NAME = "ConditionalActivator"


def _normalize_flag_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if isinstance(v, str) and v.strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def flag_names(value: Any) -> list[str]:
    """The flags a behaviour's setting names: a list's items, or text split on "," and ";"; blanks dropped. (An object's
    own ``require_flags`` is read by ``_normalize_flag_list``, which takes text as one flag.)"""
    if isinstance(value, str):
        value = value.replace(";", ",").split(",")
    if not isinstance(value, (list, tuple)):
        return []
    return [name for entry in value if (name := str(entry or "").strip())]


def is_player_entity_payload(entity: Any) -> bool:
    """Whether a room's object (its authored payload) is the player: engine.player_identity.is_player_payload (tag
    or tags, any case; the shared player's prefab; a PlayerController). Flags never gate it, and room memory never
    remembers it as removed (#750)."""
    return is_player_payload(entity)


def activator_flags(entity: dict[str, Any]) -> tuple[list[str], list[str]]:
    """The flags of an object's "Show when" (its ConditionalActivator), as the behaviour reads them: its settings
    (``behaviour_config``, then the entry's ``params``) over the object's own fields, ``flags`` / ``forbidden_flags`` as
    other names, text split on "," and ";". ``([], [])`` without one."""
    behaviours = entity.get("behaviours")
    if not isinstance(behaviours, list):
        return [], []
    found: dict[str, Any] | None = None
    for entry in behaviours:
        if entry == NAME or isinstance(entry, dict) and entry.get("type") == NAME:
            found = entry.get("params") if isinstance(entry, dict) else None
            break
    else:
        return [], []
    root = entity.get("behaviour_config")
    mine = root.get(NAME) if isinstance(root, dict) else None
    merged = {**entity, **(mine if isinstance(mine, dict) else {}), **(found if isinstance(found, dict) else {})}
    return (flag_names(merged.get("require_flags") or merged.get("flags")),
            flag_names(merged.get("forbid_flags") or merged.get("forbidden_flags")))


def gate_flags(entity: dict[str, Any]) -> tuple[list[str], list[str]]:
    """``(flags that must be set, flags that must be clear)`` for an object to be in the room: its own
    ``require_flags`` / ``forbid_flags`` and its "Show when"'s together (all of them must hold)."""
    need, never = activator_flags(entity)
    need = _normalize_flag_list(entity.get("require_flags")) + need
    never = _normalize_flag_list(entity.get("forbid_flags")) + never
    return list(dict.fromkeys(need)), list(dict.fromkeys(never))


def entity_passes_flag_gates(entity: Any, *, get_flag: Callable[[str, bool], bool] | None) -> bool:
    if not isinstance(entity, dict):
        return False
    if is_player_entity_payload(entity):
        return True
    if not callable(get_flag):
        return True

    require_flags, forbid_flags = gate_flags(entity)

    for flag in require_flags:
        if not bool(get_flag(flag, False)):
            return False
    for flag in forbid_flags:
        if bool(get_flag(flag, False)):
            return False
    return True


def runtime_entity_passes_flag_gates(entity: Any, *, get_flag: Callable[[str, bool], bool] | None) -> bool:
    """
    Return True when a runtime sprite/entity should be considered "active" for interactions.

    Supports:
    - Sprite-like objects with `mesh_entity_data` dict payload
    - Raw authored payload dicts
    """
    if isinstance(entity, dict):
        return entity_passes_flag_gates(entity, get_flag=get_flag)
    payload = getattr(entity, "mesh_entity_data", None)
    if isinstance(payload, dict):
        return entity_passes_flag_gates(payload, get_flag=get_flag)
    return True


def filter_entities_by_flags(
    entities: Iterable[Any],
    *,
    get_flag: Callable[[str, bool], bool] | None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ent in entities:
        if entity_passes_flag_gates(ent, get_flag=get_flag):
            out.append(ent)
    return out


def entity_hidden_by_show_when(entity: Any) -> bool:
    """Whether a ConditionalActivator on ``entity`` keeps it hidden now. By the behaviour's name, as ``water.active``
    does: a module imported again (the headless import sweep test) registers a new class, which ``isinstance``
    against the old one misses. The door's rule (SceneTransition), and the minimap's."""
    return any(type(b).__name__ == "ConditionalActivator" and not b._requirements_met()
               for b in getattr(entity, "mesh_behaviours_runtime", None) or ())
