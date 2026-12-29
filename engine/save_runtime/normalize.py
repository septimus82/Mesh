from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from engine.diagnostics import Diagnostic, DiagnosticLevel, sort_diagnostics
from engine.log_utils import normalize_path

_KNOWN_TOP_LEVEL_ORDER: tuple[str, ...] = (
    "save_format_version",
    "save_schema_version",
    "version",
    "meta",
    "world_file",
    "world_id",
    "scene_path",
    "scene_id",
    "spawn_zone_id",
    "gold",
    "flags",
    "game_state",
    "state",
    "saved_flags",
    "saved_entities",
    "saved_quests",
    "saved_runners",
    "saved_time",
)

_DEFAULTS: dict[str, Any] = {
    "saved_flags": {},
    "saved_entities": {"schema_version": 1, "entities": []},
    "saved_quests": {"schema_version": 1, "quests": {}},
    "saved_runners": {},
    "saved_time": {},
}

_SAVE_HINT_KEYS: frozenset[str] = frozenset(
    {
        "save_format_version",
        "save_schema_version",
        "game_state",
        "state",
        "saved_entities",
        "saved_quests",
        "flags",
        "gold",
        "world_file",
        "scene_id",
        "scene_path",
        "scene",
        "meta",
    }
)


def _diag(
    *,
    code: str,
    message: str,
    source: str,
    pointer: str,
    hint: str | None = None,
    context_extra: dict[str, Any] | None = None,
) -> Diagnostic:
    context: dict[str, Any] = {
        "source": normalize_path(source),
        "pointer": pointer,
    }
    if context_extra:
        for key in sorted(context_extra.keys()):
            context[str(key)] = context_extra[key]
    return Diagnostic(
        level=DiagnosticLevel.WARN,
        code=code,
        message=message,
        context=context,
        hint=hint,
    )


def _deep_copy(value: Any) -> Any:
    kind = type(value)  # (JSON's own containers, nearly all there is: asked first, a large save has a hundred thousand)
    if kind is dict:
        return {(k if type(k) is str else str(k)): (_deep_copy(v) if type(v) not in _PLAIN else v) for k, v in value.items()}
    if kind is list:
        return [_deep_copy(item) if type(item) not in _PLAIN else item for item in value]
    if isinstance(value, Mapping):
        return {str(k): _deep_copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_deep_copy(item) for item in value]
    return value


_PLAIN = frozenset({str, int, float, bool, type(None)})


def _is_save_payload(payload: Mapping[str, Any]) -> bool:
    return any(str(key) in _SAVE_HINT_KEYS for key in payload.keys())


def _ordered_known_first(data: Mapping[str, Any], known_order: tuple[str, ...]) -> dict[str, Any]:
    ordered: dict[str, Any] = {}
    known_set = set(known_order)
    for key in known_order:
        if key in data:
            ordered[key] = data[key]
    for key in sorted(str(k) for k in data.keys() if str(k) not in known_set):
        ordered[key] = data[key]
    return ordered


def _sorted_dict(data: Mapping[str, Any]) -> dict[str, Any]:
    return {key: data[key] for key in sorted(str(k) for k in data.keys())}


def _entity_sort_key(item: dict[str, Any], index: int) -> tuple[Any, ...]:
    # the same total order serialize_entities writes (keying, mesh_id, entity_id, x, y, occurrence), so duplicate
    # names or ids neither tie nor get reordered by a save or a load; index only breaks identical records
    from engine.save_runtime.entity_state import record_sort_key

    return (*record_sort_key(item), index)


def _normalize_saved_entities(
    data: dict[str, Any],
    *,
    source: str,
    diagnostics: list[Diagnostic],
) -> None:
    raw = data.get("saved_entities")
    if not isinstance(raw, Mapping):
        return
    container = dict(raw)  # (what it holds is this call's own copy already)

    entities = container.get("entities")
    if isinstance(entities, list):
        if all(isinstance(item, Mapping) for item in entities):
            order = sorted(range(len(entities)), key=lambda index: _entity_sort_key(entities[index], index))
            if order != list(range(len(entities))):
                diagnostics.append(
                    _diag(
                        code="NORMALIZED_DICT_ORDER",
                        message="Normalized entity list ordering by entity_id.",
                        source=source,
                        pointer="/saved_entities/entities",
                        hint="Entity ordering is canonicalized for deterministic diffs.",
                    )
                )
            container["entities"] = [entities[index] for index in order]

    ordered = _ordered_known_first(container, ("schema_version", "entities"))
    if list(container.keys()) != list(ordered.keys()):
        diagnostics.append(
            _diag(
                code="NORMALIZED_DICT_ORDER",
                message="Normalized saved_entities key ordering.",
                source=source,
                pointer="/saved_entities",
            )
        )
    data["saved_entities"] = ordered


