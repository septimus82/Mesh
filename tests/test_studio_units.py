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
- **Only the unit's own ``self`` reaches the editor** (REVIEW_978 P3-1, REVIEW_979 P3-2, REVIEW_981/982 P3-3). Anywhere
  in the unit's module, a ``.studio`` / ``.view`` read is ``self.studio``, ``self.view`` or ``self.view.studio`` (or,
  in ``__init__``, ``<its editor parameter>.studio``; ``<...>.window.view`` is arcade's own current view, no editor), and
  no function or lambda but the unit's methods takes a parameter named ``self``, nor is ``self`` bound anywhere; the
  unit's class body holds only plain methods (and staticmethods), so a unit's constants live at module level. A module
  helper, a class-body property, a nested helper or a lambda handed the unit would otherwise reach members unseen by
  the pins above.
- **The editors keep out of a unit's private parts** (REVIEW_981 P3-1, REVIEW_982 P3-1). No other ``engine/studio*.py``
  module reads a ``_``-prefixed member of a unit through the attribute its editor holds it in (``self.brush._x``,
  ``self.hd2d.brush._x``, ``self.lighting._x``).

Limits: names built at run time (``getattr(self, "stu" + "dio")``, ``exec``), a reference smuggled through another
object, or an alias rebound later in the same function are not followed: a guard against habit, not a sandbox."""

from __future__ import annotations

import ast
import functools
import inspect
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PARENTS = {"engine.studio", "engine.studio_hd2d"}
# module -> (unit class, the editor class it moved out of (file, class), {reference: the members it uses})
UNITS: dict[str, tuple[str, tuple[str, str], dict[str, frozenset[str]]]] = {
    "engine/studio_brush.py": ("TerrainBrush", ("engine/studio_hd2d.py", "Hd2dView"), {
        "studio": frozenset({"_edit", "_field", "_in_map", "_label", "_rebuild", "_refresh_top_bar", "_reload", "_say",
                             "keys", "panning", "project", "window"}),
        "view": frozenset({"_button", "ground_changed", "ground_hit", "refresh_buried", "renderer", "river",
                           "timings"}),
    }),
    "engine/studio_items.py": ("ItemForms", ("engine/studio.py", "Studio"), {
        "studio": frozenset({"_after_change", "_button", "_edit", "_entity", "_field", "_focus_after_build",
                             "_import_picture", "_label", "_open_picker_images", "_project_config", "_rebuild",
                             "_say", "_scroll_to", "_thumbs", "_toggle_expand", "arm_place", "expanded", "message", "panel", "panel_scroll",
                             "project", "why_refused"}),
    }),
    "engine/studio_lists.py": ("SearchList", ("engine/studio.py", "Studio"), {
        "studio": frozenset({"_button", "_field", "_focus_after_build", "_focusable", "_label", "_rebuild", "_rewindow", "_say",
                             "_thumbs", "panel", "panel_scroll", "project"}),
    }),
    "engine/studio_quests.py": ("QuestForms", ("engine/studio.py", "Studio"), {
        "studio": frozenset({"_after_change", "_button", "_entity", "_field", "_flag_field", "_flag_uses", "_focus_after_build", "_label",
                             "_rebuild", "_say", "_scroll_to", "_toggle_expand", "dlg_choice", "dlg_line", "expanded", "item_forms",
                             "panel", "panel_scroll", "project", "select", "selected", "switch_room", "tab", "why_refused"}),
    }),
    "engine/studio_templates.py": ("TemplateForms", ("engine/studio.py", "Studio"), {
        "studio": frozenset({"_after_change", "_button", "_field", "_focus_after_build", "_label", "_rebuild", "_say", "_scroll_to", "_thumbs",
                             "arm_place", "item_forms", "panel", "panel_scroll", "prefabs", "project", "select", "selected", "switch_room", "why_refused",
                             "window"}),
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


# The checks below read the same few modules ~30 times: each is parsed or searched once per text (the key is the source
# itself, so a changed or planted one is read afresh). Trees are read-only here.
@functools.cache
def _tree(source: str) -> ast.Module:
    return ast.parse(source)


def _class(path: str, name: str) -> ast.ClassDef:
    tree = _tree((ROOT / path).read_text(encoding="utf-8"))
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


@pytest.mark.fast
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


@pytest.mark.fast
@pytest.mark.parametrize("module", sorted(UNITS))
def test_a_unit_imports_its_editor_for_type_checking_only(module: str) -> None:
    imports = _runtime_imports(ast.parse((ROOT / module).read_text(encoding="utf-8")))
    bad = {m for m in imports if m in PARENTS or any(m.startswith(f"{parent}.") for parent in PARENTS)}
    assert not bad, f"{module} imports {sorted(bad)} at run time: a new import cycle (TYPE_CHECKING only)"


@pytest.mark.fast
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


def _body(fn: ast.AST) -> list[ast.AST]:
    """A function's nodes, without those of a function, lambda or class nested in it."""
    out, stack = [], list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        out.append(node)
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))
    return out


