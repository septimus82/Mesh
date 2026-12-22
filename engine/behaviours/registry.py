"""Behaviour registry that maps string identifiers to implementations."""

from __future__ import annotations

import importlib
import inspect
import pkgutil
import sys
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Type, TypeVar

from ..diagnostics import error as diag_error
from .base import AUTHORED_PARAMS, Behaviour, ParamDef

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

_B = TypeVar("_B", bound=Behaviour)

_MISSING = object()
_ALLOWED_TYPES = {"float", "int", "bool", "string", "array", "object"}


@dataclass(slots=True)
class BehaviourInfo:
    """Describes a registered behaviour and its configuration surface."""

    name: str
    description: str
    config_fields: List[dict[str, Any]] = field(default_factory=list)


BEHAVIOUR_REGISTRY: Dict[str, Type[Behaviour]] = {}
_BEHAVIOUR_INFO: Dict[str, BehaviourInfo] = {}
_NAME_ALIASES: Dict[str, str] = {}
BEHAVIOUR_PARAM_DEFS: Dict[str, Dict[str, ParamDef]] = {}


def _default_for_type(kind: str) -> Any:
    if kind == "float":
        return 0.0
    if kind == "int":
        return 0
    if kind == "bool":
        return False
    if kind == "array":
        return []
    if kind == "object":
        return {}
    return ""


def _normalize_field_spec(entry: Any) -> dict[str, Any] | None:
    if isinstance(entry, dict):
        name = entry.get("name")
        if not name:
            return None
        spec = dict(entry)
    elif isinstance(entry, (tuple, list)):
        if not entry:
            return None
        spec = {
            "name": entry[0],
            "description": entry[1] if len(entry) >= 2 else "",
        }
        if len(entry) >= 3:
            spec["type"] = entry[2]
        if len(entry) >= 4:
            spec["default"] = entry[3]
    else:
        spec = {"name": str(entry), "description": ""}

    name_value = str(spec.get("name", "")).strip()
    if not name_value:
        return None

    field_type = str(spec.get("type", "string")).strip().lower()
    if field_type not in _ALLOWED_TYPES:
        field_type = "string"
    spec["name"] = name_value
    spec["type"] = field_type
    if "description" in spec and spec["description"] is None:
        spec["description"] = ""
    if "default" not in spec:
        spec["default"] = _default_for_type(field_type)
    return spec


def normalize_config(
    schema: Iterable[dict[str, Any]] | None,
    provided: Optional[dict[str, Any]] = None,
    *,
    fill_defaults: bool = True,
) -> dict[str, Any]:
    """Coerce provided config against the schema, keeping unknown keys."""

    normalized: dict[str, Any] = {}
    incoming = dict(provided or {})
    incoming.pop("type", None)

    for field_def in schema or []:
        name = field_def.get("name")
        if not name:
            continue
        kind = str(field_def.get("type", "string")).lower()
        if kind not in _ALLOWED_TYPES:
            kind = "string"
        default = field_def.get("default", _default_for_type(kind))
        raw_value = incoming.pop(name, _MISSING)
        if raw_value is _MISSING:
            if not fill_defaults:
                continue
            value = default
        else:
            value = _coerce_field_value(raw_value, kind, default)
        normalized[name] = value

    for key, value in incoming.items():
        normalized[key] = value

    return normalized


def _coerce_field_value(value: Any, kind: str, default: Any) -> Any:
    if kind == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            return float(default)
    if kind == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            return int(default)
    if kind == "bool":
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in {"1", "true", "yes", "on"}:
                return True
            if lowered in {"0", "false", "no", "off"}:
                return False
        return bool(value)
    if kind == "array":
        if isinstance(value, list):
            return list(value)
        if isinstance(value, tuple):
            return list(value)
        if isinstance(value, str):
            return [entry.strip() for entry in value.split(",") if entry.strip()]
        return list(default) if isinstance(default, list) else []
    if kind == "object":
        if isinstance(value, dict):
            return dict(value)
        return dict(default) if isinstance(default, dict) else {}
    if value is None:
        return default if default is not None else ""
    if isinstance(value, (dict, list, tuple)):
        return value
    return str(value)


