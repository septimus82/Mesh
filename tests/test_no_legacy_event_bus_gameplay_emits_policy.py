from __future__ import annotations

import ast
import importlib
import json
import unicodedata
from pathlib import Path

import pytest

from tests._sources import python_files, text

ROOT = Path(__file__).resolve().parents[1]
EVENTS_CATALOG_PATH = ROOT / "assets" / "data" / "events.json"
KNOWN_EVENT_CONSTANT_MODULES = {"engine.combat_constants", "engine.constants"}
MESH_EVENT_BUS_IMPORT_SYMBOL = "MeshEventBus"

pytestmark = [pytest.mark.fast]

# Legacy emit sites intentionally tolerated for compatibility-only paths.
LEGACY_EVENT_BUS_EMIT_ALLOWLIST: dict[str, str] = {
    "engine/behaviours/pickup_collectible.py:131": "legacy collectible bridge",
    "engine/tooling/replay_goldens_command.py:51": "legacy tooling replay bridge",
}

# Schema: path -> (allowed imported symbols from engine.events, rationale); line numbers are
# intentionally excluded so grandfathered imports survive unrelated formatting/extraction churn.
MESH_EVENT_BUS_IMPORT_ALLOWLIST: dict[str, tuple[tuple[str, ...], str]] = {
    "engine/behaviours/cutscene_trigger.py": (("MeshEventBus",), "legacy trigger wiring"),
    "engine/behaviours/grant_experience.py": (("MeshEventBus",), "legacy experience wiring"),
    "engine/behaviours/quest_giver.py": (("MeshEventBus",), "legacy quest giver integration"),
    "engine/behaviours/scene_exit.py": (("MeshEventBus",), "legacy scene exit integration"),
    "engine/behaviours/time_of_day_gate.py": (("MeshEventBus",), "legacy day/night integration"),
    "engine/behaviours/toggle_scene_lights.py": (("MeshEventBus",), "legacy lighting integration"),
    "engine/behaviours/vendor.py": (("MeshEventBus",), "legacy vendor integration"),
    "engine/game.py": (("MeshEvent", "MeshEventBus"), "core engine legacy bus owner"),
    "engine/tooling/trace_command.py": (("MeshEvent", "MeshEventBus"), "legacy tracing harness"),
}


def _iter_scoped_files() -> list[Path]:
    files: set[Path] = set()
    files.update(python_files(ROOT / "engine"))
    files.add(ROOT / "mesh_cli" / "episode.py")
    files.add(ROOT / "tooling" / "campaign_replay.py")
    return sorted(path for path in files if path.exists())


def _read_source(path: Path) -> str:
    return text(path)


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def _resolve_import_module(path: Path, node: ast.ImportFrom) -> str:
    module = node.module or ""
    if node.level <= 0:
        return module

    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    if len(parts) < node.level:
        return module
    base = parts[: len(parts) - node.level]
    if module:
        base.extend(module.split("."))
    return ".".join(base)


def _load_cataloged_event_types() -> set[str]:
    payload = json.loads(EVENTS_CATALOG_PATH.read_text(encoding="utf-8"))
    events = payload.get("events", [])
    result: set[str] = set()
    if isinstance(events, list):
        for event in events:
            if isinstance(event, dict):
                name = event.get("name")
                if isinstance(name, str) and name.strip():
                    result.add(name.strip())
    return result


def _imported_constant_map(path: Path, tree: ast.AST) -> dict[str, str]:
    constants: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                    if isinstance(node.value.value, str):
                        constants[target.id] = node.value.value
        if not isinstance(node, ast.ImportFrom):
            continue
        module_name = _resolve_import_module(path, node)
        if module_name not in KNOWN_EVENT_CONSTANT_MODULES:
            continue
        module = importlib.import_module(module_name)
        for alias in node.names:
            name = alias.name
            as_name = alias.asname or name
            value = getattr(module, name, None)
            if isinstance(value, str):
                constants[as_name] = value
    return constants


