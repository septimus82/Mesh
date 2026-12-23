from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any

_MISSING = object()


@dataclass(frozen=True, slots=True)
class DiffRow:
    key: str
    base_value: Any
    override_value: Any
    effective_value: Any


def compute_prefab_override_diff(
    base: dict[str, Any] | None,
    effective: dict[str, Any] | None,
    overrides: dict[str, Any] | None,
) -> list[DiffRow]:
    """Build deterministic diff rows for prefab overrides."""
    base_dict = base if isinstance(base, dict) else {}
    effective_dict = effective if isinstance(effective, dict) else {}
    overrides_dict = overrides if isinstance(overrides, dict) else {}

    rows: list[DiffRow] = []
    for key in sorted(str(k) for k in overrides_dict.keys()):
        override_value = overrides_dict.get(key)
        base_value = _lookup_path_value(base_dict, key)
        effective_value = _lookup_path_value(effective_dict, key)
        if effective_value is _MISSING:
            effective_value = override_value
        rows.append(
            DiffRow(
                key=key,
                base_value=None if base_value is _MISSING else base_value,
                override_value=override_value,
                effective_value=None if effective_value is _MISSING else effective_value,
            )
        )
    return rows


def apply_override_delta(
    entity_json: dict[str, Any],
    key: str,
    new_value: Any,
) -> dict[str, Any]:
    """Return an updated entity json with a prefab override applied."""
    if not isinstance(entity_json, dict):
        return entity_json
    override_key = str(key or "").strip()
    if not override_key:
        return entity_json

    updated = dict(entity_json)
    overrides = entity_json.get("prefab_overrides")
    override_copy: dict[str, Any]
    if isinstance(overrides, dict):
        override_copy = copy.deepcopy(overrides)
    else:
        override_copy = {}

    override_copy[override_key] = copy.deepcopy(new_value)
    updated["prefab_overrides"] = _sorted_dict(override_copy)
    return updated


def revert_override_key(entity_json: dict[str, Any], key: str) -> dict[str, Any]:
    """Return an updated entity json with a prefab override removed."""
    if not isinstance(entity_json, dict):
        return entity_json
    override_key = str(key or "").strip()
    if not override_key:
        return entity_json

    overrides = entity_json.get("prefab_overrides")
    if not isinstance(overrides, dict) or override_key not in overrides:
        return entity_json

    updated = dict(entity_json)
    override_copy = copy.deepcopy(overrides)
    override_copy.pop(override_key, None)
    if override_copy:
        updated["prefab_overrides"] = _sorted_dict(override_copy)
    else:
        updated.pop("prefab_overrides", None)
    return updated


def clear_all_overrides(entity_json: dict[str, Any]) -> dict[str, Any]:
    """Return an updated entity json with prefab overrides cleared."""
    if not isinstance(entity_json, dict):
        return entity_json
    if "prefab_overrides" not in entity_json:
        return entity_json
    updated = dict(entity_json)
    updated.pop("prefab_overrides", None)
    return updated


def _sorted_dict(values: dict[str, Any]) -> dict[str, Any]:
    return {key: values[key] for key in sorted(values.keys())}


def _lookup_path_value(root: dict[str, Any], path: str) -> Any:
    if not path:
        return _MISSING
    parts = path.split(".")
    current: Any = root
    for part in parts:
        if not isinstance(current, dict):
            return _MISSING
        if part not in current:
            return _MISSING
        current = current.get(part)
    return current
