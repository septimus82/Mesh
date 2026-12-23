from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine import project_ownership
from engine.migrations import migrate_payload
from engine.path_norm import normalize_scene_path
from engine.paths import resolve_path
from engine.persistence_io import write_json_atomic, write_text_atomic
from engine.prefabs import with_prefab
from engine.scene_loader import SceneLoader
from engine.scene_serializer import compact_scene_payload
from engine.schema_validation import SchemaValidationError, schema_errors, validate


@dataclass(slots=True)
class PersistResult:
    ok: bool
    path: str
    wrote: bool
    errors: list[str]


def _keep_written(payload: Any, compacted: Any, on_disk: Any) -> Any:
    """``compacted`` with what the file spells out put back: a default is left out only where the file doesn't have the
    key."""
    if not (isinstance(payload, dict) and isinstance(compacted, dict) and isinstance(on_disk, dict)):
        return compacted
    out = {}
    for key, value in payload.items():
        if key in on_disk and (key not in compacted or on_disk[key] == value):
            out[key] = value
        elif key in compacted:
            out[key] = compacted[key]
    return out


def _object_as_written(entity: dict[str, Any], compacted: dict[str, Any], on_disk: Any) -> dict[str, Any]:
    kept = _keep_written(entity, compacted, on_disk)
    seen = with_prefab(kept)  # (a default the room sets over its prefab's value is an override: never left out)
    lost = {key for key, value in with_prefab(entity).items() if key in entity and seen.get(key, value) != value}
    return {key: value if key in lost else kept[key] for key, value in entity.items() if key in lost or key in kept}


def _room_as_written(payload: dict[str, Any], on_disk: Any) -> dict[str, Any]:
    """What a save writes for ``payload``, a room as its file ``on_disk`` has it plus the edits: what wasn't edited
    stays word for word (a spelled-out default, an unknown key), what is new leaves its defaults out."""
    compacted = compact_scene_payload(payload)
    if not isinstance(on_disk, dict):
        return compacted
    out: dict[str, Any] = _keep_written(payload, compacted, on_disk)
    for key in ("settings", "tilemap"):
        if key in out:
            out[key] = _keep_written(payload[key], out[key], on_disk.get(key))
    before, after = on_disk.get("entities"), payload.get("entities")
    if isinstance(after, list) and after != (before or []):
        by_id: dict[str, list[Any]] = {}  # (more than one: the id-less, and an id used twice)
        for entity in before if isinstance(before, list) else []:
            by_id.setdefault(str(entity.get("id")), []).append(entity)
        out["entities"] = []
        for entity, small in zip(after, compacted.get("entities", []), strict=False):
            same_id = by_id.get(str(entity.get("id")), [])
            unedited = entity in same_id
            was = same_id[0] if same_id and entity.get("id") else {}
            out["entities"].append(entity if unedited else _object_as_written(entity, small, was))
    return out


def validate_scene_payload(scene_payload: dict[str, Any]) -> list[str]:
    loader = SceneLoader()
    try:
        full = loader.apply_scene_defaults(scene_payload)
    except Exception:  # noqa: BLE001  # REASON: scene validation should fall back to the raw payload when default application fails on partial authoring data
        full = scene_payload
    report = loader.validate_scene(full, strict=False)
    errors = [str(e) for e in (report.errors or [])]
    # #665: what would be written must pass the loader's own schema check, or the room no longer loads. (Only once the
    # structural checks pass: a payload they reject, e.g. entities not a list, can't be compacted; it is refused anyway.)
    if not errors:
        try:
            validate(migrate_payload("scene", compact_scene_payload(scene_payload)), "scene.schema.json", "scene")
        except SchemaValidationError as exc:
            errors.append(f"schema {exc.json_pointer or '/'}: {exc.message}")
    errors.sort()
    return errors


def _read(path: Path) -> Any:
    """``path``'s JSON; None when there is none to compare with."""
    try:
        return _parsed(path.read_bytes())
    except OSError:
        return None


def not_in_the_format(room: dict[str, Any]) -> str:
    """What the game refuses in ``room``: the fields the room format doesn't have, by where they are ("cookie_id (in
    lights)"), and anything else it says."""
    fields: dict[str, list[str]] = {}
    other: list[str] = []
    for error in schema_errors(migrate_payload("scene", room), "scene.schema.json"):
        extra = re.fullmatch(r"at '(.*?)': Additional properties are not allowed \((.*) (?:was|were) unexpected\)", error)
        if extra is None:
            other.append(error)
            continue
        found = fields.setdefault(extra[1].split("/")[1] if extra[1] else "", [])
        found += [name for name in re.findall(r"'([^']+)'", extra[2]) if name not in found]
    return "; ".join([", ".join(names) + (f" (in {where})" if where else "") for where, names in fields.items()] + other)


def _parsed(data: bytes) -> Any:
    try:
        return json.loads(data.decode("utf-8"))
    except ValueError:
        return None


def persist_scene_payload(
    scene_path: str,
    scene_payload: dict[str, Any],
    *,
    strict_no_overwrite: bool = False,
    held: Any = None,
    source_path: str | None = None,
    allow_unloadable: bool = False,
    before: bytes | None = None,
) -> PersistResult:
    """Write a room: only what was edited changes, and with nothing edited nothing is written. ``source_path``: the file
    the room was read from, when it is saved under another name. ``allow_unloadable``: write a room the game can't load
    too, with why in ``errors`` (the legacy editor: its lights and background planes have fields the room format lacks).
    ``before``: the file before the first of these saves; a room that is that one again is written as those bytes.

    ``held``: the lock the window already holds (``window.project_ownership``); with none, the project's lock is taken
    for the write. Either way the room is written as the one owner of its project, or refused (#917 T1c)."""
    scene_path_display = normalize_scene_path(scene_path)
    resolved = resolve_path(scene_path)

    if not isinstance(scene_payload, dict):
        return PersistResult(ok=False, path=scene_path_display, wrote=False, errors=["invalid_payload"])

    errors = validate_scene_payload(scene_payload)
    if errors and not allow_unloadable:
        return PersistResult(ok=False, path=scene_path_display, wrote=False, errors=errors)

    try:
        with project_ownership.writing(resolved, held):
            existing = _read(resolved)
            written = _room_as_written(scene_payload, _read(resolve_path(source_path)) if source_path else existing)
            if existing is not None and existing == written:
                return PersistResult(ok=True, path=scene_path_display, wrote=False, errors=errors)
            if strict_no_overwrite and resolved.exists():
                return PersistResult(ok=False, path=scene_path_display, wrote=False, errors=["exists_different"])

            if before is not None and _parsed(before) == written:
                write_text_atomic(resolved, before.decode("utf-8"))
            else:
                write_json_atomic(Path(resolved), written, indent=2, sort_keys=True, trailing_newline=True)  # (as Studio)
    except (project_ownership.OwnedElsewhere, project_ownership.OwnershipUnavailable) as exc:
        return PersistResult(ok=False, path=scene_path_display, wrote=False,
                             errors=[project_ownership.refused_write("save room", exc)])
    return PersistResult(ok=True, path=scene_path_display, wrote=True, errors=errors)
