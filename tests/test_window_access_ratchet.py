"""Ratchet: how loosely the code talks to ``GameWindow``.

Two exact baselines that may only fall (lower the constant in the PR that lowers the count):

* ``window`` parameters annotated ``Any`` or ``object``, or not annotated at all;
* string-named window accesses: ``getattr/hasattr/setattr(window, "<literal>")``, also spelled ``builtins.getattr(...)``.

Measured by AST over the git-tracked files of engine/, mesh_cli/, mesh_net/, tooling/ and the root entry scripts, with the
same rules as the TD3 audit (window names: window, win, game_window, gw; ``x.window`` / ``x._window`` /
``x.game_window`` attributes count as window objects for the string accesses). ``window: object`` and
``builtins.getattr`` are counted so that neither can be used to lower a count without typing anything (#931 P4-2);
the unit tests at the end prove each spelling is counted. Writing ``window.paused`` anywhere but the one setter fails
too, also as a tuple target or through an alias of the window.
"""

from __future__ import annotations

import ast
import functools
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

pytestmark = [pytest.mark.integration]  # (an AST scan of ~1,300 git-tracked files: ~10 s for the first test, ~15 s for the file; kept out of the fast tier)

ROOT = Path(__file__).resolve().parents[1]
# T3b PR3 (one environment clock): loose params 445 -> 443, string accesses 1123 -> 1115
# T3b PR3b (the room's environment in EnvironmentState.room): loose params 443 -> 441, string accesses 1115 -> 1080
# TD4-G2 (the monster debug-battle check moved out of game.py and takes the typed MonsterWindow): loose params 441 -> 440
# TD4-L-c1 (the editor overlays and the debug palette install on the window): string accesses 1080 -> 1078
# TD4-X-a E (dead LightManager._draw_hard_shadows): string accesses 1078 -> 1076
# TD4-X-a G (dead replay_suite._check_expectations_against_window): loose params 440 -> 439
# TD4-X-a after L-c (dead _player_input_blocked and _ui_blocks_input): loose params 439 -> 437, string accesses 1076 -> 1075
# TD4-X-a A (the legacy editor's dead overlays and providers): string accesses 1075 -> 1071
# TD4-X-b (one encounter resolver for the game and the report): string accesses 1071 -> 1070
# TD4-X-b (the monster zones share one base; one additive blend and one battle-labels reader): string accesses 1070 -> 1065
# TD4-X-d (SessionState: the session's window attributes have one owner): loose params 437 -> 436, string accesses 1065 -> 1030
# TD4-Z (one unsaved-edits question for the three menus): string accesses 1030 -> 1028
# Debt package 1 (dead capture_mouse_router_handlers_paint_base): loose params 436 -> 433, string accesses 1028 -> 1026
# After-TD keys PR (the two deprecated mouse modules): loose params 433 -> 431
BASELINE_LOOSE_WINDOW_PARAMS = 431  # loose window params (Any/object/unannotated); T3a PR2: 446 -> 445 (dead Protocol member removed); lower only
BASELINE_STRING_WINDOW_ACCESSES = 1025  # getattr/hasattr/setattr(window, "<literal>") sites; lower only

_WINDOW_NAMES = {"window", "win", "game_window", "gw"}
_PARAM_NAMES = {"window", "win", "game_window"}
_LOOSE_TYPES = {"Any", "object"}
_WINDOW_ATTRS = {"window", "_window", "game_window"}
_ACCESSORS = {"getattr", "hasattr", "setattr"}
_PAUSE_SETTER = "engine/window_pause.py"  # the one writer; GameWindow.__init__'s `self.paused: bool = False` is the default


