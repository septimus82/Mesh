"""TD3-T3d (owner Q3, 2026-12-21: "Pinned reference"): each unit split out of Mesh Studio (``Studio``) or its HD-2D
view (``Hd2dView``) keeps a typed reference to the editor it is part of, and this test pins, from the code (AST),
exactly which of that editor's members it uses. Owner: "a subsystem receives only the dependencies it uses".

- **Shrink-only.** The members a unit reads, writes or calls through ``self.studio`` / ``self.view`` equal its frozen
  set below. One it stops using is taken off the set; a new one fails until a person decides the unit should reach it.
  A use is ``self.<ref>.X`` or ``<alias>.X``, the alias bound from the reference (``studio = self.studio``,
  ``studio, form = self.studio, ...``); ``self.view.studio.X`` is a Studio member.
- **The reference is only used that way.** Handing it whole to anything (``f(self.studio)``, ``getattr(self.view,
  ...)``, ``x = [self.studio]``) or binding it anywhere but ``__init__`` fails: that would reach members unseen.
- **No new cycle.** The unit imports ``engine.studio`` / ``engine.studio_hd2d`` under ``TYPE_CHECKING`` only.
- **It owns what moved.** No method of the unit is still defined on the editor it came from, and none of the fields
  its ``__init__`` makes is still set there.

Limits: names built at run time (``getattr(self, "stu" + "dio")``, ``exec``), a reference smuggled through another
object, or an alias rebound later in the same function are not followed: a guard against habit, not a sandbox."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
PARENTS = {"engine.studio", "engine.studio_hd2d"}
# module -> (unit class, the editor class it moved out of (file, class), {reference: the members it uses})
UNITS: dict[str, tuple[str, tuple[str, str], dict[str, frozenset[str]]]] = {
    "engine/studio_brush.py": ("TerrainBrush", ("engine/studio_hd2d.py", "Hd2dView"), {
        "studio": frozenset({"_edit", "_field", "_in_map", "_label", "_rebuild", "_refresh_top_bar", "_reload", "_say",
                             "keys", "panning", "project", "window"}),
        "view": frozenset({"_button", "_new_world", "ground_changed", "ground_hit", "refresh_buried", "renderer", "river",
                           "timings"}),
    }),
    "engine/studio_lighting.py": ("LightingEditor", ("engine/studio.py", "Studio"), {
        "studio": frozenset({"_button", "_edit", "_field", "_flush_fields", "_label", "_labeled", "_rebuild", "_say",
                             "_text", "_toggle", "_toggle_expand", "expanded", "handle_drag", "hd2d", "panel",
                             "place_prefab", "project", "selected", "tool", "window", "zoom"}),
    }),
    "engine/studio_models.py": ("ModelLibrary", ("engine/studio_hd2d.py", "Hd2dView"), {
        "studio": frozenset({"_button", "_field", "_flush_fields", "_images", "_label", "_labeled", "_rebuild",
                             "_reload", "_say", "_textures", "_thumbs", "panel", "panel_scroll", "project", "window"}),
        "view": frozenset({"_button", "start_placing", "structures"}),
    }),
    "engine/studio_routes.py": ("RouteEditor", ("engine/studio.py", "Studio"), {
        "studio": frozenset({"_apply_camera", "_button", "_edit", "_entity", "_flush_fields", "_label", "_rebuild",
                             "_say", "_text", "_to_world", "panel", "place_prefab", "project", "tool", "window", "zoom"}),
    }),
}
REFS = ("studio", "view")  # self.view.studio is the Studio


def _class(path: str, name: str) -> ast.ClassDef:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    found = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == name]
    assert len(found) == 1, f"{path}: one class {name}"
    return found[0]


def _root(node: ast.AST, aliases: dict[str, str]) -> str | None:
    """Which reference an expression is (``"studio"``, ``"view"``), or None."""
    if isinstance(node, ast.Name):
        return aliases.get(node.id)
    if isinstance(node, ast.Attribute):
        if isinstance(node.value, ast.Name) and node.value.id == "self" and node.attr in REFS:
            return node.attr
        if node.attr == "studio" and _root(node.value, aliases) == "view":
            return "studio"
    return None


def _pairs(target: ast.AST, value: ast.AST) -> list[tuple[ast.AST, ast.AST]]:
    if isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)) and len(target.elts) == len(value.elts):
        return [p for t, v in zip(target.elts, value.elts) for p in _pairs(t, v)]
    return [(target, value)]


def _scan(cls: ast.ClassDef) -> tuple[dict[str, set[str]], list[str]]:
    """(the members used per reference, problems) for one unit class."""
    used: dict[str, set[str]] = {ref: set() for ref in REFS}
    problems: list[str] = []
    for method in cls.body:
        if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        init = method.name == "__init__"
        # __init__'s first parameter after self is the editor it is given (``view``)
        aliases = {method.args.args[1].arg: "view"} if init and len(method.args.args) > 1 else {}
        allowed: set[int] = set()
        nodes = list(ast.walk(method))
        for node in nodes:  # aliases, and the bindings of the references themselves
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    for t, v in _pairs(target, node.value):
                        ref = _root(v, aliases)
                        if ref is None:
                            continue
                        if isinstance(t, ast.Name):
                            aliases[t.id] = ref
                            allowed.add(id(v))
                        elif init and isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self" and t.attr in REFS:
                            allowed |= {id(v), id(t)}
        for node in nodes:
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self" and node.attr in REFS \
                    and isinstance(node.ctx, ast.Store) and id(node) not in allowed:
                problems.append(f"{cls.name}.{method.name}:{node.lineno}: rebinds self.{node.attr} outside __init__")
            if isinstance(node, ast.Attribute):
                ref = _root(node.value, aliases)
                if ref is not None:
                    allowed.add(id(node.value))
                    if _root(node, aliases) is None:  # (self.view.studio is the Studio itself, not a member)
                        used[ref].add(node.attr)
        for node in nodes:
            if _root(node, aliases) is not None and id(node) not in allowed and not (
                    isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)):
                problems.append(f"{cls.name}.{method.name}:{node.lineno}: uses the {_root(node, aliases)} reference whole "
                                f"({ast.unparse(node)}), not one of its members")
    return used, problems


def _type_checking(node: ast.If) -> bool:
    test = node.test
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


def _runtime_imports(tree: ast.AST) -> set[str]:
    found: set[str] = set()
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.If) and _type_checking(node):
            found |= {name for child in node.orelse for name in _runtime_imports(ast.Module(body=[child], type_ignores=[]))}
            continue
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module)
            found |= {f"{node.module}.{alias.name}" for alias in node.names}
        found |= _runtime_imports(node)
    return found


def _defined(cls: ast.ClassDef) -> tuple[set[str], set[str]]:
    """(method names, ``self.X`` names assigned in ``__init__``)."""
    methods = {n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    fields: set[str] = set()
    for node in cls.body:
        if isinstance(node, ast.FunctionDef) and node.name == "__init__":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Attribute) and isinstance(sub.ctx, ast.Store) and isinstance(sub.value, ast.Name) and sub.value.id == "self":
                    fields.add(sub.attr)
    return methods, fields


def _stores(cls: ast.ClassDef) -> set[str]:
    return {n.attr for n in ast.walk(cls) if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Store)
            and isinstance(n.value, ast.Name) and n.value.id == "self"}


@pytest.mark.parametrize("module", sorted(UNITS))
def test_a_unit_uses_exactly_its_pinned_members_of_the_editor(module: str) -> None:
    name, _parent, pinned = UNITS[module]
    used, problems = _scan(_class(module, name))
    assert not problems, "\n".join(problems)
    for ref in REFS:
        want = pinned.get(ref, frozenset())
        assert used[ref] == want, (
            f"{name}'s {ref} members changed. New: {sorted(used[ref] - want)} (a unit receives only what it uses: "
            f"reach it through something it owns, or pin it here on purpose); no longer used: {sorted(want - used[ref])} "
            "(take them off the list).")


@pytest.mark.parametrize("module", sorted(UNITS))
def test_a_unit_imports_its_editor_for_type_checking_only(module: str) -> None:
    imports = _runtime_imports(ast.parse((ROOT / module).read_text(encoding="utf-8")))
    bad = {m for m in imports if m in PARENTS or any(m.startswith(f"{parent}.") for parent in PARENTS)}
    assert not bad, f"{module} imports {sorted(bad)} at run time: a new import cycle (TYPE_CHECKING only)"


@pytest.mark.parametrize("module", sorted(UNITS))
def test_a_unit_owns_what_moved_out_of_its_editor(module: str) -> None:
    name, (parent_path, parent_name), _pinned = UNITS[module]
    methods, fields = _defined(_class(module, name))
    parent = _class(parent_path, parent_name)
    parent_methods, _parent_fields = _defined(parent)
    again = sorted((methods & parent_methods) - {"__init__"})
    assert not again, f"{parent_name} defines {name}'s methods again: {again}"
    kept = sorted((fields - set(REFS)) & _stores(parent))
    assert not kept, f"{parent_name} still sets {name}'s fields: {kept}"


def test_the_pins_name_members_the_editors_have() -> None:
    """A pinned member exists on its editor (a stale pin would hide a typo)."""
    from engine.studio import Studio
    from engine.studio_hd2d import Hd2dView

    classes = {"studio": Studio, "view": Hd2dView}
    missing = []
    for module, (_name, _parent, pinned) in UNITS.items():
        for ref, members in pinned.items():
            cls = classes[ref]
            fields = {f for base in cls.__mro__ if base.__module__.startswith("engine.studio")  # (and its mixins')
                      for f in _stores(_class(Path(inspect.getfile(base)).relative_to(ROOT).as_posix(), base.__name__))}
            missing += [f"{module}: {ref}.{m}" for m in sorted(members) if not hasattr(cls, m) and m not in fields]
    assert not missing, missing
