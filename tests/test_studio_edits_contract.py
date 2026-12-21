"""TD3-T3d (owner Q2, 2026-12-21: "Checked by a test"): Studio keeps ``Project.edit_scene``, and this test checks what
that path may do, from the code (AST), in every Studio module (``engine/studio*.py`` but ``studio_project``):

1. Every room edit Studio makes runs only catalogue ops. Each change handed to one of the edit doors (``_edit``,
   ``partial(self._edit, ...)``, ``RiverTool._commit``, ``project.edit_scene``) is resolved (a lambda, a local ``def``,
   ``ops.X`` or ``partial(ops.X, ...)``); every ``ops.X`` it calls must be in ``authoring.EDIT_OPS`` (apart from the
   named pure helpers), and it may not write the room by hand: no store, ``del`` or mutating call on the room or on a
   name bound from it (assignment, loop or comprehension target), and the room goes to nothing but ``ops.X(...)``. A
   change that can't be resolved fails; so does a door used as a value (``door = self._edit``).
   ``ops`` is ``engine.project_ops`` wherever it is bound, and no op is imported under its own name.
2. The edit entry points are a fixed set: the functions that call ``Project.edit_scene`` are exactly ``EDIT_SCENE_CALLERS``,
   and inside the two doors ``edit_scene`` gets only the door's own ``change``.
3. Every ``project.<method>(...)`` call is classified in T2c's table (tests/test_authoring_catalogue_contract.py) as an
   authoring operation (the very function ``authoring`` registers), an import, session plumbing or read-only; and
   nothing reached through ``project`` (or a name bound from it) is written outside a door, apart from
   ``PROJECT_WRITES`` (which room is open: session plumbing).

So anything Studio can do to a room, an AI or the CLI can do through ``authoring.apply`` (owner D4), and a new Studio
feature can't add an edit the catalogue doesn't have.

Limits: a guard against the idioms code really uses, by accident or habit, not a sandbox. It reads the source as
written: names built at run time (``getattr(self, "_" + "edit")``, ``exec``/``eval``, ``importlib``), the room reached
through another object's attribute or a module global, or a helper outside the Studio modules that edits on Studio's
behalf are not followed. ``getattr``/``setattr``/``delattr`` with a door's name or ``"project"`` written out, and
``setattr``/``delattr`` on anything reached through ``project``, fail."""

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
# The functions that call Project.edit_scene: the two doors, and the 8 "hot apply" edits, the view's 5 and its brush's 3
# (the view already shows the change, so no reload). A new one fails until it is added here, on purpose.
EDIT_SCENE_CALLERS = DOOR_DEFS | {f"studio_hd2d.py::Hd2dView.{name}" for name in (
    "set_motion", "set_dof", "set_post", "set_haze", "set_bloom")} | {f"studio_brush.py::TerrainBrush.{name}" for name in (
    "end_stroke", "_end_scatter", "_end_paint")}
PURE_HELPERS = {"clip_spec"}  # ops functions a change may call to build an argument (they read nothing of the room)
MUTATORS = {"update", "setdefault", "pop", "popitem", "append", "extend", "insert", "remove", "clear", "__setitem__",
            "__delitem__", "sort", "reverse"}
# The only writes through ``project`` outside a door: which project (``__init__``) and which room is open.
PROJECT_WRITES = {("studio.py", "Studio.__init__", "self.project"), ("studio.py", "Studio.switch_room", "self.project.current"),
                  ("studio.py", "open_studio", "project.current")}


@functools.cache  # (each subtree walked once for all the checks: the contract stays cheap on the fast tier)
def _walk(node: ast.AST) -> tuple[ast.AST, ...]:
    return tuple(ast.walk(node))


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


def _is_partial(func: ast.AST) -> bool:
    return (isinstance(func, ast.Name) and func.id == "partial") or (isinstance(func, ast.Attribute) and func.attr == "partial")


