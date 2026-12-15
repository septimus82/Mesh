"""No surface takes a project lock by a rule of its own (TD3-T1b, #917, owner decision D1).

``engine.project_ownership.owner_of`` is the one answer to "whose project is this folder"; ``ownership_root`` is it (or
the folder itself, outside any project). Every ``acquire(`` outside that module must pass, as its root, a call of
``ownership_root`` / ``owner_of``, or a name that is only ever assigned from one in the same scope, however the module or
the function was imported (``import ... as m``, ``from ... import acquire as take``), and wherever it is called (module
level too). One named caller builds its roots in a generator and is allowed. A new acquirer fails here until it does
the same.
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
OWN_RULES = {"ownership_root", "owner_of"}
MODULES = {"engine.project_ownership", "engine.editor.project_ownership"}
SKIP = {"engine/project_ownership.py", "engine/editor/project_ownership.py"}
# (file, function) -> why its root isn't a direct call: ``ownership_root`` makes every root it loops over
NAMED = {
    ("mesh_cli/write_guard.py", "own_for_write"): "one lock per destination's project, in destination order",
}


def _is_own_call(node: ast.AST | None) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Name) and f.id in OWN_RULES) or (isinstance(f, ast.Attribute) and f.attr in OWN_RULES)


def _contains_own_call(scope: ast.AST) -> bool:
    return any(_is_own_call(n) for n in ast.walk(scope))


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return ""


def _aliases(tree: ast.AST) -> tuple[set[str], set[str]]:
    """(names bound to the ownership module, names bound to its ``acquire``), from every import in the file."""
    modules, functions = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name in MODULES}
        elif isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                if f"{node.module}.{a.name}" in MODULES:
                    modules.add(a.asname or a.name)
                elif node.module in MODULES and a.name == "acquire":
                    functions.add(a.asname or a.name)
    return modules, functions


def _scope_of(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> ast.AST:
    while node in parents:
        node = parents[node]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
            return node
    raise AssertionError("no scope")


def _root_ok(root: ast.AST | None, scope: ast.AST) -> bool:
    if _is_own_call(root):
        return True
    if not isinstance(root, ast.Name):
        return False
    values: list[ast.AST | None] = []
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):  # (a parameter is a root of someone else's: not an owner call)
        args = scope.args
        if root.id in {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg) if a}:
            values.append(None)
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == root.id for t in node.targets):
            values.append(node.value)
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr, ast.AugAssign)) and isinstance(node.target, ast.Name) \
                and node.target.id == root.id:
            values.append(node.value)
        elif isinstance(node, (ast.For, ast.comprehension, ast.withitem)):
            target = node.target if not isinstance(node, ast.withitem) else node.optional_vars
            if isinstance(target, ast.Name) and target.id == root.id:
                values.append(None)
    return bool(values) and all(_is_own_call(v) for v in values)


@functools.cache
def _tree(source: str) -> ast.Module:
    return ast.parse(source)  # (read-only: every test of a source shares the one parse)


def violations(source: str, rel: str) -> tuple[list[str], set[tuple[str, str]]]:
    """The ``acquire(`` calls in ``source`` whose root isn't an owner call, and the named callers it used."""
    tree = _tree(source)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    modules, functions = _aliases(tree)
    bad, used = [], set()
    for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
        f = call.func
        is_acquire = (isinstance(f, ast.Name) and f.id in functions) or (
            isinstance(f, ast.Attribute) and f.attr == "acquire" and (_dotted(f.value) in modules | MODULES))
        if not is_acquire:
            continue
        scope = _scope_of(call, parents)
        root = call.args[0] if call.args else next((k.value for k in call.keywords if k.arg == "root"), None)
        name = getattr(scope, "name", "<module>")
        if _root_ok(root, scope):
            continue
        if (rel, name) in NAMED and _contains_own_call(scope):  # (its roots are made by an owner function)
            used.add((rel, name))
            continue
        bad.append(f"{rel}:{call.lineno} ({name})")
    return bad, used


@functools.cache
def _acquirer_files() -> tuple[tuple[str, str], ...]:
    found = []
    for folder in ("engine", "mesh_cli", "tooling"):
        for path in sorted((REPO / folder).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            source = path.read_text(encoding="utf-8-sig") if rel not in SKIP else ""
            if "acquire" in source:  # (a file that never says the word can't take a lock: no need to parse it)
                found.append((rel, source))
    return tuple(found)


def test_every_acquire_passes_the_one_owner() -> None:
    bad, used = [], set()
    for rel, source in _acquirer_files():
        found, took = violations(source, rel)
        bad += found
        used |= took
    assert not bad, "acquire() with a root rule of its own, not owner_of/ownership_root: " + ", ".join(bad)
    assert used == set(NAMED), f"stale named acquirers: {sorted(set(NAMED) - used)}"


def test_the_scan_sees_the_acquirers() -> None:
    seen = set()
    for rel, source in _acquirer_files():
        tree = _tree(source)
        modules, functions = _aliases(tree)
        if any(isinstance(n, ast.Call) and ((isinstance(n.func, ast.Attribute) and n.func.attr == "acquire"
                                             and _dotted(n.func.value) in modules) or
                                            (isinstance(n.func, ast.Name) and n.func.id in functions))
               for n in ast.walk(tree)):
            seen.add(rel)
    assert {"engine/studio.py", "engine/game_launch.py", "engine/live_session_bridge.py", "engine/authoring_session.py",
            "mesh_cli/saves.py", "mesh_cli/blank_project.py", "mesh_cli/ai.py", "mesh_cli/write_guard.py",
            "engine/mcp_server/tools.py", "engine/console_runtime/handlers_ai.py",
            "engine/tooling/health_defaults.py"} <= seen


GOOD = "from engine import project_ownership as po\n\ndef f(x):\n    root = po.ownership_root(x)\n    return po.acquire(root, 'k')\n"
CAUGHT = {  # the ways to take a lock by a rule of one's own that the scan must still see
    "plain": "from engine import project_ownership as po\ndef f(x):\n    return po.acquire(x, 'k')\n",
    "aliased function": "from engine.project_ownership import acquire as take\ndef f(x):\n    return take(x, 'k')\n",
    "module alias": "import engine.project_ownership as m\ndef f(x):\n    return m.acquire(x, 'k')\n",
    "editor shim alias": "from engine.editor import project_ownership as m\ndef f(x):\n    return m.acquire(x, 'k')\n",
    "dotted import": "import engine.project_ownership\ndef f(x):\n    return engine.project_ownership.acquire(x, 'k')\n",
    "module level": "from engine import project_ownership as po\nHELD = po.acquire('.', 'k')\n",
    "owner call only somewhere inside": ("from engine import project_ownership as po\ndef f(x, c, y):\n"
                                         "    return po.acquire(x if c else po.ownership_root(y), 'k')\n"),
    "name assigned from an owner call, then another rule": ("from engine import project_ownership as po\ndef f(x, y):\n"
                                                           "    root = po.ownership_root(x)\n    root = y\n"
                                                           "    return po.acquire(root, 'k')\n"),
    "parameter normalised on one branch only": (
        "from engine import project_ownership as po\ndef f(root, c):\n    if c:\n        root = po.ownership_root(root)\n"
        "    return po.acquire(root, 'k')\n"),
    "keyword root": "from engine import project_ownership as po\ndef f(x):\n    return po.acquire(root=x, kind='k')\n",
}


def test_the_scan_accepts_an_owner_root() -> None:
    assert violations(GOOD, "x.py") == ([], set())
    assert violations("from engine import project_ownership as po\ndef f(x):\n    return po.acquire(po.owner_of(x), 'k')\n",
                      "x.py") == ([], set())


@pytest.mark.parametrize("name", sorted(CAUGHT))
def test_the_scan_catches(name: str) -> None:
    assert violations(CAUGHT[name], "x.py")[0], name


def test_the_named_caller_must_still_call_an_owner_function() -> None:
    named = ("from engine import project_ownership as po\ndef own_for_write(args, roots):\n"
             "    return [po.acquire(root, 'k') for root in roots]\n")
    assert violations(named, "mesh_cli/write_guard.py")[0] == ["mesh_cli/write_guard.py:3 (own_for_write)"]
    made = named.replace("for root in roots]", "for root in roots if po.ownership_root(root)]")
    assert violations(made, "mesh_cli/write_guard.py") == ([], {("mesh_cli/write_guard.py", "own_for_write")})