def _reach_findings(tree: ast.Module, unit: str) -> list[str]:
    """Every ``.studio`` / ``.view`` in the module not read from the unit's own ``self``, and every other way to get a
    ``self`` (a parameter of a non-method, a binding)."""
    cls = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == unit]
    methods = [m for c in cls for m in c.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
    init = {id(n): m.args.args[1].arg for m in methods if m.name == "__init__" and len(m.args.args) > 1 for n in _body(m)}
    out = [f"{item.lineno}: only plain methods (and staticmethods) in {unit}'s body: {ast.unparse(item).splitlines()[0]}"
           for c in cls for item in c.body if not (isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant))
           and (item not in methods or any(ast.unparse(d) != "staticmethod" for d in item.decorator_list))]
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)) and node not in methods:
            a = node.args
            if "self" in {p.arg for p in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if p}:
                out.append(f"{node.lineno}: {getattr(node, 'name', 'a lambda')} takes a self outside {unit}'s methods")
        elif isinstance(node, ast.Name) and node.id == "self" and not isinstance(node.ctx, ast.Load):
            out.append(f"{node.lineno}: binds the name self")
        elif isinstance(node, ast.Attribute) and node.attr in REFS:
            base = node.value
            own = isinstance(base, ast.Name) and (base.id == "self" or (node.attr == "studio" and init.get(id(node)) == base.id))
            own |= node.attr == "studio" and isinstance(base, ast.Attribute) and base.attr == "view" and (
                isinstance(base.value, ast.Name) and base.value.id == "self")
            own |= node.attr == "view" and isinstance(base, ast.Attribute) and base.attr == "window"  # arcade's Window.view
            if not own:
                out.append(f"{node.lineno}: {ast.unparse(node)} (not the unit's own self.{node.attr})")
    return out


@functools.cache  # (as _tree: the 15 plants of a unit check the same unplanted source)
def _reach_findings_as_written(source: str, unit: str) -> list[str]:
    return _reach_findings(_tree(source), unit)


@pytest.mark.fast
@pytest.mark.parametrize("module", sorted(UNITS))
def test_only_the_unit_s_own_self_reaches_its_editor(module: str) -> None:
    assert _reach_findings(ast.parse((ROOT / module).read_text(encoding="utf-8")), UNITS[module][0]) == []


# plants, each alone, that must fail the reach rule in every unit module: "end" = at module level, "class" = in the
# class body, "init" / "method" = at the top of __init__ / of the unit's first other method. PARAM = __init__'s editor
# parameter (``view`` or ``studio``).
_PLANTS = {
    "module helper": ("end", "def _zoom_of(unit):\n    return unit.studio.zoom\n"),
    "module helper with a renamed param": ("end", "def _zoom_of(self):\n    return self.studio.zoom\n"),
    "module helper named for __init__'s param": ("end", "def _zoom_of(PARAM):\n    return PARAM.studio.zoom\n"),
    "class property": ("class", "    zoom = property(lambda self: self.studio.zoom)\n"),
    "class property, other param": ("class", "    zoom = property(lambda unit: unit.studio.zoom)\n"),
    "nested helper": ("method", "        def _of(editor):\n            return editor.studio.zoom\n"),
    "nested helper with a renamed param": ("method", "        def _of(self):\n            return self.studio.zoom\n"),
    "nested helper named for __init__'s param": ("method", "        def _of(PARAM):\n            return PARAM.studio.zoom\n"),
    "nested helper in __init__ shadowing its param": ("init", "        def _of(PARAM):\n            return PARAM.studio.zoom\n"),
    "lambda": ("method", "        _of = (lambda unit: unit.studio.zoom)\n"),
    "alias": ("method", "        me = self\n        me.studio.zoom\n"),
    "walrus": ("method", "        (me := self).studio.zoom\n"),
    "self rebound": ("method", "        self = self.studio\n"),
    "decorated method": ("class", "    @functools.cached_property\n    def zoom_now(self):\n        return self.studio.zoom\n"),
    "class constant": ("class", "    ZOOM = 2\n"),
}


# (every way of reaching the editor is planted in the first unit in the fast lane; in the others it runs in CI's shards)
_FIRST_FAST = [pytest.param(m, marks=pytest.mark.fast if i == 0 else pytest.mark.integration) for i, m in enumerate(sorted(UNITS))]