def _door_calls(fn: ast.AST) -> tuple[list[tuple[ast.Call, str, ast.expr | None]], list[ast.Attribute]]:
    """((call, door, the change handed to it) for each edit-door call in ``fn``, doors used as values)."""
    out: list[tuple[ast.Call, str, ast.expr | None]] = []
    used: set[int] = set()
    for call in _walk(fn):
        if not isinstance(call, ast.Call):
            continue
        func, args = call.func, list(call.args)
        if _is_partial(func) and args and isinstance(args[0], ast.Attribute) and args[0].attr in DOORS:
            door, args = args[0].attr, args[1:]
            used.add(id(call.args[0]))
        elif isinstance(func, ast.Attribute) and func.attr in DOORS:
            door = func.attr
            used.add(id(func))
        else:
            continue
        change = args[0] if args else next((k.value for k in call.keywords if k.arg == "change"), None)
        out.append((call, door, change))
    loose = [n for n in _walk(fn) if isinstance(n, ast.Attribute) and n.attr in DOORS and id(n) not in used]
    return out, loose


def _op(node: ast.AST) -> str | None:
    """``X`` for ``ops.X``."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "ops":
        return node.attr
    return None


def _root(node: ast.AST) -> str | None:
    while isinstance(node, (ast.Subscript, ast.Attribute, ast.Call, ast.Starred)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else None


def _stores(node: ast.AST) -> list[ast.expr]:
    """The targets ``node`` writes (tuple targets taken apart)."""
    targets: list[ast.expr] = list(node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]
                               if isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr, ast.For, ast.comprehension)) else
                               [i.optional_vars for i in node.items if i.optional_vars] if isinstance(node, ast.With) else [])
    out: list[ast.expr] = []
    while targets:
        target = targets.pop()
        if isinstance(target, (ast.Tuple, ast.List)):
            targets += target.elts
        else:
            out.append(target.value if isinstance(target, ast.Starred) else target)
    return out


def _self_attr(node: ast.AST, names: frozenset[str]) -> bool:
    return isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self" \
        and node.attr in names


def _writes(body: ast.AST, owned: set[str], *, through_project: bool = False,
            kept: frozenset[str] = frozenset()) -> list[ast.AST]:
    """Stores, ``del``s and mutating calls in ``body`` on something rooted in a name in ``owned`` (with
    ``through_project``: also anything reached through ``.project``, or through a ``self.<attr>`` in ``kept``; rebinding
    such an attribute itself is no write)."""
    def hit(node: ast.AST, top: ast.AST | None) -> bool:
        while isinstance(node, (ast.Subscript, ast.Attribute, ast.Call)):
            if through_project and isinstance(node, ast.Attribute) and node.attr == "project":
                return True
            if node is not top and _self_attr(node, kept):
                return True
            node = node.func if isinstance(node, ast.Call) else node.value
        return isinstance(node, ast.Name) and node.id in owned

    found: list[ast.AST] = []
    for node in _walk(body):
        found += [t for t in _stores(node) if isinstance(t, (ast.Subscript, ast.Attribute)) and hit(t, t)]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in MUTATORS \
                and hit(node.func.value, None):
            found.append(node)
    return found


def _hand_writes(body: ast.Lambda | ast.FunctionDef) -> list[str]:
    """What a change does to the room that no op does: a store, ``del`` or mutating call on the room or on a name bound
    from it (assignment, loop, comprehension), or handing one of those to anything but ``ops.X(...)``. (A closure's own
    dict, like ``made["id"] = sid``, is not the room; nor is the id an op returns next to it.)"""
    room = {a.arg for a in body.args.args + body.args.kwonlyargs}
    grown = True
    while grown:  # names bound from the room, or from names bound from it
        grown = False
        for node in _walk(body):
            source = node.iter if isinstance(node, (ast.For, ast.comprehension)) else getattr(node, "value", None) \
                if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) else None
            if source is None or not any(isinstance(n, ast.Name) and n.id in room for n in _walk(source)):
                continue
            targets = _stores(node)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and _op(node.value.func):
                targets = [t.elts[0] if isinstance(t, ast.Tuple) else t for t in node.targets]  # (room, new id)
            names = {n.id for t in targets for n in _walk(t) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            if names - room:
                room |= names
                grown = True
    found = [ast.unparse(w) for w in _writes(body, room)]

    def roomy(node: ast.AST) -> bool:  # the room, part of it, or what an op returned
        op_call = isinstance(node, ast.Call) and _op(node.func)
        return bool(op_call) or (isinstance(node, ast.Subscript) and roomy(node.value)) or (
            isinstance(node, (ast.Name, ast.Subscript, ast.Attribute, ast.Call, ast.Starred)) and _root(node) in room)

    for node in _walk(body):
        if isinstance(node, ast.Call) and not _op(node.func):
            given = node.args + [k.value for k in node.keywords]
            found += [f"{ast.unparse(a)} handed to {ast.unparse(node.func)}" for a in given
                      if isinstance(a, (ast.Name, ast.Subscript, ast.Attribute, ast.Starred)) and _root(a) in room]
        elif isinstance(node, ast.Dict) and any(roomy(v) for v in node.values):
            found.append(f"a room built by hand: {ast.unparse(node)[:80]}")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.BitOr, ast.Add)) and (
                roomy(node.left) or roomy(node.right)):
            found.append(f"a room built by hand: {ast.unparse(node)[:80]}")
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name) and node.target.id in room:
            found.append(f"a room built by hand: {ast.unparse(node)[:80]}")

    def result(node: ast.AST | None) -> bool:  # what a change may give back: an op's answer, or the room
        if isinstance(node, ast.IfExp):
            return result(node.body) and result(node.orelse)
        target = node.value if isinstance(node, ast.Subscript) else node
        return bool(isinstance(target, ast.Call) and _op(target.func)) or (
            isinstance(node, ast.Name) and node.id in room)

    found += [f"gives back neither an op's answer nor the room: {ast.unparse(r) if r is not None else 'None'}"[:120]
              for r in _results(body) if not result(r)]
    return found


def _results(fn: ast.Lambda | ast.FunctionDef) -> list[ast.expr | None]:
    """What ``fn`` gives back: a lambda's body, or each ``return`` of a ``def`` (not of a function nested in it); a
    ``def`` that can end without one gives back None."""
    if isinstance(fn, ast.Lambda):
        return [fn.body]
    found: list[ast.expr | None] = []
    todo: list[ast.AST] = list(fn.body)
    while todo:
        node = todo.pop()
        if isinstance(node, ast.Return):
            found.append(node.value)
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            todo += ast.iter_child_nodes(node)
    if not isinstance(fn.body[-1], ast.Return):
        found.append(None)
    return found


def _change_problems(fn: ast.AST, change: ast.expr | None) -> tuple[list[str], list[str]]:
    """(the ops the change runs, its problems)."""
    if change is None:
        return [], ["no change handed to the door"]
    if _op(change):
        return [str(_op(change))], []
    if isinstance(change, ast.Call) and _is_partial(change.func) and change.args and _op(change.args[0]):
        return [str(_op(change.args[0]))], []
    body: ast.Lambda | ast.FunctionDef | None = change if isinstance(change, ast.Lambda) else None
    if isinstance(change, ast.Name):
        body = next((n for n in _walk(fn) if isinstance(n, ast.FunctionDef) and n is not fn
                     and n.name == change.id), None)
    if body is None:
        return [], [f"a change it can't resolve: {ast.unparse(change)[:80]}"]
    ran = [str(_op(c.func)) for c in _walk(body) if isinstance(c, ast.Call) and _op(c.func)]
    problems = [f"writes the room by hand: {w}" for w in _hand_writes(body)]
    if not [o for o in ran if o not in PURE_HELPERS]:
        problems.append("runs no catalogue op")
    return ran, problems


def _ops_bindings(tree: ast.Module) -> list[tuple[int, str]]:
    """``ops`` bound to anything but ``engine.project_ops`` (import, assignment, parameter), and ops imported under
    their own names (``from engine.project_ops import set_light``: a call the scan can't see as ``ops.X``)."""
    from engine import project_ops

    found: list[tuple[int, str]] = []
    for node in _walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("engine.project_ops") and (alias.name, alias.asname) != ("engine.project_ops", "ops"):
                    found.append((node.lineno, f"bind {alias.name} as `ops` (import engine.project_ops as ops)"))
                elif alias.asname == "ops" and alias.name != "engine.project_ops":
                    found.append((node.lineno, f"`ops` is {alias.name}, not engine.project_ops"))
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                full = f"{node.module}.{alias.name}"
                if full.startswith("engine.project_ops") and (full, alias.asname) != ("engine.project_ops", "ops") \
                        and (node.module != "engine.project_ops" or callable(getattr(project_ops, alias.name, None))):
                    found.append((node.lineno, f"{full} imported by its own name: call it as ops.{alias.name}"))
                elif alias.asname == "ops" and full != "engine.project_ops":
                    found.append((node.lineno, f"`ops` is {full}, not engine.project_ops"))
    # ``ops`` assigned in a module that reads ``ops.X`` as ops, or a parameter of a function that does.
    nodes = _walk(tree)
    if any(_op(n) for n in nodes):
        found += [(s.lineno, f"`ops` rebound: {ast.unparse(s)}") for n in nodes for s in _stores(n)
                  if isinstance(s, ast.Name) and s.id == "ops"]
    for fn in nodes:
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and any(
                a.arg == "ops" for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs) \
                and any(_op(n) for n in _walk(fn)):
            found.append((fn.lineno, "a parameter named `ops` in a function that calls ops.X"))
    return found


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
        problems += [f"{path.name}:{line}: {p}" for line, p in _ops_bindings(tree)]
        for qualified, fn in _methods(tree):
            where = f"{path.name}::{qualified}"
            calls, loose = _door_calls(fn)
            problems += [f"{path.name}:{n.lineno} {qualified}: the edit door used as a value: {ast.unparse(n)}" for n in loose]
            own = fn.args.args[1].arg if where in DOOR_DEFS and len(fn.args.args) > 1 else None
            for call, door, change in calls:
                if door == "edit_scene":
                    callers.add(where)
                if door == "edit_scene" and isinstance(change, ast.Name) and change.id == own:
                    continue  # the door passing its own change on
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


@functools.cache
def _kept() -> frozenset[str]:
    """``self.<attr>`` names that some Studio code binds to something reached through ``project`` (today ``tilesets``,
    ``_unsettled_room``, ``_assets``): writing *through* them is writing the project; rebinding them is not."""
    return frozenset(t.attr for _path, tree in _trees() for node in _walk(tree)
                     if isinstance(node, (ast.Assign, ast.AnnAssign)) and _from_project(node.value)
                     for t in _stores(node) if _self_attr(t, frozenset([getattr(t, "attr", "")]))) - {"project"}


def test_every_project_call_is_classified_and_nothing_writes_through_project() -> None:
    problems, seen, allowed = [], set(), set()
    kept = _kept()
    for path, tree in _trees():
        for call in _walk(tree):  # reflection that names a door or the project, or writes the project
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in (
                    "getattr", "setattr", "delattr", "hasattr") and len(call.args) >= 2:
                name = call.args[1].value if isinstance(call.args[1], ast.Constant) else None
                if name in DOORS | {"project"} or (call.func.id in ("setattr", "delattr") and (
                        _from_project(call.args[0], kept) or _self_attr(call.args[0], kept))):
                    problems.append(f"{path.name}:{call.lineno}: {ast.unparse(call)[:80]}: name the door or the project "
                                    "in the code (reflection hides it from this contract)")
        for qualified, fn in [*_methods(tree), ("<module>", tree)]:
            bodies = [fn] if qualified != "<module>" else [n for n in tree.body if not isinstance(
                n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
            for body in bodies:
                from_project = {"project"}  # and every name bound from something reached through it
                for node in _walk(body):
                    source = node.iter if isinstance(node, (ast.For, ast.comprehension)) else getattr(node, "value", None)
                    if _from_project(source, kept):
                        from_project |= {t.id for t in _stores(node) if isinstance(t, ast.Name)}
                for write in _writes(body, from_project, through_project=True, kept=kept):
                    target = ast.unparse(write.func.value if isinstance(write, ast.Call) else write)
                    allowed.add((path.name, qualified, target))
                    if (path.name, qualified, target) not in PROJECT_WRITES:
                        problems.append(f"{path.name}:{write.lineno} {qualified}: writes {ast.unparse(write)[:80]} "
                                        "outside an edit door (edit through Studio._edit)")
        for call in _walk(tree):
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
    assert PROJECT_WRITES <= allowed, f"PROJECT_WRITES names writes that are gone: {sorted(PROJECT_WRITES - allowed)}"


def _from_project(value: ast.AST | None, kept: frozenset[str] = frozenset()) -> bool:
    """Is ``value`` something reached through ``project`` (``self.project.scene()``, ``project.scenes[k]``, or a
    ``self.<attr>`` in ``kept``)?"""
    while isinstance(value, (ast.Subscript, ast.Attribute, ast.Call)):
        if isinstance(value, ast.Attribute) and value.attr == "project" or _self_attr(value, kept):
            return True
        value = value.func if isinstance(value, ast.Call) else value.value
    return isinstance(value, ast.Name) and value.id == "project"
