"""TD3-T3d (owner Q2, 2026-12-21: "Checked by a test"): Studio keeps ``Project.edit_scene``, and this test checks what
that path may do, from the code (AST), in every Studio module (``engine/studio*.py`` but ``studio_project``):

1. Every room edit Studio makes runs only catalogue ops. Each change handed to one of the edit doors (``_edit``,
   ``partial(self._edit, ...)``, ``RiverTool._commit``, ``project.edit_scene``) is resolved (a lambda, a local ``def``,
   ``ops.X`` or ``partial(ops.X, ...)``); every ``ops.X`` it calls must be in ``authoring.EDIT_OPS`` (apart from the
   named pure helpers), and it may not write the room by hand. A change that can't be resolved fails.
2. The edit entry points are a fixed set: the functions that call ``Project.edit_scene`` are exactly ``EDIT_SCENE_CALLERS``.
3. Every ``project.<method>(...)`` call is classified in T2c's table (tests/test_authoring_catalogue_contract.py) as an
   authoring operation (the very function ``authoring`` registers), an import, session plumbing or read-only.

So anything Studio can do to a room, an AI or the CLI can do through ``authoring.apply`` (owner D4), and a new Studio
feature can't add an edit the catalogue doesn't have. Not seen: a project reached under another name
(``p = self.project``) or an op imported by its own name; neither occurs today."""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

from engine import authoring
from tests.test_authoring_catalogue_contract import APPLY, CLASSIFIED, IMPORT, READS

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
MODULES = sorted(p for p in (ROOT / "engine").glob("studio*.py") if p.name != "studio_project.py")
DOORS = {"_edit", "_commit", "edit_scene"}  # the calls that take a change (scene -> scene)
DOOR_DEFS = {"studio.py::Studio._edit", "studio_river.py::RiverTool._commit"}  # pass their own `change` on
# The functions that call Project.edit_scene: the two doors, and the view's 8 "hot apply" edits (the view already
# shows the change, so no reload). A new one fails until it is added here, on purpose.
EDIT_SCENE_CALLERS = DOOR_DEFS | {f"studio_hd2d.py::Hd2dView.{name}" for name in (
    "end_stroke", "_end_scatter", "_end_paint", "set_motion", "set_dof", "set_post", "set_haze", "set_bloom")}
PURE_HELPERS = {"clip_spec"}  # ops functions a change may call to build an argument (they read nothing of the room)
MUTATORS = {"update", "setdefault", "pop", "popitem", "append", "extend", "insert", "remove", "clear", "__setitem__"}


def _methods(tree: ast.Module) -> list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """(``Class.method`` or ``function``, node) for every module-level function and method; nested defs belong to
    the function they are in."""
    found: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                walk(child, f"{prefix}{child.name}.")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.append((prefix + child.name, child))

    walk(tree, "")
    return found


def _door_calls(fn: ast.AST) -> list[tuple[ast.Call, str, ast.expr | None]]:
    """(call, door, the change handed to it) for each edit-door call in ``fn``."""
    out: list[tuple[ast.Call, str, ast.expr | None]] = []
    for call in ast.walk(fn):
        if not isinstance(call, ast.Call):
            continue
        func, args = call.func, list(call.args)
        if (isinstance(func, ast.Name) and func.id == "partial" and args and isinstance(args[0], ast.Attribute)
                and args[0].attr in DOORS):
            door, args = args[0].attr, args[1:]
        elif isinstance(func, ast.Attribute) and func.attr in DOORS:
            door = func.attr
        else:
            continue
        change = args[0] if args else next((k.value for k in call.keywords if k.arg == "change"), None)
        out.append((call, door, change))
    return out


