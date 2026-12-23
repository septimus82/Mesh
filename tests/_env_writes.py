"""The one scan for tests that write the process environment for good (TD4 H4): test_no_bare_environ_writes_policy asks it
about every variable, test_gpu_fixture_env_isolation about two that no test may write raw at all."""

from __future__ import annotations

import ast
import re
import unicodedata
from collections.abc import Callable, Collection

# The methods of os.environ that only read it; any other counts as a write.
_READS = {"get", "copy", "items", "keys", "values"}
_CALLS = ("putenv", "unsetenv")
# Uses of os.environ that neither write it nor give it another name: a reading method, or the mapping handed whole to
# ``dict(``, ``patch.dict(``, ``**`` or ``in`` with no "." or "[" after it (over blanks, comments and brackets).
_HARMLESS = re.compile(r"\w+\.environ\.(?:get|copy|items)\b"
                       r"|(?:\bdict\(|\*\*|\bin )\w+\.environ\b(?!(?:[\s\\)]|#[^\n]*\n)*[.\[])")
_WORDS = re.compile(r"environb?\b|putenv|unsetenv")


def may_write_env(source: str) -> bool:
    """Whether ``source`` can hold what ``raw_env_writes`` finds, so it must be parsed: whether it names ``environ`` or
    ``putenv``/``unsetenv`` outside the plainly harmless uses (parsing all 285 files that name them took 2 s of the fast
    tier). NFKC, as the parser reads identifiers. A new form in the finder that needs none of these words needs this
    widened too."""
    source = unicodedata.normalize("NFKC", source)
    if not any(word in source for word in ("environ", "putenv", "unsetenv")):
        return False
    return bool(_WORDS.search(_HARMLESS.sub("", source)))


def raw_env_writes(source: str, names: Collection[str] | None = None, *, scoped: bool = True) -> list[int]:
    """Lines that write straight into the process environment (any variable, or only ``names``): an ``os.environ`` item
    stored or deleted (also in a tuple, a ``for`` or ``with ... as``), ``|=``, any method that doesn't only read, and
    ``os.putenv`` / ``os.unsetenv``. Seen through the usual disguises: ``import os as o``, ``from os import environ``,
    ``env = os.environ`` (annotated, in a tuple or with ``:=`` too), and, with ``names``, the name held in a module
    constant. ``scoped=False`` leaves out writes ``patch.dict(os.environ)`` certainly undoes (``_undone``).

    Not seen: ``os.environ`` reached through an attribute (``self.env = os.environ``), a parameter or its default,
    ``from os import *``, ``getattr`` or ``exec``; with ``names``, a name that only reaches the write through other data (a
    dict built elsewhere and passed to ``update``, a loop variable), as in ``tests/conftest.py::_private_recent_projects``,
    the suite's own session default, which takes back exactly what it set."""
    nodes = list(ast.walk(ast.parse(source)))
    constants: set[str] = set()  # NAME = "MESH_..." (also from a tuple assignment)
    os_names, environ_names, direct = {"os"}, set(), set()
    bound: list[tuple[str, ast.expr]] = []  # every ``name = value``
    for node in nodes:
        if isinstance(node, ast.Import):
            os_names |= {a.asname or a.name for a in node.names if a.name == "os"}
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            environ_names |= {a.asname or a.name for a in node.names if a.name in ("environ", "environb")}
            direct |= {a.asname or a.name for a in node.names if a.name in _CALLS}
        elif isinstance(node, ast.Assign | ast.AnnAssign | ast.NamedExpr) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                pairs = (zip(target.elts, node.value.elts) if isinstance(target, ast.Tuple | ast.List)
                         and isinstance(node.value, ast.Tuple | ast.List) else [(target, node.value)])
                bound += [(name.id, value) for name, value in pairs if isinstance(name, ast.Name)]
    if names is not None:
        constants = {name for name, value in bound if isinstance(value, ast.Constant) and value.value in names}

    def is_os(node: ast.AST) -> bool:
        return isinstance(node, ast.Name) and node.id in os_names

    def is_environ(node: ast.AST) -> bool:
        if isinstance(node, ast.NamedExpr):  # ((e := os.environ)["A"]: used where it is named)
            return is_environ(node.value)
        return (isinstance(node, ast.Attribute) and node.attr in ("environ", "environb") and is_os(node.value)) or (
            isinstance(node, ast.Name) and node.id in environ_names)

    environ_names |= {name for name, value in bound if is_environ(value)}  # (env = os.environ: another name for it)

    def named(*given: ast.AST) -> bool:
        return names is None or any((isinstance(n, ast.Constant) and n.value in names)
                                    or (isinstance(n, ast.Name) and n.id in constants)
                                    or (isinstance(n, ast.keyword) and n.arg in names)
                                    for part in given for n in ast.walk(part))

    undone = set() if scoped else _undone(nodes, is_environ)
    lines = set()
    for node in nodes:
        if isinstance(node, ast.Subscript):
            found = isinstance(node.ctx, ast.Store | ast.Del) and is_environ(node.value) and named(node.slice)
        elif isinstance(node, ast.AugAssign):
            found = is_environ(node.target) and named(node.value)
        elif isinstance(node, ast.Call) and named(*node.args, *node.keywords):
            func = node.func
            if (isinstance(func, ast.Name) and func.id in direct) or (
                    isinstance(func, ast.Attribute) and is_os(func.value) and func.attr in _CALLS):
                lines.add(node.lineno)  # (patch.dict puts os.environ back, and never sees these)
                continue
            found = isinstance(func, ast.Attribute) and is_environ(func.value) and func.attr not in _READS
        else:
            continue
        if found and id(node) not in undone:
            lines.add(node.lineno)
    return sorted(lines)


