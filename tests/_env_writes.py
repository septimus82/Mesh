"""The one scan for tests that write the process environment for good (TD4 H4): test_no_bare_environ_writes_policy asks it
about every variable, test_gpu_fixture_env_isolation about two that no test may write raw at all."""

from __future__ import annotations

import ast
import re
import unicodedata
from collections.abc import Collection

# What changes a mapping (MutableMapping's methods); ``get``, ``copy``, ``items``... only read.
_WRITES = {"pop", "popitem", "clear", "update", "setdefault", "__setitem__", "__delitem__", "__ior__"}
_CALLS = ("putenv", "unsetenv")
# Uses of os.environ that neither write it nor give it another name: a reading method, or the mapping handed whole to
# ``dict(``, ``patch.dict(``, ``**`` or ``in`` with no "." or "[" after it (over blanks, comments and brackets).
_HARMLESS = re.compile(r"\w+\.environ\.(?:get|copy|items)\b"
                       r"|(?:\bdict\(|\*\*|\bin )\w+\.environ\b(?!(?:[\s\\)]|#[^\n]*\n)*[.\[])")
_WORDS = re.compile(r"environ\b|putenv|unsetenv")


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
    """Lines that write straight into the process environment (any variable, or only ``names``): ``os.environ`` item
    assignment or deletion, ``|=``, a method that changes it, ``os.putenv`` and ``os.unsetenv``. Seen through the usual
    disguises: ``import os as o``, ``from os import environ``, ``env = os.environ``, and (with ``names``) the name held
    in a module constant. ``scoped=False`` leaves out writes that ``patch.dict(os.environ)`` undoes: in its ``with``, a
    function or class it decorates, or a class whose ``setUp`` starts it and stops it after.

    Not seen: with ``names``, a name that only reaches the write through other data (a dict built elsewhere and passed to
    ``update``, a loop variable). ``tests/conftest.py::_private_recent_projects``, the suite's own session default, is
    written that way: it sets what is absent for the whole run and takes back exactly what it set."""
    tree = ast.parse(source)
    nodes = list(ast.walk(tree))
    constants: set[str] = set()  # module-level NAME = "MESH_..." (also from a tuple assignment)
    os_names, environ_names, direct = {"os"}, set(), set()
    for node in nodes:
        if isinstance(node, ast.Import):
            os_names |= {a.asname or a.name for a in node.names if a.name == "os"}
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            environ_names |= {a.asname or a.name for a in node.names if a.name == "environ"}
            direct |= {a.asname or a.name for a in node.names if a.name in _CALLS}
        elif isinstance(node, ast.Assign) and names is not None:
            for target in node.targets:
                pairs = (zip(target.elts, node.value.elts)
                         if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) else [(target, node.value)])
                constants |= {name.id for name, value in pairs
                              if isinstance(name, ast.Name) and isinstance(value, ast.Constant) and value.value in names}

    def is_os(node: ast.AST) -> bool:
        return isinstance(node, ast.Name) and node.id in os_names

    def is_environ(node: ast.AST) -> bool:
        return (isinstance(node, ast.Attribute) and node.attr == "environ" and is_os(node.value)) or (
            isinstance(node, ast.Name) and node.id in environ_names)

    for node in nodes:  # (env = os.environ: another name for it)
        if isinstance(node, ast.Assign) and is_environ(node.value):
            environ_names |= {t.id for t in node.targets if isinstance(t, ast.Name)}

    def named(*given: ast.AST) -> bool:
        return names is None or any((isinstance(n, ast.Constant) and n.value in names)
                                    or (isinstance(n, ast.Name) and n.id in constants)
                                    or (isinstance(n, ast.keyword) and n.arg in names)
                                    for part in given for n in ast.walk(part))

    lines = set()
    for node in nodes:
        targets = (node.targets if isinstance(node, (ast.Assign, ast.Delete))
                   else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else [])
        if any(isinstance(t, ast.Subscript) and is_environ(t.value) and named(t.slice) for t in targets):
            lines.add(node.lineno)
        if isinstance(node, ast.AugAssign) and is_environ(node.target) and named(node.value):
            lines.add(node.lineno)
        if isinstance(node, ast.Call):
            func = node.func
            writes = isinstance(func, ast.Attribute) and (
                (is_environ(func.value) and func.attr in _WRITES) or (is_os(func.value) and func.attr in _CALLS))
            if (writes or (isinstance(func, ast.Name) and func.id in direct)) and named(*node.args, *node.keywords):
                lines.add(node.lineno)
    if not scoped:
        for start, end in _patched(nodes, is_environ):
            lines -= set(range(start, end + 1))
    return sorted(lines)


def _patched(nodes: list[ast.AST], is_environ) -> list[tuple[int, int]]:
    """The line ranges whose writes ``patch.dict(os.environ)`` puts back."""

    def patches(node: ast.AST) -> bool:
        return isinstance(node, ast.Call) and ast.unparse(node.func).endswith("patch.dict") and bool(node.args) and (
            is_environ(node.args[0]) or (isinstance(node.args[0], ast.Constant) and node.args[0].value == "os.environ"))

    def in_setup(cls: ast.ClassDef) -> bool:
        for method in cls.body:
            if isinstance(method, ast.FunctionDef) and method.name == "setUp":
                called = {n.attr for n in ast.walk(method) if isinstance(n, ast.Attribute)}
                return any(patches(n) for n in ast.walk(method)) and {"start", "addCleanup", "stop"} <= called
        return False

    out = []
    for node in nodes:
        if isinstance(node, (ast.With, ast.AsyncWith)):
            held = any(patches(item.context_expr) for item in node.items)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            held = any(patches(d) for d in node.decorator_list) or (isinstance(node, ast.ClassDef) and in_setup(node))
        else:
            continue
        if held:
            out.append((node.lineno, node.end_lineno or node.lineno))
    return out