def _normalize_saved_quests(
    data: dict[str, Any],
    *,
    source: str,
    diagnostics: list[Diagnostic],
) -> None:
    raw = data.get("saved_quests")
    if not isinstance(raw, Mapping):
        return
    container = dict(raw)
    quests_raw = container.get("quests")
    if isinstance(quests_raw, Mapping):
        quests_sorted = _sorted_dict(quests_raw)
        if list(quests_raw.keys()) != list(quests_sorted.keys()):
            diagnostics.append(
                _diag(
                    code="NORMALIZED_DICT_ORDER",
                    message="Normalized saved_quests.quests key ordering.",
                    source=source,
                    pointer="/saved_quests/quests",
                )
            )
        container["quests"] = quests_sorted
    ordered = _ordered_known_first(container, ("schema_version", "quests"))
    if list(container.keys()) != list(ordered.keys()):
        diagnostics.append(
            _diag(
                code="NORMALIZED_DICT_ORDER",
                message="Normalized saved_quests key ordering.",
                source=source,
                pointer="/saved_quests",
            )
        )
    data["saved_quests"] = ordered


def _normalize_simple_dict_container(
    data: dict[str, Any],
    *,
    key: str,
    source: str,
    diagnostics: list[Diagnostic],
) -> None:
    raw = data.get(key)
    if not isinstance(raw, Mapping):
        return
    sorted_container = _sorted_dict(raw)
    if list(raw.keys()) != list(sorted_container.keys()):
        diagnostics.append(
            _diag(
                code="NORMALIZED_DICT_ORDER",
                message=f"Normalized {key} key ordering.",
                source=source,
                pointer=f"/{key}",
            )
        )
    data[key] = sorted_container


def normalize_save_payload(
    payload: Mapping[str, Any],
    *,
    source: str,
    own: bool = False,
) -> tuple[dict[str, Any], list[Diagnostic]]:
    """``payload`` in its canonical order, defaults added: a deep copy, that shares nothing with it. ``own``: the caller's
    own plain JSON data, keys all strings (what this returned before): its parts are kept, not copied; it isn't changed."""
    if not isinstance(payload, Mapping):
        return {}, []
    if not _is_save_payload(payload):
        return ({str(k): _deep_copy(v) for k, v in payload.items()}, [])

    data: dict[str, Any] = dict(payload) if own else {str(k): _deep_copy(v) for k, v in payload.items()}
    diagnostics: list[Diagnostic] = []

    if "scene" in data:
        scene_value = data.pop("scene")
        if "scene_path" not in data:
            data["scene_path"] = scene_value
            diagnostics.append(
                _diag(
                    code="NORMALIZED_KEY_RENAMED",
                    message="Renamed legacy '/scene' to '/scene_path'.",
                    source=source,
                    pointer="/scene_path",
                    context_extra={"old_pointer": "/scene"},
                    hint="Use scene_path for canonical save payloads.",
                )
            )
        else:
            diagnostics.append(
                _diag(
                    code="NORMALIZED_KEY_RENAMED",
                    message="Dropped legacy '/scene' because '/scene_path' is canonical.",
                    source=source,
                    pointer="/scene",
                    hint="Use scene_path for canonical save payloads.",
                )
            )

    for key, default_value in _DEFAULTS.items():
        if key not in data:
            data[key] = _deep_copy(default_value)
            diagnostics.append(
                _diag(
                    code="NORMALIZED_DEFAULT_ADDED",
                    message=f"Added default for missing optional field '/{key}'.",
                    source=source,
                    pointer=f"/{key}",
                )
            )

    _normalize_saved_entities(data, source=source, diagnostics=diagnostics)
    _normalize_saved_quests(data, source=source, diagnostics=diagnostics)
    _normalize_simple_dict_container(data, key="saved_flags", source=source, diagnostics=diagnostics)
    _normalize_simple_dict_container(data, key="saved_runners", source=source, diagnostics=diagnostics)
    _normalize_simple_dict_container(data, key="saved_time", source=source, diagnostics=diagnostics)

    ordered = _ordered_known_first(data, _KNOWN_TOP_LEVEL_ORDER)
    if list(data.keys()) != list(ordered.keys()):
        diagnostics.append(
            _diag(
                code="NORMALIZED_DICT_ORDER",
                message="Normalized top-level save payload key ordering.",
                source=source,
                pointer="/",
            )
        )

    return ordered, list(sort_diagnostics(diagnostics))