def _op(node: ast.AST) -> str | None:
    """``X`` for ``ops.X``."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "ops":
        return node.attr
    return None


def _root(node: ast.AST) -> str | None:
    while isinstance(node, (ast.Subscript, ast.Attribute, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _hand_writes(body: ast.Lambda | ast.FunctionDef) -> list[str]:
    """Writes into the room (or what an op returned) that no op made: a subscript/attribute store, ``del`` or a
    mutating method call on the change's parameter or a name the change itself bound. (A closure's own dict, like
    ``made["id"] = sid``, is not the room.)"""
    room = {a.arg for a in body.args.args + body.args.kwonlyargs}
    for node in ast.walk(body):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(
            node, (ast.AnnAssign, ast.NamedExpr)) else []
        for target in targets:
            room |= {n.id for n in ast.walk(target) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    found = []
    for node in ast.walk(body):
        stores = node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target] if isinstance(
            node, (ast.AugAssign, ast.AnnAssign)) else []
        found += [ast.unparse(t) for t in stores if isinstance(t, (ast.Subscript, ast.Attribute)) and _root(t) in room]
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in MUTATORS
                and _root(node.func.value) in room):
            found.append(ast.unparse(node))
    return found


def _change_problems(fn: ast.AST, change: ast.expr | None) -> tuple[list[str], list[str]]:
    """(the ops the change runs, its problems)."""
    if change is None:
        return [], ["no change handed to the door"]
    if _op(change):
        return [str(_op(change))], []
    if (isinstance(change, ast.Call) and isinstance(change.func, ast.Name) and change.func.id == "partial"
            and change.args and _op(change.args[0])):
        return [str(_op(change.args[0]))], []
    body: ast.Lambda | ast.FunctionDef | None = change if isinstance(change, ast.Lambda) else None
    if isinstance(change, ast.Name):
        body = next((n for n in ast.walk(fn) if isinstance(n, ast.FunctionDef) and n is not fn
                     and n.name == change.id), None)
    if body is None:
        return [], [f"a change it can't resolve: {ast.unparse(change)[:80]}"]
    ran = [str(_op(c.func)) for c in ast.walk(body) if isinstance(c, ast.Call) and _op(c.func)]
    problems = [f"writes the room by hand: {w}" for w in _hand_writes(body)]
    if not [o for o in ran if o not in PURE_HELPERS]:
        problems.append("runs no catalogue op")
    return ran, problems


@functools.cache  # (one parse of each module for the three tests)
def _trees() -> tuple[tuple[Path, ast.Module], ...]:
    return tuple((path, ast.parse(path.read_text(encoding="utf-8"))) for path in MODULES)


@functools.cache
def _scan() -> tuple[dict[str, list[str]], set[str], list[str]]:
    """({"file:line function": ops run}, the functions calling edit_scene, problems)."""
    sites: dict[str, list[str]] = {}
    callers: set[str] = set()
    problems: list[str] = []
    for path, tree in _trees():
        for node in ast.walk(tree):  # `ops` must be engine.project_ops wherever it is bound
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    if (alias.asname or alias.name) == "ops":
                        source = f"{getattr(node, 'module', None) or ''}.{alias.name}".lstrip(".")
                        if source != "engine.project_ops":
                            problems.append(f"{path.name}:{node.lineno}: `ops` is {source}, not engine.project_ops")
        for qualified, fn in _methods(tree):
            where = f"{path.name}::{qualified}"
            for call, door, change in _door_calls(fn):
                if door == "edit_scene":
                    callers.add(where)
                if where in DOOR_DEFS:
                    continue
                ran, bad = _change_problems(fn, change)
                site = f"{path.name}:{call.lineno} {qualified}"
                sites[site] = ran
                problems += [f"{site}: {p}" for p in bad]
                problems += [f"{site}: runs ops.{o}, which is not an authoring edit (authoring.EDIT_OPS)"
                             for o in ran if o not in authoring.EDIT_OPS and o not in PURE_HELPERS]
    return sites, callers, problems


def test_every_studio_room_edit_runs_only_catalogue_ops() -> None:
    sites, _callers, problems = _scan()
    assert not problems, "Studio room edits outside the catalogue (add the op to authoring, or edit through one):\n" \
        + "\n".join(problems)
    assert len(sites) >= 100, f"the scan found only {len(sites)} edit sites: it no longer sees Studio's edits"


def test_the_edit_entry_points_are_a_fixed_set() -> None:
    _sites, callers, _problems = _scan()
    assert callers == EDIT_SCENE_CALLERS, (
        f"Functions calling Project.edit_scene changed. New: {sorted(callers - EDIT_SCENE_CALLERS)}; gone: "
        f"{sorted(EDIT_SCENE_CALLERS - callers)}. Edit through Studio._edit, or add the new door to "
        "EDIT_SCENE_CALLERS on purpose (its changes are checked like every other).")


def test_every_project_call_is_classified() -> None:
    problems, seen = [], set()
    for path, tree in _trees():
        for call in ast.walk(tree):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
                continue
            owner = call.func.value
            if not ((isinstance(owner, ast.Attribute) and owner.attr == "project")
                    or (isinstance(owner, ast.Name) and owner.id == "project")):
                continue
            method, site = call.func.attr, f"{path.name}:{call.lineno} project.{call.func.attr}()"
            seen.add(method)
            if method == "edit_scene":
                continue  # the edit door: the two tests above
            kind = CLASSIFIED.get(f"engine/studio_project.py::Project.{method}")
            if kind is None or not (kind in (APPLY, IMPORT, READS) or kind.startswith("session plumbing: ")):
                problems.append(f"{site}: not classified in test_authoring_catalogue_contract ({kind!r})")
            elif kind == APPLY and method not in authoring._PROJECT_OPS:
                problems.append(f"{site}: classified as authoring.apply, but authoring registers no '{method}'")
    assert not problems, "\n".join(problems)
    assert {"edit_scene", "scene", "save", "add_room", "import_model"} <= seen, "the scan no longer sees Project calls"