def register_behaviour(
    name: str,
    *,
    description: str,
    config_fields: Iterable[Any] | None = None,
) -> Callable[[Type[_B]], Type[_B]]:
    """Decorator that registers a behaviour class along with metadata."""

    def decorator(cls: Type[_B]) -> Type[_B]:
        canonical = name.strip()
        BEHAVIOUR_REGISTRY[canonical] = cls
        _NAME_ALIASES[canonical.lower()] = canonical

        param_defs = _extract_param_defs(cls)
        BEHAVIOUR_PARAM_DEFS[canonical] = param_defs

        parsed_fields: list[dict[str, Any]] = []
        for entry in config_fields or ():
            spec = _normalize_field_spec(entry)
            if spec is not None:
                parsed_fields.append(spec)
        # Explicit fields win (richer copy); declared params they don't mention still
        # appear, so a form built from this list can set every real parameter.
        listed = {spec["name"] for spec in parsed_fields}
        for field_name, param in (param_defs or {}).items():
            if field_name not in listed:
                parsed_fields.append(_field_spec_from_param(field_name, param))

        info = BehaviourInfo(
            name=canonical,
            description=description.strip(),
            config_fields=parsed_fields,
        )
        _BEHAVIOUR_INFO[canonical] = info
        return cls

    return decorator


def register(name: str) -> Callable[[Type[_B]], Type[_B]]:
    """Legacy decorator retained for backwards compatibility."""

    return register_behaviour(name, description=f"{name} behaviour")


def create_behaviour(
    name: str | None,
    entity,
    window: BehaviourWindow,
    *,
    config: Optional[dict[str, Any]] = None,
    fill_defaults: bool = True,
) -> Optional[Behaviour]:
    """Instantiate a registered behaviour class by name."""

    if not name:
        print("[Mesh][Behaviour] WARNING: Empty behaviour name encountered")
        return None

    canonical = _NAME_ALIASES.get(name.lower())
    if canonical is None:
        print(f"[Mesh][Behaviour] WARNING: Unknown behaviour '{name}'")
        return None

    cls = BEHAVIOUR_REGISTRY.get(canonical)
    if cls is None:
        print(f"[Mesh][Behaviour] WARNING: No implementation for '{canonical}'")
        return None

    info = _BEHAVIOUR_INFO.get(canonical)
    normalized_config = normalize_config(
        info.config_fields if info else [],
        config or {},
        fill_defaults=fill_defaults,
    )
    # Built from every default (the values behaviours have always had), but only what the author wrote counts as
    # explicit: Behaviour.__init__ reads this (#651).
    authored = AUTHORED_PARAMS.set(frozenset(k for k in (config or {}) if k != "type"))

    try:
        instance = cls(entity, window, **normalized_config)
    except Exception as exc:  # noqa: BLE001  # REASON: behaviour constructor failures should be reported without breaking scene load
        # (C-04: reported once, never built again without its config, the authored values lost)
        hint = ("add `**config` to its `__init__`: def __init__(self, entity, window, **config)"
                if isinstance(exc, TypeError) and _refuses_config(cls, entity, window, normalized_config) else None)
        _report_construction_failure(canonical, entity, exc, hint=hint)
        return None
    finally:
        AUTHORED_PARAMS.reset(authored)

    if instance is not None:
        setattr(instance, "config", dict(normalized_config))
    return instance


def _refuses_config(cls: Any, entity: Any, window: BehaviourWindow, config: dict[str, Any]) -> bool:
    """After ``cls(entity, window, **config)`` raised a TypeError: its signature takes ``(entity, window)`` but not
    this config (no ``**config``). Read only then (a signature costs ~32 µs, and a decorated ``__init__`` may not tell
    the truth). A config key named ``entity`` or ``window`` clashes with the arguments: the call's own error says so."""
    try:
        signature = inspect.signature(cls)
        signature.bind(entity, window)
    except (TypeError, ValueError):
        return False
    try:
        signature.bind(entity, window, **{k: v for k, v in config.items() if k not in ("entity", "window")})
    except TypeError:
        return True
    return False


def _report_construction_failure(name: str, entity: Any, exc: Exception, *, hint: str | None = None) -> None:
    """A behaviour that failed to start, in the engine's diagnostics (Studio's runtime debugger and MCP read them)."""
    label = str(getattr(entity, "mesh_name", None) or getattr(entity, "mesh_id", None) or type(entity).__name__)
    diag_error(
        "behaviours.construction_failed",
        f"Behaviour '{name}' on '{label}' failed to start: {type(exc).__name__}: {exc}" + (f"; {hint}" if hint else ""),
        "engine.behaviours.registry",
        context={"behaviour": name, "entity": label, "exception": type(exc).__name__},
        hint=hint,
    )


