"""TD3-T3d (owner Q3, "Pinned reference"): each unit split out of Studio keeps a typed reference to the editor it is
part of (``self.studio`` / ``self.view``), and this test pins exactly which of that editor's members it uses.

A set may only shrink. A unit that reaches a new member fails here: give it what it needs another way, or move the
state into the unit. A unit that stops using a member must drop it from its set, so the set stays what it uses. The
reference is only ever used as ``self.<parent>.<member>``: passing it on, aliasing it or ``getattr`` on it would hide
what the unit uses, and fails. A unit imports neither ``engine.studio`` nor ``engine.studio_hd2d`` at runtime (the
typed reference is a TYPE_CHECKING import), so it adds no import cycle.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
PARENT_MODULES = {"engine.studio", "engine.studio_hd2d"}

# unit module -> (the attribute holding its parent, the parent's members it uses). One assignment per unit.
UNITS: dict[str, tuple[str, frozenset[str]]] = {}

# T3d PR-5 (U4): the patrol-route editor (engine.studio_routes.RouteEditor), owned by the Studio as `routes`.
UNITS["engine/studio_routes.py"] = ("studio", frozenset({
    "_apply_camera", "_button", "_edit", "_entity", "_flush_fields", "_label", "_rebuild", "_say", "_text",
    "_to_world", "panel", "place_prefab", "project", "tool", "window", "zoom",
}))


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _is_ref(node: ast.AST, parent: str) -> bool:
    """``self.<parent>``."""
    return (isinstance(node, ast.Attribute) and node.attr == parent and isinstance(node.value, ast.Name)
            and node.value.id == "self")


def _stores_the_reference(node: ast.AST, up: dict[ast.AST, ast.AST], parent: str) -> bool:
    """``self.<parent> = <parent>`` (the constructor keeping it): the one use of the reference that isn't a member."""
    owner = up.get(node)
    return (isinstance(owner, ast.Assign) and len(owner.targets) == 1 and _is_ref(owner.targets[0], parent)
            and isinstance(owner.value, ast.Name) and owner.value.id == parent)


def scan(source: str, parent: str) -> tuple[set[str], list[str]]:
    """The parent's members a unit uses, and the uses that hide which (``line N: ...``)."""
    tree = ast.parse(source)
    up = _parents(tree)
    used: set[str] = set()
    hidden: list[str] = []
    for node in ast.walk(tree):
        if _is_ref(node, parent):
            owner = up.get(node)
            if isinstance(owner, ast.Attribute) and owner.value is node:
                used.add(owner.attr)
            elif not (isinstance(owner, ast.Assign) and node in owner.targets):
                hidden.append(f"line {node.lineno}: self.{parent} used whole ({ast.unparse(owner or node)})")
        elif (isinstance(node, ast.Name) and node.id == parent and isinstance(node.ctx, ast.Load)
              and not _stores_the_reference(node, up, parent)):
            hidden.append(f"line {node.lineno}: `{parent}` used other than kept as self.{parent}")
    return used, sorted(hidden, key=lambda h: int(h.split()[1].rstrip(":")))


def runtime_parent_imports(source: str) -> list[str]:
    """Imports of Studio's modules outside ``if TYPE_CHECKING:``."""
    tree = ast.parse(source)
    typing_only = {id(n) for node in ast.walk(tree) if isinstance(node, ast.If) and ast.unparse(node.test) in (
        "TYPE_CHECKING", "typing.TYPE_CHECKING") for stmt in node.body for n in ast.walk(stmt)}
    found = []
    for node in ast.walk(tree):
        if id(node) in typing_only:
            continue
        if isinstance(node, ast.Import):
            found += [f"line {node.lineno}: import {a.name}" for a in node.names if a.name in PARENT_MODULES]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module is not None:
            names = {f"{node.module}.{a.name}" for a in node.names} | {node.module}
            if names & PARENT_MODULES:
                found.append(f"line {node.lineno}: from {node.module} import ...")
    return sorted(found, key=lambda f: int(f.split()[1].rstrip(":")))


@pytest.mark.parametrize("rel", sorted(UNITS))
def test_a_unit_uses_only_its_pinned_parent_members(rel: str) -> None:
    parent, pinned = UNITS[rel]
    used, hidden = scan((ROOT / rel).read_text(encoding="utf-8"), parent)
    assert not hidden, f"{rel} hides which of self.{parent}'s members it uses: {hidden}"
    assert not used - pinned, (
        f"{rel} reaches new members of self.{parent}: {sorted(used - pinned)}. A unit's dependencies may only shrink "
        "(owner Q3): pass it what it needs another way, or move the state into the unit.")
    assert not pinned - used, (
        f"{rel} no longer uses self.{parent}.{sorted(pinned - used)}: drop them from its set in UNITS (shrink-only).")


@pytest.mark.parametrize("rel", sorted(UNITS))
def test_a_unit_does_not_import_studio_at_runtime(rel: str) -> None:
    found = runtime_parent_imports((ROOT / rel).read_text(encoding="utf-8"))
    assert not found, f"{rel} imports Studio's modules at runtime (TYPE_CHECKING only, or it closes a cycle): {found}"


def test_the_scan_sees_hidden_and_new_uses() -> None:
    """The scan itself: a member, the reference used whole, the constructor's argument used directly."""
    source = ("class U:\n    def __init__(self, studio):\n        self.studio = studio\n        studio.zoom\n"
              "    def f(self):\n        self.studio._say('x')\n        g = self.studio\n        getattr(self.studio, 'y')\n")
    used, hidden = scan(source, "studio")
    assert used == {"_say"}
    assert [h.split(":")[0] for h in hidden] == ["line 4", "line 7", "line 8"]
    imports = ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from engine.studio import Studio\n"
               "import engine.studio_hd2d\nfrom engine import studio\n")
    assert runtime_parent_imports(imports) == ["line 4: import engine.studio_hd2d", "line 5: from engine import ..."]