def _files(root: Path = ROOT) -> list[Path]:
    """The git-tracked .py files of the scanned trees (an untracked scratch file must not move the counts)."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--", "engine", "mesh_cli", "mesh_net", "tooling", "main.py", "web_main.py", "mesh_cli.py"],
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout
    return sorted(root / name for name in listed.split("\0") if name.endswith(".py") and (root / name).exists())


@functools.cache
def _trees() -> tuple[tuple[str, ast.AST], ...]:
    out = []
    for path in _files():
        try:
            out.append((path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8-sig"))))
        except SyntaxError:
            continue
    return tuple(out)


@pytest.fixture(scope="module", autouse=True)
def _parsed_sources_end_with_the_module() -> Iterator[None]:
    yield
    _trees.cache_clear()  # (3.5 million objects, which every garbage collection after this file would walk)


def _is_window(node: ast.AST, aliases: frozenset[str] = frozenset()) -> bool:
    if isinstance(node, ast.Name):
        return node.id in _WINDOW_NAMES or node.id in aliases
    return isinstance(node, ast.Attribute) and node.attr in _WINDOW_ATTRS


def _accessor(call: ast.Call) -> str | None:
    """``getattr`` for ``getattr(...)`` and ``builtins.getattr(...)`` (also hasattr/setattr), else None."""
    f = call.func
    if isinstance(f, ast.Name) and f.id in _ACCESSORS:
        return f.id
    if isinstance(f, ast.Attribute) and f.attr in _ACCESSORS and isinstance(f.value, ast.Name) and f.value.id == "builtins":
        return f.attr
    return None


def _measure_tree(rel: str, tree: ast.AST, loose: list[str], named: list[str]) -> None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for a in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
                if a.arg in _PARAM_NAMES and (
                    a.annotation is None or _LOOSE_TYPES & set(re.findall(r"\w+", ast.unparse(a.annotation)))
                ):
                    loose.append(f"{rel}:{node.lineno}")
        elif (
            isinstance(node, ast.Call)
            and _accessor(node) is not None
            and len(node.args) > 1
            and _is_window(node.args[0])
            and isinstance(node.args[1], ast.Constant)
        ):
            named.append(f"{rel}:{node.lineno}")


@functools.cache
def measure() -> tuple[list[str], list[str]]:
    """Return (loose window parameters, string-named accesses) as ``file:line`` lists."""
    loose: list[str] = []
    named: list[str] = []
    for rel, tree in _trees():
        _measure_tree(rel, tree, loose, named)
    return loose, named


def _flatten(target: ast.AST) -> list[ast.AST]:
    if isinstance(target, (ast.Tuple, ast.List)):
        return [leaf for elt in target.elts for leaf in _flatten(elt)]
    if isinstance(target, ast.Starred):
        return _flatten(target.value)
    return [target]


def _paused_writes_in(rel: str, tree: ast.AST) -> list[str]:
    """``x.paused = ...`` (also as a tuple target, or ``x`` an alias of the window) and ``setattr(x, "paused", ...)``."""
    if rel == _PAUSE_SETTER:
        return []
    out: list[str] = []
    window_mixin = rel.startswith(("engine/game_parts/", "engine/game_runtime/"))  # (`self` is the window there)
    names: set[str] = set()  # `w = window`, `w: Any = window`, `(w := window)`, `for w in (window,)`: names bound to it
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_window(node.value):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None and _is_window(node.value):
            if isinstance(node.target, ast.Name):
                names.add(node.target.id)
        elif isinstance(node, ast.For) and isinstance(node.target, ast.Name) and (
            isinstance(node.iter, (ast.Tuple, ast.List)) and any(_is_window(e) for e in node.iter.elts)
        ):
            names.add(node.target.id)
    aliases = frozenset(names)
    game_init: ast.AST | None = None
    if rel == "engine/game.py":  # the one other writer: GameWindow.__init__'s default, `self.paused: bool = False`
        for cls in ast.walk(tree):
            if isinstance(cls, ast.ClassDef) and cls.name == "GameWindow":
                game_init = next(
                    (f for f in cls.body if isinstance(f, ast.FunctionDef) and f.name == "__init__"), None
                )
    default_ok = 1
    for node in ast.walk(tree):
        targets: list[ast.AST] = []
        if isinstance(node, ast.Assign):
            targets = [leaf for t in node.targets for leaf in _flatten(t)]
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = _flatten(node.target)
        assigned = any(
            isinstance(t, ast.Attribute)
            and t.attr == "paused"
            and (
                _is_window(t.value, aliases)
                or (window_mixin and isinstance(t.value, ast.Name) and t.value.id == "self")
                or (rel == "engine/game.py" and isinstance(t.value, ast.Name) and t.value.id == "self")
            )
            for t in targets
        )
        if (
            assigned
            and game_init is not None
            and default_ok
            and isinstance(node, ast.AnnAssign)
            and isinstance(node.value, ast.Constant)
            and node.value.value is False
            and any(n is node for n in ast.walk(game_init))
        ):
            default_ok -= 1
            continue
        via_setattr = (
            isinstance(node, ast.Call)
            and _accessor(node) == "setattr"
            and len(node.args) > 1
            and _is_window(node.args[0], aliases)
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == "paused"
        )
        if assigned or via_setattr:
            out.append(f"{rel}:{node.lineno}")
    return out


def paused_writes() -> list[str]:
    """Writes of ``window.paused`` (``file:line``) outside the one setter and ``GameWindow.__init__``'s default."""
    return [site for rel, tree in _trees() for site in _paused_writes_in(rel, tree)]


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