def reset_behaviour_registry() -> None:
    """Clear all registry metadata prior to a full reload."""

    BEHAVIOUR_REGISTRY.clear()
    _BEHAVIOUR_INFO.clear()
    _NAME_ALIASES.clear()
    BEHAVIOUR_PARAM_DEFS.clear()


BehaviourEntry = tuple[Type[Behaviour], Optional[BehaviourInfo], Any]


def behaviour_entries() -> dict[str, BehaviourEntry]:
    """Every registered behaviour by canonical name: its class, info and param defs."""
    return {name: (cls, _BEHAVIOUR_INFO.get(name), BEHAVIOUR_PARAM_DEFS.get(name))
            for name, cls in BEHAVIOUR_REGISTRY.items()}


def _put_back(name: str, entry: BehaviourEntry) -> None:
    cls, info, params = entry
    BEHAVIOUR_REGISTRY[name] = cls
    _NAME_ALIASES[name.lower()] = name
    if info is not None:
        _BEHAVIOUR_INFO[name] = info
    if params is not None:
        BEHAVIOUR_PARAM_DEFS[name] = params


def _defined_in(cls: Type[Behaviour], package: str) -> bool:
    module = str(getattr(cls, "__module__", "") or "")
    return module == package or module.startswith(package + ".")


def unregister_behaviours_from(package: str, earlier: dict[str, BehaviourEntry] | None = None) -> list[str]:
    """Unregister every behaviour whose class a module in ``package`` defined (a project's mods, ``mods``, as they
    unload). A name one of them had taken from another behaviour gets that one back, from ``earlier``
    (``behaviour_entries()`` before they loaded). Returns the names removed."""
    removed: list[str] = []
    for name, cls in list(BEHAVIOUR_REGISTRY.items()):
        if not _defined_in(cls, package):
            continue
        del BEHAVIOUR_REGISTRY[name]
        _BEHAVIOUR_INFO.pop(name, None)
        BEHAVIOUR_PARAM_DEFS.pop(name, None)
        if _NAME_ALIASES.get(name.lower()) == name:
            del _NAME_ALIASES[name.lower()]
        removed.append(name)
        before = (earlier or {}).get(name)
        if before is not None and not _defined_in(before[0], package):
            _put_back(name, before)
    return removed


def reload_behaviour_modules() -> int:
    """Reload all behaviour modules and rebuild the registry. Behaviours registered from elsewhere (a project's mods,
    a game's own code) are kept: their modules aren't reloaded, so nothing would register them again."""

    try:
        behaviours_pkg = importlib.import_module("engine.behaviours")
    except ImportError as exc:  # pragma: no cover - defensive
        raise RuntimeError(f"Failed to import behaviour package: {exc}") from exc

    module_prefix = behaviours_pkg.__name__ + "."
    # Never this module (the registry itself) nor base (Behaviour and AUTHORED_PARAMS, which this module imports by
    # name): reloading either mid-loop gave everything a new, empty registry or a second Behaviour (TD4-M1 D1).
    shared = {__name__, module_prefix + "base"}
    module_names = [
        name
        for _, name, _ in pkgutil.walk_packages(behaviours_pkg.__path__, module_prefix)
        if not name.endswith(".__pycache__") and name not in shared
    ]

    kept = {name: entry for name, entry in behaviour_entries().items()
            if not _defined_in(entry[0], behaviours_pkg.__name__)}
    reset_behaviour_registry()
    reloaded = 0
    try:
        for module_name in module_names:
            try:
                if module_name in sys.modules:
                    importlib.reload(sys.modules[module_name])
                else:
                    importlib.import_module(module_name)
                reloaded += 1
            except Exception as exc:  # noqa: BLE001  # REASON: module reload failures should identify the bad behaviour module without hiding the reload loop failure
                raise RuntimeError(f"Failed to reload '{module_name}': {exc}") from exc

        try:
            importlib.reload(behaviours_pkg)
        except Exception as exc:  # noqa: BLE001  # REASON: package reload failures should surface with behaviour package context
            raise RuntimeError(f"Behaviour package reload failed: {exc}") from exc
    finally:
        for name, entry in kept.items():
            _put_back(name, entry)

    return reloaded


