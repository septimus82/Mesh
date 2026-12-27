"""The game's own Python files that an export has to ship: those ``main.py`` imports, found by reading the imports.

A game whose ``main.py`` says ``import helpers`` runs only if ``helpers.py`` is in the bundle, so the export follows
``main.py``'s imports through the project's modules and packages (and theirs in turn), and ships exactly those
``.py`` files, each package's ``__init__.py`` along the way, and nothing else of the project's Python.

- A name is the project's when a file or folder of that name is in the project folder (Python looks there first, so
  a file called ``random.py`` is the game's, as it is when the game runs from its folder); a folder with no
  ``__init__.py`` is only a namespace folder, and does not hide an installed module of the name.
- Any other name must be the standard library or installed, or it is a missing name (below). Not shipped, so
  also missing: ``mods/`` (documented: mods stay out of an export), ``mesh_cli`` and ``mesh_net`` (an exported game
  has only ``engine``), and a project file called ``engine.py``.
- Only an import that certainly runs and is found nowhere stops the export: one at module level (or in a class body, or
  a ``try`` with no handler for ImportError) of ``main.py`` or of a file such imports reach. Anything else that is not
  found is a printed warning naming file and line, and the export goes on: an import in a ``try`` that allows it,
  an ``if`` (version, platform, developer switches), ``with`` (``contextlib.suppress``), a function, a handler, a file
  reached only by such an import, a name that is found in ``assets/``, ``packs/``, ``scenes/`` or ``worlds/``
  (shipped whole), or in a folder of the project when a file changes ``sys.path``.
  A project file found there is still shipped. Under ``if TYPE_CHECKING`` nothing is followed.
- ``from package import *`` ships the modules a literal ``__all__`` in the package's ``__init__.py`` names; any other
  ``__all__`` is a warning.
- Never followed: a path out of the project (a link whose target is outside stops the export), and imports made by
  name at run time (``importlib.import_module``, ``__import__``): only what the source says. Files beside a module that
  it reads (a ``table.json``) are not shipped either.
"""

from __future__ import annotations

import ast
import importlib.machinery
import os
import sys
from pathlib import Path
from typing import Iterable

