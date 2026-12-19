"""C-14 (TD0 M19): GameWindow and SceneController get most of their methods bound on at import time from their parts
(``bind_*_methods``: ``cls.name = function``); mypy sees only the ``if TYPE_CHECKING:`` stubs in the class body. A
parameter added to a bound function and not to its stub went unseen: mypy checked every caller against the old one.
Each stub's parameters (names, kinds, defaults; read from the source with ast) must be the bound function's, ``self``
left out. Annotations aren't compared: a stub may say more than its function (``Sprite`` for ``Any``)."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
FACADES = [  # (source of the class and its stubs, module whose import binds the parts, class, at least this many stubs)
    ("engine/game.py", "engine.game", "GameWindow", 100),
    ("engine/scene_controller_core.py", "engine.scene_controller", "SceneController", 40),
]
_NONE = "<no default>"


def _stub_shape(fn: ast.FunctionDef) -> list[tuple[str, str, str]]:
    a = fn.args
    positional = a.posonlyargs + a.args
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(a.defaults)) + list(a.defaults)
    out: list[tuple[str, str, ast.expr | None]] = [
        (arg.arg, "POSITIONAL_ONLY" if i < len(a.posonlyargs) else "POSITIONAL_OR_KEYWORD", d)
        for i, (arg, d) in enumerate(zip(positional, defaults))]
    if a.vararg:
        out.append((a.vararg.arg, "VAR_POSITIONAL", None))
    out += [(arg.arg, "KEYWORD_ONLY", d) for arg, d in zip(a.kwonlyargs, a.kw_defaults)]
    if a.kwarg:
        out.append((a.kwarg.arg, "VAR_KEYWORD", None))
    return [(name, kind, _NONE if d is None else repr(ast.literal_eval(d))) for name, kind, d in out[1:]]


def _bound_shape(fn: Any) -> list[tuple[str, str, str]]:
    params = list(inspect.signature(fn).parameters.values())[1:]
    return [(p.name, p.kind.name, _NONE if p.default is p.empty else repr(p.default)) for p in params]


def _stubs(source: str, class_name: str) -> list[ast.FunctionDef]:
    tree = ast.parse((ROOT / source).read_text(encoding="utf-8"))
    cls = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and n.name == class_name)
    return [fn for block in cls.body if isinstance(block, ast.If) and isinstance(block.test, ast.Name)
            and block.test.id == "TYPE_CHECKING" for fn in block.body if isinstance(fn, ast.FunctionDef)]


def _drift(source: str, module: str, class_name: str) -> tuple[int, list[str]]:
    cls = getattr(__import__(module, fromlist=[class_name]), class_name)
    stubs, problems = _stubs(source, class_name), []
    for stub in stubs:
        bound = inspect.getattr_static(cls, stub.name, None)
        if any(isinstance(d, ast.Name) and d.id == "property" for d in stub.decorator_list):
            if not isinstance(bound, property):
                problems.append(f"{class_name}.{stub.name}: a property stub, but bound as {type(bound).__name__}")
        elif not inspect.isfunction(bound):
            problems.append(f"{class_name}.{stub.name}: a method stub, but bound as {type(bound).__name__}")
        elif _stub_shape(stub) != _bound_shape(bound):
            problems.append(f"{class_name}.{stub.name}: stub {_stub_shape(stub)} != "
                            f"{bound.__module__}.{bound.__qualname__} {_bound_shape(bound)}")
    return len(stubs), problems


@pytest.mark.parametrize(("source", "module", "class_name", "at_least"), FACADES, ids=[f[2] for f in FACADES])
def test_each_facade_stub_has_its_bound_functions_parameters(source: str, module: str, class_name: str,
                                                              at_least: int) -> None:
    count, problems = _drift(source, module, class_name)
    assert count >= at_least, f"found only {count} TYPE_CHECKING stubs in {class_name}: is the parser still right?"
    assert problems == [], "fix the stub to match the function bound on (or the function):\n" + "\n".join(problems)


def test_a_parameter_added_to_the_bound_function_only_is_caught() -> None:
    stub = ast.parse("def f(self, a: int, *, b: str = 'x') -> None: ...").body[0]
    assert isinstance(stub, ast.FunctionDef)

    def same(self: Any, a: int, *, b: str = "x") -> None: ...
    def added(self: Any, a: int, *, b: str = "x", c: int = 0) -> None: ...
    def default_changed(self: Any, a: int, *, b: str = "y") -> None: ...

    assert _stub_shape(stub) == _bound_shape(same)
    assert _stub_shape(stub) != _bound_shape(added)
    assert _stub_shape(stub) != _bound_shape(default_changed)