@pytest.mark.parametrize("plant", sorted(_PLANTS))
@pytest.mark.parametrize("module", _FIRST_FAST)
def test_the_reach_rule_sees_every_other_way_to_the_editor(module: str, plant: str) -> None:
    where, code = _PLANTS[plant]
    source = (ROOT / module).read_text(encoding="utf-8")
    name = UNITS[module][0]
    cls = _class(module, name)
    init = next(m for m in cls.body if isinstance(m, ast.FunctionDef) and m.name == "__init__")
    method = next(m for m in cls.body if isinstance(m, ast.FunctionDef) and m.name != "__init__")
    at = {"end": None, "class": cls.body[0], "init": init.body[0], "method": method.body[0]}[where]
    lines = source.splitlines(keepends=True)
    code = code.replace("PARAM", init.args.args[1].arg)
    first = None if at is None else min([at.lineno] + [d.lineno for d in getattr(at, "decorator_list", [])]) - 1
    planted = source + "\n\n" + code if first is None else "".join(lines[:first] + [code] + lines[first:])
    assert _reach_findings_as_written(source, name) == [] and planted != source
    assert _reach_findings(ast.parse(planted), name), f"{plant} in {module} reaches the editor unseen"


@pytest.mark.fast
def test_the_window_s_own_view_is_not_the_editor() -> None:
    """T3d #1: ``window.view`` is arcade's current view. Anything read past it that names an editor is still found."""
    unit = "class U:\n    def draw(self):\n        return {}\n"
    assert _reach_findings(ast.parse(unit.format("self.studio.window.view")), "U") == []
    for past in ("self.studio.window.view.studio", "self.studio.hd2d.view", "window.view", "self.studio.window.studio"):
        assert _reach_findings(ast.parse(unit.format(past)), "U"), past


def _held_as() -> dict[str, str]:
    """unit module -> the attribute its editor holds the unit in (``self.brush = TerrainBrush(self)``)."""
    out = {}
    for module, (name, (parent_path, parent_name), _pinned) in UNITS.items():
        if name == "SearchList":  # (held as the units that are such lists: ItemForms and QuestForms, each checked as itself)
            continue
        found = {t.attr for n in ast.walk(_class(parent_path, parent_name)) if isinstance(n, ast.Assign)
                 and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) and n.value.func.id == name
                 for t in n.targets if isinstance(t, ast.Attribute)}
        assert len(found) == 1, f"{parent_name} holds one {name}: {found}"
        out[module] = found.pop()
    return out


@functools.cache  # (as _tree)
def _private_reads(source: str) -> list[tuple[int, str, str]]:
    """(line, text, attribute it is read through) of every ``<...>.attr._x`` in ``source``."""
    return [(n.lineno, ast.unparse(n), n.value.attr) for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Attribute)
            and n.attr.startswith("_") and not n.attr.startswith("__") and isinstance(n.value, ast.Attribute)]


def _private_reaches(sources: dict[str, str], held: dict[str, str]) -> list[str]:
    out = []
    for path, source in sources.items():
        attrs = {attr for module, attr in held.items() if module != path}
        out += [f"{path}:{line}: {text}" for line, text, through in _private_reads(source) if through in attrs]
    return out


def _studio_sources() -> dict[str, str]:
    return {p.relative_to(ROOT).as_posix(): p.read_text(encoding="utf-8") for p in sorted((ROOT / "engine").glob("studio*.py"))}


@pytest.mark.fast
def test_the_editors_use_only_a_unit_s_public_members() -> None:
    found = _private_reaches(_studio_sources(), _held_as())
    assert found == [], f"a unit's _ members used from outside it (make the member public, or keep the work in the unit): {found}"


@pytest.mark.fast
@pytest.mark.parametrize(("path", "line"), [
    ("engine/studio_hd2d.py", "self.brush._steps_left()"),  # Hd2dView into its brush (REVIEW_981 P3-1)
    ("engine/studio_hd2d.py", "self.library._assets = None"),
    ("engine/studio.py", "self.lighting._lit()"),  # Studio into its lighting editor (REVIEW_982 L3)
    ("engine/studio.py", "self.routes._route_points()"),
    ("engine/studio.py", "self.hd2d.brush._redraw.clear()"),  # Studio into the view's brush
])
def test_the_private_rule_sees_an_editor_reaching_into_a_unit(path: str, line: str) -> None:
    sources = _studio_sources()
    sources[path] += f"\n\ndef _planted(self):\n    {line}\n"
    assert _private_reaches(sources, _held_as())


@pytest.mark.fast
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