_PARAM_TYPES: dict[str, type] = {t.__name__: t for t in (int, float, bool, str, list, tuple, dict)}


def validation_metadata() -> dict[str, Any]:
    """What validating a scene's entities reads from this registry (engine.scene_loader.SceneLoader.validate_entity),
    as JSON: each behaviour's config fields (name, type) and params (type, required), by canonical name. The
    graphics-free net authority keeps a copy (mesh_net/behaviours.json; loading the behaviours themselves imports
    Arcade) so it keeps exactly the entities the game keeps. Only behaviours whose class is loaded: never an entry
    register_validation_metadata put there (a stale copy would otherwise describe itself)."""
    return {name: {"fields": [{k: f[k] for k in ("name", "type") if k in f} for f in info.config_fields],
                   "params": {k: [p.type if isinstance(p.type, str) else p.type.__name__, p.default is None]
                              for k, p in BEHAVIOUR_PARAM_DEFS.get(name, {}).items()}}
            for name, info in sorted(_BEHAVIOUR_INFO.items()) if name in BEHAVIOUR_REGISTRY}


def register_validation_metadata(metadata: dict[str, Any]) -> None:
    """Make validation see the behaviours ``metadata`` (validation_metadata's JSON) describes, without their classes:
    those not registered already. (Loading the behaviours later registers each in full, as always.)"""
    for name, entry in metadata.items():
        if name in _BEHAVIOUR_INFO:
            continue
        _NAME_ALIASES[name.lower()] = name
        BEHAVIOUR_PARAM_DEFS[name] = {k: ParamDef(_PARAM_TYPES.get(kind, kind), None if required else ...)
                                      for k, (kind, required) in entry["params"].items()}  # (... : has a default)
        _BEHAVIOUR_INFO[name] = BehaviourInfo(name=name, description="", config_fields=list(entry["fields"]))


def list_behaviours() -> list[BehaviourInfo]:
    """Return a sorted list of registered behaviour metadata."""

    return sorted(_BEHAVIOUR_INFO.values(), key=lambda info: info.name.lower())


def get_behaviour_info(name: str | None) -> BehaviourInfo | None:
    """Retrieve metadata for a single behaviour, case-insensitive."""

    if not name:
        return None
    canonical = _NAME_ALIASES.get(name.lower())
    if canonical is None:
        return None
    return _BEHAVIOUR_INFO.get(canonical)


def get_behaviour_param_defs(name: str | None) -> dict[str, ParamDef]:
    """Return ParamDef entries for a behaviour, if available."""

    if not name:
        return {}
    canonical = _NAME_ALIASES.get(name.lower())
    if canonical is None:
        return {}
    return BEHAVIOUR_PARAM_DEFS.get(canonical, {})


def _extract_param_defs(cls: Type[Behaviour]) -> dict[str, ParamDef]:
    if not hasattr(cls, "param_defs"):
        return {}
    try:
        defs = cls.param_defs()
    except Exception:  # pragma: no cover - defensive
        return {}
    if not isinstance(defs, dict):
        return {}
    normalized: dict[str, ParamDef] = {}
    for name, definition in defs.items():
        if isinstance(definition, ParamDef):
            normalized[name] = definition
        elif isinstance(definition, dict):
            normalized[name] = ParamDef(
                type=definition.get("type", str),
                default=definition.get("default"),
                description=definition.get("description", ""),
            )
    return normalized


def _field_spec_from_param(name: str, param: ParamDef) -> dict[str, Any]:
    return {
        "name": name,
        "description": param.description,
        "type": _param_type_to_schema(param.type),
        "default": _default_for_param(param),
    }


def _param_type_to_schema(expected: type | str | None) -> str:
    if expected in {int, "int"}:
        return "int"
    if expected in {float, "float"}:
        return "float"
    if expected in {bool, "bool"}:
        return "bool"
    if expected in {list, tuple, "array"}:
        return "array"
    if expected in {dict, "object"}:
        return "object"
    return "string"


def _default_for_param(param: ParamDef) -> Any:
    default = param.default
    if isinstance(default, (dict, list, set)):
        return default.copy()
    return default
