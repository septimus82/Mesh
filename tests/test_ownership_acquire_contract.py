"""No surface takes a project lock by a rule of its own (TD3-T1b, #917, owner decision D1).

``engine.project_ownership.owner_of`` is the one answer to "whose project is this folder"; ``ownership_root`` is it (or
the folder itself, outside any project). Every ``acquire(`` outside that module passes ``ownership_root(...)`` or
``owner_of(...)``, or is one of the named callers below, whose function also calls ``ownership_root`` to make the root it
passes. A new acquirer fails here until it does the same.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
OWN_RULES = {"ownership_root", "owner_of"}
# (file, function) -> the root is made by ``ownership_root`` earlier in the same function
NAMED = {
    ("mesh_cli/write_guard.py", "own_for_write"): "one lock per destination's project, in destination order",
    ("engine/tooling/health_defaults.py", "fix"): "the world's project, found by world_scenes",
    ("engine/mcp_server/tools.py", "_own_for_files"): "the project the root is in, checked for a live session first",
}


def _is_acquire(call: ast.Call) -> bool:
    func = call.func
    return (isinstance(func, ast.Attribute) and func.attr == "acquire" and isinstance(func.value, ast.Name)
            and func.value.id in {"project_ownership", "po"}) or (isinstance(func, ast.Name) and func.id == "acquire")


def _calls(node: ast.AST, names: set[str]) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call):
            f = sub.func
            if (isinstance(f, ast.Name) and f.id in names) or (isinstance(f, ast.Attribute) and f.attr in names):
                return True
    return False


def _acquirers() -> list[tuple[str, str, ast.Call, ast.AST]]:
    found = []
    for folder in ("engine", "mesh_cli", "tooling"):
        for path in sorted((REPO / folder).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            if rel in {"engine/project_ownership.py", "engine/editor/project_ownership.py"}:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for fn in ast.walk(tree):
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call) and _is_acquire(n)):
                        found.append((rel, fn.name, call, fn))
    return found


def test_every_acquire_passes_the_one_owner() -> None:
    bad, used = [], set()
    for rel, name, call, fn in _acquirers():
        if call.args and _calls(call.args[0], OWN_RULES):
            continue
        if (rel, name) in NAMED and _calls(fn, OWN_RULES):
            used.add((rel, name))
            continue
        bad.append(f"{rel}:{call.lineno} ({name})")
    assert not bad, "acquire() with a root rule of its own, not owner_of/ownership_root: " + ", ".join(bad)
    assert used == set(NAMED), f"stale named acquirers: {sorted(set(NAMED) - used)}"


def test_the_scan_sees_the_acquirers() -> None:
    files = {rel for rel, _name, _call, _fn in _acquirers()}
    assert {"engine/studio.py", "engine/game_launch.py", "engine/live_session_bridge.py", "engine/authoring_session.py",
            "mesh_cli/saves.py", "mesh_cli/blank_project.py", "mesh_cli/ai.py", "mesh_cli/write_guard.py",
            "engine/mcp_server/tools.py", "engine/console_runtime/handlers_ai.py",
            "engine/tooling/health_defaults.py"} <= files