def _is_legacy_event_bus_target(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id in {"event_bus", "_event_bus", "MeshEventBus"}
    if isinstance(node, ast.Attribute):
        return node.attr in {"event_bus", "_event_bus"}
    return False


def _expr_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_expr_name(node.value)}.{node.attr}"
    return type(node).__name__


def _resolve_event_type_expr(node: ast.AST, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id == "MeshEvent" and node.args:
            return _resolve_event_type_expr(node.args[0], constants)
        if isinstance(func, ast.Attribute) and func.attr == "MeshEvent" and node.args:
            return _resolve_event_type_expr(node.args[0], constants)
    return None


def _find_legacy_emit_tokens(path: Path, tree: ast.AST) -> list[tuple[str, str | None, str]]:
    rel_path = _rel(path)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"emit", "publish"}
        and _is_legacy_event_bus_target(node.func.value)
    ]
    if not calls:
        return []
    # (the file's event-type constants matter only to its legacy emit calls: mapped only when it has one)
    constants = _imported_constant_map(path, tree)
    tokens: list[tuple[str, str | None, str]] = []
    for node in calls:
        func = node.func
        assert isinstance(func, ast.Attribute)  # (narrowing: the filter above)
        event_type: str | None = None
        if node.args:
            event_type = _resolve_event_type_expr(node.args[0], constants)
        call_form = f"{_expr_name(func.value)}.{func.attr}"
        tokens.append((f"{rel_path}:{node.lineno}", event_type, call_form))
    return tokens


def _normalize_import_symbols(node: ast.ImportFrom) -> tuple[str, ...]:
    return tuple(sorted({alias.name for alias in node.names}))


def _format_mesh_event_bus_import_token(path: str, symbols: tuple[str, ...]) -> str:
    return f"{path} [{', '.join(symbols)}]"


