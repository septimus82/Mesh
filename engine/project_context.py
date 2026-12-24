"""Which project is this: the one place that answers it, and the one place that changes it (TD3-T2a-1).

The old names are one-call aliases of what is here (public API: Saltwake and game scripts call them):
``engine.repo_root`` ``get_repo_root`` / ``find_repo_root`` / ``project_of`` / ``nearest_project_root`` /
``is_project_root`` / ``get_launched_project_root`` / ``launched_project_root_blocks_switch`` /
``clear_launched_project_root``; ``engine.paths.project_root``; ``engine.project_ownership`` ``owner_of`` /
``ownership_root`` / ``project_root``; ``engine.game_launch.resolve_project_root``. (``pin_launched_project_root`` is a
writer, not an alias: ``select`` plus the path-cache reset and the config pin.)
Four things stay distinct, each with its own function, and never one answer for all:

- selection: which project the person or the launch chose. ``select``, ``current``, ``find``.
- content: where its files are read. ``base`` (``engine.paths`` adds the pinned config's folder), then
  ``engine.paths.get_content_roots`` from that project's ``content_roots``.
- save location: ``engine.save_runtime`` under ``base()``; never a lock's folder.
- lock ownership: ``owner_of`` / ``ownership_root``. A lock shared with another folder never redirects where a
  selected project's content or saves are.

Precedence of ``current`` (the project being worked on), written once, as the code has always done it:

  1. an explicit ``override`` (a folder the caller was given);
  2. the selection, ``MESH_REPO_ROOT``: what a launch (``select(source="launch")``) or a main-menu switch
     (``source="switch"``) set, as given, never walked up from (#910); one that is not a project is an error;
  3. the nearest project (or tooling repo) at or above ``start``, default the current folder, then this engine's own
     folder;
  4. the current folder.
``base(pinned)`` (what a game's files, saves and ``.mesh/`` follow) puts the pinned config's folder (``engine.paths.pin_config``:
a GameWindow pins its own) before 2.-4. A folder a caller names (a CLI ``--project``, an MCP ``root``) beats the
selection: ``nearest_project_root`` / ``project_of`` never look at ``MESH_REPO_ROOT`` (#917, D1).

This module imports nothing of the engine that could import it back (it sits under ``engine.repo_root``,
``engine.paths`` and ``engine.project_ownership``: that is why a bad selection is handed to a ``report`` callable that
the engine's aliases pass, and not logged here). ``MESH_REPO_ROOT`` is the state, so that child processes inherit it:
only ``select`` / ``selected`` / ``deselect`` write it (tests/test_project_context_contract.py).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Optional

SELECTION_ENV = "MESH_REPO_ROOT"
_LAUNCHED_PROJECT_ROOT: Path | None = None

# A Mesh project's root: what the project browser opens (#910: the one rule every resolver follows). With nothing
# selected, a packs/ folder that the config.json project above it lists in its ``content_roots`` is that project's
# content, not a project of its own (``_owner``); a selection is honoured as given.
PROJECT_CONFIG = "config.json"
PROJECT_PACKS = "packs"
TOOLING_MARKER = "pyproject.toml"  # a tooling repo (Mesh's checkout, the CLI tests' temporary repos): a root, not a game


# ------------------------------------------------------------------------------------------------ selection (writers)
def select(root: str | Path, *, source: str) -> Path:
    """Select the project at ``root``: the one place that writes the selection (``MESH_REPO_ROOT``, inherited by child
    processes). ``source`` says who selects:

    - ``"launch"``: a game or editor launched for its project (``mesh play``, ``mesh edit``, a standalone export, a
      switch to a standalone root). Pins it: ``get_launched`` answers it and ``blocks_switch`` refuses another. The root is
      resolved first. Callers reset ``engine.paths`` caches and pin their config themselves (``repo_root.pin_launched_project_root``).
    - ``"switch"``: the main menu chose another project; written as given, the caller reloads what it keeps.
    - ``"default"``: only when nothing is selected (the web runtime's own folder).
    Nothing is validated here: ``current`` says what a bad selection is."""
    global _LAUNCHED_PROJECT_ROOT
    if source == "launch":
        resolved = Path(root).expanduser().resolve()
        _LAUNCHED_PROJECT_ROOT = resolved
        os.environ[SELECTION_ENV] = str(resolved)
        return resolved
    if source == "switch":
        os.environ[SELECTION_ENV] = str(root)
    elif source == "default":
        if not os.environ.get(SELECTION_ENV):
            os.environ[SELECTION_ENV] = str(root)
    else:
        raise ValueError(f"unknown selection source {source!r}")
    return Path(root)


@contextmanager
def selected(root: Path) -> Iterator[None]:
    """``root`` is the selection inside the block, then what it was (``run_game(project_root=)``). The caller resets the
    ``engine.paths`` caches around it."""
    previous = os.environ.get(SELECTION_ENV)
    os.environ[SELECTION_ENV] = str(root)
    try:
        yield
    finally:
        if previous is not None:
            os.environ[SELECTION_ENV] = previous
        else:
            os.environ.pop(SELECTION_ENV, None)


def deselect() -> None:
    """Clear the launch pin and the selection (tests, tooling)."""
    global _LAUNCHED_PROJECT_ROOT
    _LAUNCHED_PROJECT_ROOT = None
    os.environ.pop(SELECTION_ENV, None)


def get_launched() -> Path | None:
    """The pinned launch root, if any."""
    return _LAUNCHED_PROJECT_ROOT


def blocks_switch(target: str) -> bool:
    """Whether ``target`` would switch away from a pinned launch root."""
    if _LAUNCHED_PROJECT_ROOT is None:
        return False
    text = str(target or "").strip()
    if not text:
        return False
    try:
        candidate = Path(text).expanduser().resolve()
    except (OSError, RuntimeError, ValueError):  # (a target that can't be resolved is not the launch root: refuse)
        return True
    return candidate != _LAUNCHED_PROJECT_ROOT.resolve()


# -------------------------------------------------------------------------------------------------- what a root is
def is_project_root(path: str | Path) -> bool:
    """Whether ``path`` is a Mesh project's root: a folder with a ``config.json`` or a ``packs/`` folder."""
    folder = Path(path).expanduser()
    return (folder / PROJECT_CONFIG).is_file() or (folder / PROJECT_PACKS).is_dir()


def _owner(root: Path) -> Path:
    """``root`` (a project or tooling root), or, for a packs/-only folder that the nearest config.json project above
    it lists in its ``content_roots``, that project: its content, as the engine reads it when that one is open."""
    if (root / PROJECT_CONFIG).is_file() or not (root / PROJECT_PACKS).is_dir():
        return root
    above = next((folder for folder in root.parents if (folder / PROJECT_CONFIG).is_file()), None)
    if above is None:
        return root
    try:
        config = json.loads((above / PROJECT_CONFIG).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # (unreadable: it lists none here; its own loader says why when it is opened)
        return root
    roots = config.get("content_roots") if isinstance(config, dict) else None
    listed = roots if isinstance(roots, list) else [roots] if roots else []
    return above if any((above / str(entry)).resolve() == root for entry in listed) else root


def project_of(path: str | Path) -> Path | None:
    """The project ``path`` (resolved) is in: the nearest folder, ``path`` itself or one above it, that
    ``is_project_root`` accepts (a listed content root: its project, ``_owner``); None if there is none. Never the
    current folder's project (#910)."""
    target = Path(path).expanduser().resolve()
    found = next((folder for folder in (target, *target.parents) if is_project_root(folder)), None)
    return _owner(found) if found is not None else None


def _is_root(path: Path) -> bool:
    return is_project_root(path) or (path / TOOLING_MARKER).is_file()


def _walk_up_for_markers(start: Path) -> Optional[Path]:
    current = start.resolve()
    while True:
        if _is_root(current):
            return _owner(current)
        parent = current.parent
        if parent == current:
            return None
        current = parent


# -------------------------------------------------------------------------------------------- selection (readers)
def selection(*, strict: bool = False, report: Callable[[str], None] | None = None) -> Optional[Path]:
    """The selected project, ``MESH_REPO_ROOT`` (a main-menu switch or a pinned launch sets it), or None when nothing
    is selected. Honoured as given, and never walked up from (#910: the folder above a wrong selection is another
    project's). One that is missing or not a project (nor a tooling repo) is an error: strict raises, else ``report`` is
    told (the engine's callers log it once per value: the project browser resolves it every frame; this module imports
    no logging helper of the engine, see its docstring) and it is still the answer, a folder holding no project (its
    config is the defaults, based there)."""
    raw = (os.environ.get(SELECTION_ENV) or "").strip()
    if not raw:
        return None
    folder = Path(raw).expanduser().absolute()
    if folder.is_dir() and _is_root(folder):
        return folder.resolve()
    if not folder.is_dir():
        msg = f"MESH_REPO_ROOT is set but is not a directory: {folder.as_posix()}"
    else:
        msg = (f"MESH_REPO_ROOT is set but is not a Mesh project (no {PROJECT_CONFIG} or {PROJECT_PACKS}/): "
               f"{folder.as_posix()}")
    if strict:
        raise ValueError(msg)
    if report is not None:
        report(msg)
    return folder


def current(
    start: Optional[Path] = None,
    *,
    override: Optional[Path] = None,
    strict: bool = False,
    report: Callable[[str], None] | None = None,
) -> Path:
    """The root of the project (or tooling repo) being worked on: the precedence in this module's docstring.
    Mesh's own bundled files are never found here: ``engine.repo_root.engine_source_root`` / ``bundled_file``."""
    if override is not None:
        candidate = Path(override).expanduser()
        if not candidate.exists() or not candidate.is_dir():
            raise ValueError(f"override repo root is not a directory: {candidate.as_posix()}")
        return candidate.resolve()

    selected_root = selection(strict=strict, report=report)
    if selected_root is not None:
        return selected_root

    if start is None:
        found = _walk_up_for_markers(Path.cwd()) or _walk_up_for_markers(Path(__file__).resolve().parent)
    else:
        found = _walk_up_for_markers(start if start.is_dir() else start.parent)
    if found is not None:
        return found

    return Path.cwd().resolve()


def nearest_project_root(start: Path) -> Optional[Path]:
    """The nearest project or tooling repo at or above ``start`` (a file: its folder), whatever ``MESH_REPO_ROOT`` says:
    for a caller that was given a folder, so that the environment's selection must not replace it (#917, D1)."""
    return _walk_up_for_markers(start if start.is_dir() else start.parent)


def find(start: Optional[Path] = None, *, report: Callable[[str], None] | None = None) -> Optional[Path]:
    """The root of the project (or tooling repo) being worked on, else None: the selection, else the nearest one at or
    above ``start`` (default: the current folder). A discovery helper (may return None); ``current`` always answers."""
    selected_root = selection(report=report)
    if selected_root is not None:
        return selected_root

    return nearest_project_root(start or Path.cwd())


# -------------------------------------------------------------------------- content and saves: where files are read
def base(pinned: Path | None = None, *, report: Callable[[str], None] | None = None) -> Path:
    """The selected game project's root folder, whatever the current folder is (#623, owner decision D5): ``pinned``
    (the folder of the pinned project config, which ``engine.paths`` keeps with the content-root caches it resets, and
    passes in), else ``find`` or the current folder. A game's project files (its saves, ``cutscenes.json``, the item
    database, ``.mesh/``) resolve against this, never against the bare current folder."""
    if pinned is not None:
        return pinned
    return (find(report=report) or Path.cwd()).resolve()


def named_folder(project_path: str | Path | None) -> Path:
    """The folder a caller named (a file: the folder it is in); none named: the current folder. Not a selection and
    not a walk-up: ``mesh edit``'s own argument, which the caller then checks for a config.json."""
    if project_path is None or not str(project_path).strip():
        return Path.cwd().resolve()
    root = Path(str(project_path)).expanduser().resolve()
    if root.is_file():
        root = root.parent
    return root


# --------------------------------------------------------------------------------------- lock ownership (Phase 1)
def config_project_of(path: str | Path) -> Path | None:
    """The Mesh project ``path`` belongs to by ``config.json`` alone: the nearest folder, ``path`` itself or one above
    it, holding one, once ``..``, links and junctions are resolved; None if it is in no such project. A folder inside a
    project with a ``config.json`` of its own is a project of its own (nested)."""
    target = Path(path).expanduser().resolve()
    return next((folder for folder in (target, *target.parents) if (folder / PROJECT_CONFIG).is_file()), None)


def owner_of(path: str | Path) -> Path | None:
    """The one answer to "whose project is ``path``", for every lock, ``owns`` and writer (#917, owner decision D1).

    - Inside a config.json project: that project (the nearest ``config.json``), whatever packs/-only folders lie
      between: such a folder is part of the project that holds it.
    - Otherwise the nearest folder holding ``packs/`` (``project_of``: a standalone project is one unit whichever
      folder inside it a writer starts in; packs/ inside packs/: the nearest wins).
    - None: in no project at all.

    Never changes what a config.json project's own files answer. Selection, content and save location are not this:
    a lock shared with another folder never redirects where that folder's files are read or written."""
    return config_project_of(path) or project_of(path)


def not_a_project(folder: Path, command: str) -> str:
    """One line for a person who ran ``command`` for ``folder``, which is no project's root: what to do instead."""
    project = owner_of(folder)
    if project is not None:
        return f"{folder} isn't a Mesh project itself: it's inside {project}. Run `{command}` there."
    return (f"{folder} isn't a Mesh project (no {PROJECT_CONFIG}). Run `{command}` in your game's folder, "
            "or make a new game: mesh new my_game")


def no_project_here(command: str) -> str | None:
    """That line for a ``command`` that reads the project it is started in, as its config is found (``find``); None
    when there is one."""
    root = find()
    if root is not None and is_project_root(root):
        return None
    if root is not None and selection() is not None:
        return (f"{SELECTION_ENV} names {root}, which isn't a Mesh project (no {PROJECT_CONFIG} or {PROJECT_PACKS}/). "
                "Set it to your game's folder, or clear it.")
    return not_a_project(Path.cwd(), command)


def ownership_root(start: str | Path) -> Path:
    """Whose lock a writer working from the folder ``start`` takes: ``owner_of(start)``, so every writer of one
    project takes one lock. In no project at all (no editor can open it): ``start`` itself."""
    return owner_of(start) or Path(start).expanduser().resolve()


# ------------------------------------------------------------------------------------- scoped context of an edit
_EDITING: ContextVar[Path | None] = ContextVar("mesh_editing_project_root", default=None)


@contextmanager
def editing(root: Path) -> Iterator[None]:
    """While editing the project at ``root`` (#391, #623): files its rooms name (a structure's model) are read from it,
    not from whatever project the process's own folder is in (an authoring session started elsewhere, MCP)."""
    token = _EDITING.set(Path(root))
    try:
        yield
    finally:
        _EDITING.reset(token)


def editing_root() -> Path | None:
    """The project an ``editing`` block is in, else None."""
    return _EDITING.get()


@contextmanager
def working_in(root: str | Path) -> Iterator[None]:
    """The current folder is ``root`` inside the block, then what it was: the one routed ``os.chdir`` (a launch that
    reads its config from its own folder, a CLI command run in a project)."""
    previous = Path.cwd()
    os.chdir(root)
    try:
        yield
    finally:
        os.chdir(previous)
