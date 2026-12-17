"""Ratchet: how loosely the code talks to ``GameWindow``.

Two exact baselines that may only fall (lower the constant in the PR that lowers the count):

* ``window`` parameters annotated ``Any`` or not annotated at all;
* string-named window accesses: ``getattr/hasattr/setattr(window, "<literal>")``.

Measured by AST over engine/, mesh_cli/, mesh_net/, tooling/ and the root entry scripts, with the same
rules as the TD3 audit (window names: window, win, game_window, gw; ``x.window`` / ``x._window`` /
``x.game_window`` attributes count as window objects for the string accesses).
"""

from __future__ import annotations

import ast
import functools
import re
from pathlib import Path
from typing import Any

import pytest

pytestmark = [pytest.mark.integration]  # (an AST scan of ~1,100 files: ~5 s, kept out of the fast tier's budget)

ROOT = Path(__file__).resolve().parents[1]
BASELINE_LOOSE_WINDOW_PARAMS = 835  # window params annotated Any or unannotated, at TD3-T2b-1; lower only
BASELINE_STRING_WINDOW_ACCESSES = 1886  # getattr/hasattr/setattr(window, "<literal>") sites; lower only

_WINDOW_NAMES = {"window", "win", "game_window", "gw"}
_PARAM_NAMES = {"window", "win", "game_window"}
_WINDOW_ATTRS = {"window", "_window", "game_window"}
_ACCESSORS = {"getattr", "hasattr", "setattr"}
_PAUSED_WRITERS = {"engine/window_pause.py", "engine/game.py"}  # (the setter; the window's own default)


def _files() -> list[Path]:
    out: list[Path] = []
    for top in ("engine", "mesh_cli", "mesh_net", "tooling"):
        out.extend(p for p in (ROOT / top).rglob("*.py") if "__pycache__" not in p.parts)
    out.extend(p for p in (ROOT / n for n in ("main.py", "web_main.py", "mesh_cli.py")) if p.exists())
    return sorted(out)


@functools.cache
def _trees() -> tuple[tuple[str, ast.AST], ...]:
    out = []
    for path in _files():
        try:
            out.append((path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8-sig"))))
        except SyntaxError:
            continue
    return tuple(out)


def _is_window(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in _WINDOW_NAMES
    return isinstance(node, ast.Attribute) and node.attr in _WINDOW_ATTRS


@functools.cache
def measure() -> tuple[list[str], list[str]]:
    """Return (loose window parameters, string-named accesses) as ``file:line`` lists."""
    loose: list[str] = []
    named: list[str] = []
    for rel, tree in _trees():
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for a in node.args.args + node.args.kwonlyargs:
                    if a.arg in _PARAM_NAMES and (
                        a.annotation is None or "Any" in re.findall(r"\w+", ast.unparse(a.annotation))
                    ):
                        loose.append(f"{rel}:{node.lineno}")
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in _ACCESSORS
                and len(node.args) > 1
                and _is_window(node.args[0])
                and isinstance(node.args[1], ast.Constant)
            ):
                named.append(f"{rel}:{node.lineno}")
    return loose, named


def paused_writes() -> list[str]:
    """``x.paused = ...`` / ``setattr(x, "paused", ...)`` sites (``file:line``) outside the one setter."""
    out: list[str] = []
    for rel, tree in _trees():
        if rel in _PAUSED_WRITERS:
            continue
        window_mixin = rel.startswith(("engine/game_parts/", "engine/game_runtime/"))  # (`self` is the window there)
        for node in ast.walk(tree):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(
                node, (ast.AugAssign, ast.AnnAssign)
            ) else []
            assigned = any(
                isinstance(t, ast.Attribute)
                and t.attr == "paused"
                and (_is_window(t.value) or (window_mixin and isinstance(t.value, ast.Name) and t.value.id == "self"))
                for t in targets
            )
            via_setattr = (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "setattr"
                and len(node.args) > 1
                and _is_window(node.args[0])
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value == "paused"
            )
            if assigned or via_setattr:
                out.append(f"{rel}:{node.lineno}")
    return out


def test_window_paused_has_one_writer() -> None:
    """Every pause/resume goes through engine.window_pause.set_paused (GameWindow.__init__ declares the default)."""
    assert paused_writes() == [], "write window.paused with engine.window_pause.set_paused(window, paused, reason)"


def test_window_access_baselines_only_fall() -> None:
    loose, named = measure()
    assert len(loose) <= BASELINE_LOOSE_WINDOW_PARAMS, (
        f"{len(loose)} `window` params are Any/unannotated (baseline {BASELINE_LOOSE_WINDOW_PARAMS}); "
        "annotate the new parameter with a real type"
    )
    assert len(named) <= BASELINE_STRING_WINDOW_ACCESSES, (
        f"{len(named)} string-named window accesses (baseline {BASELINE_STRING_WINDOW_ACCESSES}); "
        "use a declared attribute instead of getattr(window, 'x')"
    )
    # A fall must lower the baseline in the same PR, so the baselines stay exact.
    assert len(loose) == BASELINE_LOOSE_WINDOW_PARAMS, "lower BASELINE_LOOSE_WINDOW_PARAMS to " + str(len(loose))
    assert len(named) == BASELINE_STRING_WINDOW_ACCESSES, "lower BASELINE_STRING_WINDOW_ACCESSES to " + str(len(named))


def test_set_paused_sets_a_bool_and_ignores_the_reason() -> None:
    from types import SimpleNamespace

    from engine.window_pause import set_paused

    window: Any = SimpleNamespace(paused=False)
    set_paused(window, True, "a")
    assert window.paused is True
    set_paused(window, False, "b")
    assert window.paused is False
    assert window.pause_reason == "b"