_NOT_SHIPPED = {
    "mods": "mods/ is not exported (mods stay out of an exported game)",
    "mesh_cli": "an exported game has the engine package only, not mesh_cli",
    "mesh_net": "an exported game has the engine package only, not mesh_net",
}
_BROAD = {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"}


def _catches_import_error(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:  # (a bare except)
        return True
    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any((isinstance(k, ast.Name) and k.id in _BROAD) or (isinstance(k, ast.Attribute) and k.attr in _BROAD)
               for k in kinds)


class _Walker:
    def __init__(self, root: Path) -> None:
        self.root = Path(os.path.abspath(root))
        self.real_root = Path(os.path.realpath(root))
        self.files: dict[str, Path] = {}  # (path in the bundle -> the file, links resolved)
        self.certain: set[str] = set()  # (files that certainly run: main.py and what its certain imports reach)
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self._todo: list[str] = []
        self._names: dict[Path, set[str]] = {}
        self.path_changed = False  # (a file calls sys.path.* or addsitedir: a name may be found in a folder of the project)
        self._path = [p for p in sys.path if Path(os.path.realpath(p or ".")) != self.real_root]

    # ---- the project's files
    def _has(self, folder: Path, name: str) -> bool:
        if folder not in self._names:
            try:
                self._names[folder] = set(os.listdir(folder))
            except OSError:
                self._names[folder] = set()
        return name in self._names[folder]

    def _ship(self, path: Path, certain: bool) -> None:
        rel = path.relative_to(self.root).as_posix()
        real = Path(os.path.realpath(path))
        if not real.is_relative_to(self.real_root):
            self._say(self.errors, f"{rel} is reached through a link pointing outside the project ({real}); it can't be bundled")
        elif real.is_file():
            if rel not in self.files:
                self.files[rel] = real
                self._todo.append(rel)
            if certain and rel not in self.certain:  # (first reached by an import that may not run: read again as certain)
                self.certain.add(rel)
                self._todo.append(rel)

    def _project(self, parts: list[str], certain: bool, *, namespace: bool = True) -> bool:
        """Ship the project's modules for the dotted name ``parts`` (each package's ``__init__.py``, then the module);
        False when the project doesn't have it. ``namespace``: a folder with no ``__init__.py`` counts."""
        here = self.root
        for i, part in enumerate(parts):
            package = here / part
            if self._has(here, part) and self._has(package, "__init__.py"):
                self._ship(package / "__init__.py", certain)
            elif self._has(here, f"{part}.py"):
                self._ship(here / f"{part}.py", certain)
                return i == len(parts) - 1
            elif not (self._has(here, part) and package.is_dir() and (namespace or i > 0)):
                return False
            here = package
        return True

    # ---- other names
    def _elsewhere(self, top: str) -> bool:
        """Standard library or installed, not counting the project's own folder."""
        return top in sys.stdlib_module_names or top in sys.builtin_module_names or top in ("engine", "__main__") or (
            importlib.machinery.PathFinder.find_spec(top, self._path) is not None)

    def _regular_project(self, top: str) -> bool:
        return self._has(self.root, f"{top}.py") or self._has(self.root / top, "__init__.py")

    def _regular_elsewhere(self, top: str) -> bool:
        """A standard library module, or an installed regular module or package (not a namespace folder)."""
        if top in sys.stdlib_module_names:
            return True
        spec = importlib.machinery.PathFinder.find_spec(top, self._path)
        return spec is not None and spec.origin is not None

    def _in_assets(self, top: str) -> bool:
        """Whether ``top`` may be found in a folder an export ships whole (``assets/``, ``packs/``, ``scenes/``,
        ``worlds/``): a module file of any kind (``.py``, ``.pyc``, an extension), or a folder holding Python; when a file
        changes ``sys.path``, any folder of that name and any zip, wheel or egg as well (a path the game adds may be one)."""
        names = {top + suffix for suffix in importlib.machinery.all_suffixes()}
        for folder in ("assets", "packs", "scenes", "worlds"):
            for here, dirs, files in os.walk(self.root / folder):
                if names.intersection(files) or (self.path_changed and any(f.endswith((".zip", ".whl", ".egg")) for f in files)):
                    return True
                if top in dirs and (self.path_changed or any(
                        n.endswith(".py") for _d, _s, found in os.walk(Path(here) / top) for n in found)):
                    return True
        return False

    def _in_folder(self, top: str) -> bool:
        """Whether the project has a ``top.py`` (or a ``top/`` holding Python) in some folder of its own, which a game
        that puts that folder on ``sys.path`` finds it in. (An export ships only what ``main.py`` imports from the
        project's root and the folders it ships whole, so the export warns of it.)"""
        for here, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("dist", "saves", "__pycache__")]
            if f"{top}.py" in files or (top in dirs and any(
                    n.endswith(".py") for _d, _s, names in os.walk(Path(here) / top) for n in names)):
                return True
        return False

    def _say(self, into: list[str], text: str) -> None:
        if text not in into:
            into.append(text)

    def _missing(self, said: str, why: str, certain: bool) -> None:
        """An import that can't be satisfied: a stop when it certainly runs, else a warning (the game may never run it)."""
        if certain:
            self._say(self.errors, f"{said} {why}")
        else:
            self._say(self.warnings, f"{said} {why}; the export goes on, as it may not run")

    def _import(self, node: ast.stmt, parts: list[str], rel: str, *, package: list[str], level: int, certain: bool,
                names: Iterable[str] = ()) -> None:
        said = f"{rel} line {node.lineno}: `{ast.unparse(node)}`"
        if level:
            up = len(package) - (level - 1)
            if up < 1:
                self._missing(said, "has no parent package to be relative to (a top-level file or script)", certain)
                return
            parts = package[:up] + parts
            if not self._project(parts, certain):
                self._missing(said, "names a module that is not in the project", certain)
                return
        else:
            top = parts[0]
            if top == "engine":
                if self._has(self.root, "engine.py"):
                    self._missing(said, "names engine, but the project has an engine.py, which would clash with the "
                                  "engine package the export ships; rename it", certain)
                return
            own = self._has(self.root, top) or self._has(self.root, f"{top}.py")
            if top in _NOT_SHIPPED and (top == "mods" or not own):
                self._missing(said, f"can't be exported: {_NOT_SHIPPED[top]}", certain)
                return
            if not self._project(parts, certain, namespace=not self._regular_elsewhere(top)):
                if own and self._regular_project(top):  # (the project has it, but not the submodule named)
                    self._missing(said, "names a module that is not in the project", certain)
                elif not self._elsewhere(top):
                    if self._in_assets(top):  # (shipped with assets/ or packs/: a path the game adds may find it)
                        self._say(self.warnings, f"{said} names a module found only in assets/, packs/, scenes/ or worlds/, "
                                  "which ship whole; the export goes on")
                    elif self.path_changed and self._in_folder(top):  # (a game that adds its own src/ to sys.path)
                        self._say(self.warnings, f"{said} names a module found in a folder of the project that the game "
                                  "puts on sys.path, which the export does not ship: the exported game "
                                  f"{'will' if certain else 'may'} stop at this line. Move it beside main.py or under assets/; "
                                  "the export goes on")
                    else:
                        self._missing(said, "names a module that is neither in the project nor installed", certain)
                return
        for name in names:  # (``from package import module``, or ``import *`` with the package's ``__all__``)
            for each in self._star(parts, said) if name == "*" else [name]:
                self._project([*parts, each], certain)

    def _star(self, parts: list[str], said: str) -> list[str]:
        """The names ``from package import *`` brings in as modules: the strings of a literal ``__all__`` in the package's
        ``__init__.py``. A package whose ``__all__`` is not a plain list or tuple of strings ships nothing extra, said."""
        init = self.root.joinpath(*parts, "__init__.py")
        rel = init.relative_to(self.root).as_posix()
        if rel not in self.files:
            return []
        try:
            tree = ast.parse(self.files[rel].read_bytes())
        except (OSError, SyntaxError, ValueError):
            return []  # (said when that file is read)
        names: list[str] = []
        for node in tree.body:
            targets = (node.targets if isinstance(node, ast.Assign) else [node.target]
                       if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else [])
            if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
                value = getattr(node, "value", None)
                if isinstance(value, (ast.List, ast.Tuple)) and all(
                        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in value.elts):
                    names = (names if isinstance(node, ast.AugAssign) else []) + [
                        str(e.value) for e in value.elts if isinstance(e, ast.Constant)]  # (``+=`` adds to the list)
                else:
                    self._say(self.warnings, f"{said}: __all__ in {rel} is not a plain list of names, so the modules it "
                              "names are not followed; the export goes on")
        return names

    # ---- reading a file
    def read(self, rel: str) -> None:
        certain = rel in self.certain
        try:
            tree = ast.parse(self.files[rel].read_bytes(), filename=rel)
        except (OSError, SyntaxError, ValueError) as exc:  # (ValueError: a null byte)
            self._missing(rel, f"can't be read as Python: {exc}", certain)
            return
        self.path_changed = self.path_changed or any(
            isinstance(n, ast.Call) and (ast.unparse(n.func).startswith("sys.path.") or "addsitedir" in ast.unparse(n.func))
            for n in ast.walk(tree))
        self._visit(tree.body, rel, rel.split("/")[:-1], certain)

    def _visit(self, body: Iterable[ast.AST], rel: str, package: list[str], certain: bool) -> None:
        """The imports in ``body``; ``certain``: that code certainly runs when the file does (module level, a class body,
        a ``try`` without a handler for ImportError). Inside an ``if``, ``with``, loop, handler or function it may not."""
        for node in body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self._import(node, alias.name.split("."), rel, package=package, level=0, certain=certain)
            elif isinstance(node, ast.ImportFrom):
                self._import(node, (node.module or "").split(".") if node.module else [], rel, package=package,
                             level=node.level, certain=certain, names=[a.name for a in node.names])
            elif isinstance(node, ast.If) and _type_checking(node.test) == "yes":  # (the body never runs, the else does)
                self._visit(node.orelse, rel, package, certain)
            elif isinstance(node, ast.If) and _type_checking(node.test) == "not":  # (the body runs, the else never)
                self._visit(node.body, rel, package, certain)
            elif isinstance(node, (ast.Try, ast.TryStar)):
                allowed = any(_catches_import_error(h) for h in node.handlers)
                self._visit(node.body, rel, package, certain and not allowed)
                for handler in node.handlers:
                    self._visit(handler.body, rel, package, False)
                self._visit(node.orelse, rel, package, certain)
                self._visit(node.finalbody, rel, package, certain)
            else:
                inner_certain = certain and isinstance(node, ast.ClassDef)
                for field in ("body", "orelse", "finalbody"):
                    inner = getattr(node, field, None)
                    if isinstance(inner, list):
                        self._visit(inner, rel, package, inner_certain)
                for case in getattr(node, "cases", ()):  # (match)
                    self._visit(case.body, rel, package, False)


def _type_checking(test: ast.expr) -> str:
    """``"yes"`` for the plain ``TYPE_CHECKING`` (or ``typing.TYPE_CHECKING``), ``"not"`` for ``not`` of it, else ``""``
    (any other condition is an ordinary ``if``, which may or may not run)."""
    def plain(t: ast.expr) -> bool:
        return (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING")

    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and plain(test.operand):
        return "not"
    return "yes" if plain(test) else ""


def game_python(root: Path) -> tuple[dict[str, Path], list[str], list[str]]:
    """``(bundle path -> file, problems, warnings)``: the project's Python files its ``main.py`` imports (``main.py``
    itself too); what stops the export (an import that certainly runs and is found nowhere, a link pointing out); and
    what may not run and is not found, or not followed, which the export goes on past."""
    walker = _Walker(root)
    walker.certain.add("main.py")
    walker._ship(walker.root / "main.py", True)
    while walker._todo:
        walker.read(walker._todo.pop())
    return walker.files, walker.errors, walker.warnings