_LATER = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, ast.GeneratorExp)


def _own(body: Collection[ast.AST]) -> list[ast.AST]:
    """The nodes that run where ``body`` does: not those of a function, class or generator made in it, which may run later."""
    out, stack = [], [node for node in body if not isinstance(node, _LATER)]
    while stack:
        node = stack.pop()
        out.append(node)
        stack += [child for child in ast.iter_child_nodes(node) if not isinstance(child, _LATER)]
    return out


def _undone(nodes: list[ast.AST], is_environ: Callable[[ast.AST], bool]) -> set[int]:
    """The nodes (by id) whose writes ``patch.dict(os.environ)`` certainly puts back: the body of its ``with``, of a plain
    function it decorates, of the ``test*`` methods of a class it decorates (it wraps no others), and of a TestCase whose
    ``setUp`` starts it: what follows the start, the ``test*`` methods and ``tearDown``. Not noticed: the patch ended early
    by ``patch.stopall()``, ``doCleanups()`` or another name for it, a ``setUp`` replaced in a subclass or after the class,
    and a generator left open inside the ``with``."""

    def patches(node: ast.AST | None) -> bool:
        return isinstance(node, ast.Call) and ast.unparse(node.func) in (
            "patch.dict", "mock.patch.dict", "unittest.mock.patch.dict") and bool(node.args) and (
            is_environ(node.args[0]) or (isinstance(node.args[0], ast.Constant) and node.args[0].value == "os.environ"))

    def plain(function: ast.AST) -> bool:
        """An ordinary function: a generator's body (a fixture that yields) runs after the decorator has put back."""
        return isinstance(function, ast.FunctionDef) and not any(
            isinstance(n, ast.Yield | ast.YieldFrom) for n in _own(function.body))

    def after_start(cls: ast.ClassDef) -> list[ast.stmt] | None:
        """What follows ``held.start()`` in a TestCase's one ``setUp`` (pytest never calls a plain class's), for a
        ``held = patch.dict(os.environ)`` that ``addCleanup`` stops; None otherwise. Only statements of ``setUp`` itself
        count (one in an ``if`` may not run), and ``held`` must be bound once and stopped by nothing else in the class."""
        setups = [m for m in cls.body if isinstance(m, ast.FunctionDef) and m.name == "setUp"]
        case = any(ast.unparse(base).endswith("TestCase") for base in cls.bases)
        if not case or len(setups) != 1 or any(isinstance(n, ast.Return) for n in _own(setups[0].body)):
            return None
        setup = setups[0]
        inside = list(ast.walk(cls))
        for made in setup.body:
            if not (isinstance(made, ast.Assign) and len(made.targets) == 1 and patches(made.value)):
                continue
            held = ast.unparse(made.targets[0])
            text = [ast.unparse(statement) for statement in setup.body]
            once = sum(isinstance(getattr(n, "ctx", None), ast.Store) and ast.unparse(n) == held for n in inside) == 1
            stopped = any(isinstance(n, ast.Call) and ast.unparse(n.func) == f"{held}.stop" for n in inside)
            if once and not stopped and f"{held}.start()" in text and f"self.addCleanup({held}.stop)" in text:
                return setup.body[text.index(f"{held}.start()") + 1:]
        return None

    out: set[int] = set()
    for node in nodes:
        bodies: list[list[ast.stmt]] = []
        if isinstance(node, ast.With) and any(patches(item.context_expr) for item in node.items):
            bodies = [node.body]
        elif isinstance(node, ast.FunctionDef) and plain(node) and any(patches(d) for d in node.decorator_list):
            bodies = [node.body]
        elif isinstance(node, ast.ClassDef):
            rest = after_start(node)
            if rest is not None or any(patches(d) for d in node.decorator_list):
                bodies = [m.body for m in node.body if plain(m) and (
                    m.name.startswith("test") or (rest is not None and m.name == "tearDown"))] + [rest or []]
        out |= {id(n) for body in bodies for n in _own(body)}
    return out
