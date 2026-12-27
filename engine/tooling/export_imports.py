"""The game's own Python files that an export has to ship: those ``main.py`` imports, found by reading the imports.

A game whose ``main.py`` says ``import helpers`` runs only if ``helpers.py`` is in the bundle, so the export follows
``main.py``'s imports through the project's modules and packages (and theirs in turn), and ships exactly those
``.py`` files, each package's ``__init__.py`` along the way, and nothing else of the project's Python.

- A name is the project's when a file or folder of that name is in the project folder (Python looks there first, so
  a file called ``random.py`` is the game's, as it is when the game runs from its folder); a folder with no
  ``__init__.py`` is only a namespace folder, and does not hide an installed module of the name.
- Any other name must be the standard library or installed, else the export stops and names it. Not shipped, so
  also stopped: ``mods/`` (documented: mods stay out of an export), ``mesh_cli`` and ``mesh_net`` (an exported game
  has only ``engine``), and a project file called ``engine.py``.
- An import in a function is followed like any other (``main()`` of a game made by ``mesh new`` imports the engine
  inside it). An import that is allowed to fail is not required to be found: one in the body of a ``try`` whose handler
  catches ``ImportError`` (or anything broader). A project file it names is still shipped. Under ``if TYPE_CHECKING``
  nothing is followed: it never runs.
- Never followed: a path out of the project (a link whose target is outside stops the export), and imports made by
  name at run time (``importlib.import_module``, ``__import__``): only what the source says.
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
        self.errors: list[str] = []
        self._todo: list[str] = []
        self._names: dict[Path, set[str]] = {}
        self._path = [p for p in sys.path if Path(os.path.realpath(p or ".")) != self.real_root]

    # ---- the project's files
    def _has(self, folder: Path, name: str) -> bool:
        if folder not in self._names:
            try:
                self._names[folder] = set(os.listdir(folder))
            except OSError:
                self._names[folder] = set()
        return name in self._names[folder]

    def _ship(self, path: Path) -> None:
        rel = path.relative_to(self.root).as_posix()
        real = Path(os.path.realpath(path))
        if not real.is_relative_to(self.real_root):
            self.errors.append(f"{rel} is reached through a link pointing outside the project ({real}); it can't be bundled")
        elif real.is_file() and rel not in self.files:
            self.files[rel] = real
            self._todo.append(rel)

    def _project(self, parts: list[str], *, namespace: bool = True) -> bool:
        """Ship the project's modules for the dotted name ``parts`` (each package's ``__init__.py``, then the module);
        False when the project doesn't have it. ``namespace``: a folder with no ``__init__.py`` counts."""
        here = self.root
        for i, part in enumerate(parts):
            package = here / part
            if self._has(here, part) and self._has(package, "__init__.py"):
                self._ship(package / "__init__.py")
            elif self._has(here, f"{part}.py"):
                self._ship(here / f"{part}.py")
                return i == len(parts) - 1
            elif not (self._has(here, part) and package.is_dir() and (namespace or i > 0)):
                return False
            here = package
        return True

    # ---- other names
    def _elsewhere(self, top: str) -> bool:
        """Standard library or installed, not counting the project's own folder."""
        return top in sys.stdlib_module_names or top in sys.builtin_module_names or top == "engine" or (
            importlib.machinery.PathFinder.find_spec(top, self._path) is not None)

    def _import(self, node: ast.stmt, parts: list[str], rel: str, *, package: list[str], level: int, tolerant: bool,
                names: Iterable[str] = ()) -> None:
        said = f"{rel} line {node.lineno}: `{ast.unparse(node)}`"
        if level:
            up = len(package) - (level - 1)
            if up < 1:
                self._missing(said, "has no parent package to be relative to (a top-level file or script)", tolerant=False)
                return
            parts = package[:up] + parts
            if not self._project(parts):
                self._missing(said, "names a module that is not in the project", tolerant)
                return
        else:
            top = parts[0]
            if top == "engine":
                if self._has(self.root, "engine.py"):
                    self._missing(said, "names engine, but the project has an engine.py, which would clash with the "
                                  "engine package the export ships; rename it", tolerant=False)
                return
            own = self._has(self.root, top) or self._has(self.root, f"{top}.py")
            if top in _NOT_SHIPPED and (top == "mods" or not own):
                self._missing(said, f"can't be exported: {_NOT_SHIPPED[top]}", tolerant)
                return
            if not self._project(parts, namespace=not self._regular_elsewhere(top)):
                if own and self._regular_project(top):  # (the project has it, but not the submodule named)
                    self._missing(said, "names a module that is not in the project", tolerant)
                elif not self._elsewhere(top):
                    self._missing(said, "names a module that is neither in the project nor installed", tolerant)
                return
        for name in names:  # (``from package import module``)
            if name != "*":
                self._project([*parts, name])

    def _regular_project(self, top: str) -> bool:
        return self._has(self.root, f"{top}.py") or self._has(self.root / top, "__init__.py")

    def _regular_elsewhere(self, top: str) -> bool:
        """A standard library module, or an installed regular module or package (not a namespace folder)."""
        if top in sys.stdlib_module_names:
            return True
        spec = importlib.machinery.PathFinder.find_spec(top, self._path)
        return spec is not None and spec.origin is not None

    def _missing(self, said: str, why: str, tolerant: bool) -> None:
        if not tolerant:
            self.errors.append(f"{said} {why}")

    # ---- reading a file
    def read(self, rel: str) -> None:
        path = self.files[rel]
        try:
            tree = ast.parse(path.read_bytes(), filename=rel)
        except (OSError, SyntaxError, ValueError) as exc:  # (ValueError: a null byte)
            self.errors.append(f"{rel} can't be read as Python: {exc}")
            return
        package = rel.split("/")[:-1]
        self._visit(tree.body, rel, package, tolerant=False)

    def _visit(self, body: Iterable[ast.AST], rel: str, package: list[str], *, tolerant: bool) -> None:
        for node in body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self._import(node, alias.name.split("."), rel, package=package, level=0, tolerant=tolerant)
            elif isinstance(node, ast.ImportFrom):
                self._import(node, (node.module or "").split(".") if node.module else [], rel, package=package,
                             level=node.level, tolerant=tolerant, names=[a.name for a in node.names])
            elif isinstance(node, ast.If) and _type_checking(node.test):
                self._visit(node.orelse, rel, package, tolerant=tolerant)
            elif isinstance(node, (ast.Try, ast.TryStar)):
                optional = tolerant or any(_catches_import_error(h) for h in node.handlers)
                self._visit(node.body, rel, package, tolerant=optional)
                for handler in node.handlers:
                    self._visit(handler.body, rel, package, tolerant=tolerant)
                self._visit(node.orelse, rel, package, tolerant=tolerant)
                self._visit(node.finalbody, rel, package, tolerant=tolerant)
            else:
                for field in ("body", "orelse", "finalbody"):
                    inner = getattr(node, field, None)
                    if isinstance(inner, list):
                        self._visit(inner, rel, package, tolerant=tolerant)
                for case in getattr(node, "cases", ()):  # (match)
                    self._visit(case.body, rel, package, tolerant=tolerant)


def _type_checking(test: ast.expr) -> bool:
    return (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING") or (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")


def game_python(root: Path) -> tuple[dict[str, Path], list[str]]:
    """``(bundle path -> file, problems)``: the project's Python files its ``main.py`` imports (``main.py`` itself too),
    and what stops the export (a name found nowhere, a file that can't be read, a link pointing out)."""
    walker = _Walker(root)
    walker._ship(walker.root / "main.py")
    while walker._todo:
        walker.read(walker._todo.pop())
    return walker.files, walker.errors
