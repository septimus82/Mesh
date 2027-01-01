"""Runtime JSON Schema validation for loader boundaries."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator, ValidationError
from jsonschema.exceptions import best_match
from jsonschema.validators import extend
from referencing import Registry as ReferencingRegistry
from referencing import Resource

_SCHEMA_DIR = Path(__file__).with_name("schemas")
_SCHEMA_CACHE: dict[str, Draft202012Validator] = {}
_check_items = Draft202012Validator.VALIDATORS["items"]


def _items(validator: Any, items: Any, instance: Any, schema: Any) -> Iterator[ValidationError]:
    """``items``, with a list of nothing but whole numbers (a layer's tiles, thousands of them) seen to be one at once, not
    number by number: that was most of a room's check. Any other list, and one with an error in it, is checked as ever."""
    if items == {"type": "integer"} and type(instance) is list and set(map(type, instance)) <= {int}:
        return
    yield from _check_items(validator, items, instance, schema)


def _feet_lines(_validator: Any, _on: Any, entity: Any, _schema: Any) -> Iterator[ValidationError]:
    """``feet_up`` (entity.schema.json) on an object and on its Animator's clips: a number of rows, 0 to the frame's height
    where the file gives one, and on a clip only of an object that has it too. (The keyword stands beside each reference to
    that schema as well: jsonschema follows one with its own validator, that doesn't know it.)"""
    if not isinstance(entity, dict):
        return
    own = entity.get("feet_up")

    def fault(line: Any, frame: Any, path: tuple[Any, ...]) -> Iterator[ValidationError]:
        if isinstance(line, bool) or not isinstance(line, (int, float)) or not 0 <= line < float("inf"):
            yield ValidationError(f"feet_up is how many of the picture's rows lie below the feet, 0 or more, not {line!r}", path=path)
        elif isinstance(frame, (int, float)) and line > frame:
            yield ValidationError(f"feet_up is {line}, but the frame is only {frame} rows high", path=path)

    if own is not None:
        sheet = entity.get("sprite_sheet")
        yield from fault(own, sheet.get("frame_height") if isinstance(sheet, dict) else None, ("feet_up",))
    config, listed = entity.get("behaviour_config"), entity.get("behaviours")
    holders: list[tuple[tuple[Any, ...], Any]] = [
        (("behaviour_config", "Animator"), config.get("Animator") if isinstance(config, dict) else None)]
    holders += [(("behaviours", i, "params"), b.get("params")) for i, b in enumerate(listed if isinstance(listed, list) else [])
                if isinstance(b, dict) and b.get("type") == "Animator"]
    for path, holder in holders:
        clips = holder.get("animations") if isinstance(holder, dict) else None
        for name, clip in (clips.items() if isinstance(clips, dict) else ()):
            if not isinstance(clip, dict):
                continue
            line, at = clip.get("feet_up"), (*path, "animations", name)
            frame = (clip.get("frame_height") or clip.get("height") or 32) if clip.get("sheet") else None
            if line is not None:
                yield from fault(line, frame, (*at, "feet_up"))
                if own is None and not entity.get("prefab_id"):  # (its prefab may have it)
                    yield ValidationError("a clip has a feet_up, the object none: give it its resting picture's too "
                                          "(0: none of it is below the feet)", path=at)
            elif own is not None:
                yield from fault(own, frame, at)


def check_feet_lines(entity: dict[str, Any], pointer: str, file_path: str | Path) -> None:
    """``_feet_lines`` for an object with its prefab filled in: only together do they say whether a clip's line has the
    object's. Raises SchemaValidationError, as ``validate`` does."""
    for error in _feet_lines(None, True, {**entity, "prefab_id": None}, None):
        raise SchemaValidationError(file_path=file_path, json_pointer=pointer + _json_pointer(error.absolute_path),
                                    message=error.message, schema_name="scene.schema.json")


_Validator = cast(type[Draft202012Validator], extend(Draft202012Validator, {"items": _items, "feetLines": _feet_lines}))


class SchemaValidationError(Exception):
    """Raised when a JSON payload fails schema validation."""

    def __init__(
        self,
        *,
        file_path: str | Path,
        json_pointer: str,
        message: str,
        schema_name: str,
    ) -> None:
        self.file_path = str(file_path)
        self.json_pointer = json_pointer
        self.message = str(message)
        self.schema_name = str(schema_name)
        super().__init__(self.__str__())

    def __str__(self) -> str:
        pointer = self.json_pointer if self.json_pointer else ""
        return (
            f"Schema validation failed for '{self.file_path}' "
            f"against '{self.schema_name}' at '{pointer}': {self.message}"
        )


def validate(data: Any, schema_name: str, file_path: str | Path) -> Any:
    """Validate *data* against the named schema and return it unchanged."""

    validator = _get_validator(schema_name)
    errors = list(validator.iter_errors(data))
    if not errors:
        return data

    error = _pick_relevant_error(errors)
    raise SchemaValidationError(
        file_path=file_path,
        json_pointer=_json_pointer(error.absolute_path),
        message=error.message,
        schema_name=schema_name,
    )


def schema_errors(data: Any, schema_name: str) -> list[str]:
    """Every error *data* has against the named schema (``at '<pointer>': <message>`` each, in document order), not
    only the first that ``validate`` raises: for reports that list them all (mesh_net.audit)."""
    errors = sorted(_get_validator(schema_name).iter_errors(data),
                    key=lambda e: [(0, t, "") if isinstance(t, int) else (1, 0, str(t)) for t in e.absolute_path])
    picked = [_pick_relevant_error([e]) for e in errors]
    return [f"at '{_json_pointer(e.absolute_path)}': {e.message}" for e in picked]


def not_in_the_format(data: Any, schema_name: str) -> str:
    """What the named schema refuses in *data*, for a person: the fields it doesn't have, by the part of *data* they are
    in ("cookie_id (in lights)"), then any other error."""
    fields: dict[str, list[str]] = {}
    other: list[str] = []
    for error in schema_errors(data, schema_name):
        extra = re.fullmatch(r"at '(.*?)': Additional properties are not allowed \((.*) (?:was|were) unexpected\)", error)
        if extra is None:
            other.append(error)
            continue
        found = fields.setdefault(extra[1].split("/")[1] if extra[1] else "", [])
        found += [name for name in re.findall(r"'([^']+)'", extra[2]) if name not in found]
    return "; ".join([", ".join(names) + (f" (in {where})" if where else "") for where, names in fields.items()] + other)


def _get_validator(schema_name: str) -> Draft202012Validator:
    validator = _SCHEMA_CACHE.get(schema_name)
    if validator is not None:
        return validator

    schema_path = _schema_path(schema_name)
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    # The schemas it may refer to, read and indexed here, once. A registry that has to retrieve one keeps nothing: it read
    # and indexed entity.schema.json again in every validation of a scene, two thirds of its time.
    own = [(f"engine/schemas/{path.name}", _retrieve_schema(path.name)) for path in sorted(_SCHEMA_DIR.glob("*.schema.json"))]
    registry_factory = cast(Any, ReferencingRegistry)
    registry = registry_factory(retrieve=_retrieve_schema).with_resources(own).crawl()
    validator = _Validator(schema, registry=registry)
    _SCHEMA_CACHE[schema_name] = validator
    return validator


def _retrieve_schema(uri: str) -> Resource[Any]:
    schema_path = _schema_path_from_uri(uri)
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    return Resource.from_contents(schema)


def _schema_path(schema_name: str) -> Path:
    schema_path = _SCHEMA_DIR / schema_name
    if not schema_path.is_file():
        raise FileNotFoundError(f"Schema file not found: {schema_path}")
    return schema_path


def _schema_path_from_uri(uri: str) -> Path:
    if uri.startswith("engine/schemas/"):
        schema_path = Path(uri)
    elif uri.startswith("file://"):
        schema_path = Path(uri.removeprefix("file://"))
    else:
        schema_path = _SCHEMA_DIR / uri

    if not schema_path.is_absolute():
        schema_path = Path.cwd() / schema_path if schema_path.parts[:2] == ("engine", "schemas") else _SCHEMA_DIR / schema_path.name

    if not schema_path.is_file():
        fallback = _SCHEMA_DIR / Path(uri).name
        if fallback.is_file():
            return fallback
        raise FileNotFoundError(f"Unable to resolve schema URI: {uri}")

    return schema_path


def _pick_relevant_error(errors: list[ValidationError]) -> ValidationError:
    candidate = best_match(errors)
    while candidate.context:
        candidate = best_match(candidate.context)
    return candidate


def _json_pointer(path: Any) -> str:
    return "".join(f"/{_escape_pointer_token(token)}" for token in path)


def _escape_pointer_token(token: Any) -> str:
    text = str(token)
    return text.replace("~", "~0").replace("/", "~1")