def _counts(source: str) -> tuple[int, int]:
    loose: list[str] = []
    named: list[str] = []
    _measure_tree("x.py", ast.parse(source), loose, named)
    return len(loose), len(named)


@pytest.mark.parametrize(
    "source, loose, named",
    [
        ("def f(window: Any): pass", 1, 0),
        ("def f(window): pass", 1, 0),
        ("def f(window: object): pass", 1, 0),  # (#931 P4-2: `object` is no typing either)
        ("def f(window: 'object'): pass", 1, 0),
        ("def f(window, /): pass", 1, 0),  # (positional-only)
        ("def f(*, window: Any | None = None): pass", 1, 0),
        ("def f(window: EditorWindow): pass", 0, 0),
        ("def f(window: GameWindow): pass", 0, 0),
        ("getattr(window, 'x')", 0, 1),
        ("builtins.getattr(window, 'x')", 0, 1),  # (#931 P4-2)
        ("builtins.hasattr(self.window, 'x')", 0, 1),
        ("builtins.setattr(window, 'x', 1)", 0, 1),
        ("getattr(window, name)", 0, 0),  # (a computed name is not a literal access)
        ("window.x", 0, 0),
    ],
)
def test_the_measure_counts_each_spelling(source: str, loose: int, named: int) -> None:
    assert _counts(source) == (loose, named)


@pytest.mark.parametrize(
    "source, writes",
    [
        ("window.paused = True", 1),
        ("self.window.paused = True", 1),
        ("a, window.paused = 1, True", 1),  # (#931 P4-1: a tuple target)
        ("[a, window.paused] = 1, True", 1),
        ("a, *window.paused = 1, 2", 1),
        ("w = window\nw.paused = False", 1),  # (an alias of the window)
        ("w = self.window\nw.paused = False", 1),
        ("w = self.window\nsetattr(w, 'paused', False)", 1),
        ("builtins.setattr(window, 'paused', True)", 1),
        ("w: Any = window\nw.paused = True", 1),  # (an annotated alias)
        ("(w := window)\nw.paused = True", 1),
        ("for w in (window,):\n    w.paused = True", 1),
        ("for w in [self.window]:\n    setattr(w, 'paused', True)", 1),
        ("window.paused |= True", 1),
        ("setattr(window, 'paused', True)", 1),
        ("w = something_else\nw.paused = False", 0),
        ("window.pause_reason = 'x'", 0),
    ],
)
def test_the_one_writer_check_sees_each_spelling(source: str, writes: int) -> None:
    assert len(_paused_writes_in("engine/x.py", ast.parse(source))) == writes


def test_game_window_may_only_declare_the_default() -> None:
    declared = "class GameWindow:\n    def __init__(self):\n        self.paused: bool = False\n"
    assert _paused_writes_in("engine/game.py", ast.parse(declared)) == []
    second_method = declared + "    def toggle(self):\n        self.paused = True\n"
    assert len(_paused_writes_in("engine/game.py", ast.parse(second_method))) == 1
    second_default = declared.replace("False\n", "False\n        self.paused = True\n")
    assert len(_paused_writes_in("engine/game.py", ast.parse(second_default))) == 1
    assert len(_paused_writes_in("engine/other.py", ast.parse(declared))) == 0  # (not the window's class file: `self`)


def test_the_scan_reads_tracked_files_only(tmp_path: Path) -> None:
    """An untracked .py file under engine/ (a scratch script) changes neither the file list nor the counts.

    Run in a throwaway git repo: the test never writes into the checkout.
    """
    def git(*args: str) -> None:
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=tmp_path, check=True,
                       capture_output=True)

    (tmp_path / "engine").mkdir()
    (tmp_path / "engine" / "tracked.py").write_text("def f(window): return getattr(window, 'x')\n", encoding="utf-8")
    git("init", "-q")
    git("add", "engine/tracked.py")
    (tmp_path / "engine" / "stray.py").write_text("def g(window): return getattr(window, 'y')\n", encoding="utf-8")
    assert [p.name for p in _files(tmp_path)] == ["tracked.py"]
