"""Every ``arcade.<name>`` the engine uses is in the installed arcade.

Unit tests run against a stand-in that still has arcade 2 names, and a catch-all often hides the error in the app, so a
call to a name arcade 3 dropped went unseen: the old editor's key-binding panel, its asset placing, two missing boxes.
Checks names read straight from arcade (``optional_arcade.arcade.x``, ``.key.x``, ``.color.x``, and a local
``arcade = optional_arcade.arcade``). Not checked: methods of arcade's objects, and names asked for with ``getattr``,
which handles a missing one itself.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, Iterator

import pytest

import engine.optional_arcade as optional_arcade

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="checks the real arcade's names")]

ENGINE = Path(__file__).resolve().parents[1] / "engine"


def _dotted(node: ast.AST) -> list[str]:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return [node.id, *reversed(parts)] if isinstance(node, ast.Name) else []


def _names_used(tree: ast.Module) -> Iterator[tuple[int, list[str]]]:
    """(line, name under arcade) for each use, as ``key.SPACE``. A local alias counts in the function that makes it."""
    for scope in (tree, *(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))):
        aliases = {n.targets[0].id for n in ast.walk(scope) if isinstance(n, ast.Assign) and len(n.targets) == 1
                   and isinstance(n.targets[0], ast.Name) and _dotted(n.value)[-2:] == ["optional_arcade", "arcade"]}
        for node in ast.walk(scope):
            parts = _dotted(node)
            if parts[:1] == ["engine"]:
                parts = parts[1:]
            if parts[:2] == ["optional_arcade", "arcade"] and len(parts) > 2:
                yield node.lineno, parts[2:]
            elif len(parts) > 1 and scope is not tree and parts[0] in aliases:
                yield node.lineno, parts[1:]


def _missing(source: str, arcade: Any) -> set[str]:
    out = set()
    for line, (first, *rest) in _names_used(ast.parse(source)):
        if not hasattr(arcade, first):
            out.add(f"{line} arcade.{first}")
        elif first in ("key", "color") and rest and not hasattr(getattr(arcade, first), rest[0]):
            out.add(f"{line} arcade.{first}.{rest[0]}")
    return out


def test_every_arcade_name_the_engine_uses_exists() -> None:
    found = [f"{path.relative_to(ENGINE.parent).as_posix()}:{name}" for path in sorted(ENGINE.rglob("*.py"))
             if "arcade" in (source := path.read_text(encoding="utf-8-sig")) for name in sorted(_missing(source, optional_arcade.arcade))]
    assert not found, "the installed arcade has no such name:\n" + "\n".join(found)


def test_the_check_sees_each_way_a_name_is_used() -> None:
    source = """
def f(k):
    optional_arcade.arcade.draw_rectangle_filled(1)
    engine.optional_arcade.arcade.key.Delete
    arcade = optional_arcade.arcade
    arcade.color.NO_SUCH_COLOUR
    arcade.draw_text; optional_arcade.arcade.key.A; optional_arcade.arcade.color.RED
def g(arcade):
    arcade.not_the_module
"""
    assert _missing(source, optional_arcade.arcade) == {
        "3 arcade.draw_rectangle_filled", "4 arcade.key.Delete", "6 arcade.color.NO_SUCH_COLOUR"}