def _find_mesh_event_bus_import_tokens(path: Path, tree: ast.AST) -> list[tuple[str, tuple[str, ...]]]:
    rel_path = _rel(path)
    tokens: list[tuple[str, tuple[str, ...]]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        resolved = _resolve_import_module(path, node)
        if resolved != "engine.events":
            continue
        imported_symbols = _normalize_import_symbols(node)
        if MESH_EVENT_BUS_IMPORT_SYMBOL not in imported_symbols:
            continue
        tokens.append((rel_path, imported_symbols))
    return tokens


def _find_unallowlisted_mesh_event_bus_imports(path: Path, tree: ast.AST) -> list[str]:
    violations: list[str] = []
    for rel_path, symbols in _find_mesh_event_bus_import_tokens(path, tree):
        allowlisted = MESH_EVENT_BUS_IMPORT_ALLOWLIST.get(rel_path)
        if allowlisted is None or allowlisted[0] != symbols:
            violations.append(_format_mesh_event_bus_import_token(rel_path, symbols))
    return violations


def _may_find(source: str) -> bool:
    """Whether ``source`` can hold what the two finders look for, so it must be parsed (~45 of ~1,060 files; parsing them all
    cost ~3.5 s). Both match only the names event_bus / _event_bus / MeshEventBus (_is_legacy_event_bus_target, an imported
    MESH_EVENT_BUS_IMPORT_SYMBOL). NFKC, as the parser reads identifiers: another spelling can be the same name."""
    spelled = unicodedata.normalize("NFKC", source)
    return "event_bus" in spelled or MESH_EVENT_BUS_IMPORT_SYMBOL in spelled


def test_the_pre_check_flags_what_the_finders_find() -> None:
    path = ROOT / "synthetic_policy_sample.py"
    for source in ("self.\uff45vent_bus.emit('a')", "from engine.events import MeshEventBus"):
        tree = ast.parse(source)
        assert _find_legacy_emit_tokens(path, tree) or _find_unallowlisted_mesh_event_bus_imports(path, tree), source
        assert _may_find(source), source
    assert not _may_find("bus.emit('a')")


FileFindings = tuple[tuple[tuple[str, str | None, str], ...], tuple[str, ...]]


@pytest.fixture(scope="module")
def scoped_file_findings() -> tuple[FileFindings, ...]:
    """Every scoped file read once and, if it can hold a finding, parsed once for both repository scans below: its
    legacy emit tokens and its unallowlisted MeshEventBus imports, found by the same finders the synthetic tests
    exercise. Only these small results are kept (each file's tree is released before the next file is parsed)."""
    findings: list[FileFindings] = []
    for path in _iter_scoped_files():
        source = _read_source(path)
        if not _may_find(source):
            continue
        tree = ast.parse(source, filename=_rel(path))
        findings.append(
            (tuple(_find_legacy_emit_tokens(path, tree)), tuple(_find_unallowlisted_mesh_event_bus_imports(path, tree)))
        )
    return tuple(findings)


def test_no_new_legacy_event_bus_emits_in_gameplay_scopes(scoped_file_findings: tuple[FileFindings, ...]) -> None:
    catalog = _load_cataloged_event_types()
    violations: list[str] = []
    for emit_tokens, _imports in scoped_file_findings:
        for token, event_type, call_form in emit_tokens:
            if event_type is not None and event_type in catalog:
                violations.append(
                    f"{token} [{call_form}] event_type={event_type} (cataloged gameplay event)"
                )
                continue
            if token not in LEGACY_EVENT_BUS_EMIT_ALLOWLIST:
                violations.append(
                    f"{token} [{call_form}] event_type={event_type or '<dynamic>'}"
                )
    assert not sorted(violations), (
        "Gameplay emit policy violation. Cataloged gameplay events must be emitted via "
        "engine.event_emit.emit_gameplay_event(...). For legacy non-catalog emits, add an explicit "
        f"allowlist rationale if unavoidable. Unexpected legacy emit sites: {sorted(violations)}"
    )


def test_no_new_mesh_event_bus_imports_in_gameplay_scopes(scoped_file_findings: tuple[FileFindings, ...]) -> None:
    violations: list[str] = []
    for _emits, import_violations in scoped_file_findings:
        violations.extend(import_violations)
    assert not sorted(violations), (
        "Gameplay import policy violation. New gameplay modules must route via "
        "engine.event_emit instead of importing MeshEventBus directly. "
        f"Unexpected imports: {sorted(violations)}"
    )


def test_policy_detector_catches_synthetic_legacy_emit_violation() -> None:
    source = (
        "from engine.combat_constants import EVENT_COMBAT_ATTACK\n"
        "class Demo:\n"
        "    def run(self):\n"
        "        self.window.event_bus.emit(EVENT_COMBAT_ATTACK, value=1)\n"
    )
    path = ROOT / "synthetic_policy_sample.py"
    tree = ast.parse(source, filename="synthetic_policy_sample.py")
    tokens = _find_legacy_emit_tokens(path, tree)
    assert tokens == [
        ("synthetic_policy_sample.py:4", "combat_attack", "self.window.event_bus.emit")
    ], "Synthetic legacy emit violation was not detected; policy scanner is broken."


def test_mesh_event_bus_import_allowlist_tolerates_line_drift_for_game_window_owner() -> None:
    path = ROOT / "engine" / "game.py"
    source = "from .events import MeshEvent, MeshEventBus\n"
    shifted_source = "\n\n\n" + source

    tree = ast.parse(source, filename="engine/game.py")
    shifted_tree = ast.parse(shifted_source, filename="engine/game.py")

    expected = [("engine/game.py", ("MeshEvent", "MeshEventBus"))]
    assert _find_mesh_event_bus_import_tokens(path, tree) == expected
    assert _find_mesh_event_bus_import_tokens(path, shifted_tree) == expected
    assert _find_unallowlisted_mesh_event_bus_imports(path, shifted_tree) == []


def test_mesh_event_bus_import_allowlist_rejects_symbol_set_drift() -> None:
    source = "from .events import MeshEvent, MeshEventBus, UnexpectedSymbol\n"
    path = ROOT / "engine" / "game.py"
    tree = ast.parse(source, filename="engine/game.py")

    assert _find_unallowlisted_mesh_event_bus_imports(path, tree) == [
        "engine/game.py [MeshEvent, MeshEventBus, UnexpectedSymbol]"
    ]
