from __future__ import annotations

import json
import logging
import os
import sysconfig
from pathlib import Path
from typing import Optional, cast

from engine.swallowed_exceptions import _log_swallow

from .logging_tools import get_logger

_LOG = get_logger("engine.repo_root")

_LAUNCHED_PROJECT_ROOT: Path | None = None


def engine_source_root() -> Path:
    """Return the Mesh engine source tree root (the directory containing ``engine/``)."""
    return Path(__file__).resolve().parent.parent


# Where a pip install puts the engine's own bundled files: <prefix>/share/mesh-engine (pyproject.toml's
# [tool.setuptools.data-files], an explicit allow-list of redistributable files; docs/packaging.md).
BUNDLED_SHARE: tuple[str, ...] = ("share", "mesh-engine")


def bundled_data_roots() -> list[Path]:
    """Where the engine's bundled files are: the source tree (a checkout or an editable install), then the same
    ``share/mesh-engine`` beside it (an exported game's own copy of the engine files it reads, H9.2: before any
    Mesh the player's Python may hold), then ``<prefix>/share/mesh-engine`` of a pip install (a venv or system
    Python, or ``--user``)."""
    roots = [engine_source_root(), engine_source_root().joinpath(*BUNDLED_SHARE)]
    prefixes = [sysconfig.get_path("data")]
    try:
        prefixes.append(sysconfig.get_path("data", sysconfig.get_preferred_scheme("user")))
    except (KeyError, ValueError):
        _log_swallow("REPO-010", "engine/repo_root.py: no user install scheme on this platform")
    roots += [Path(prefix).joinpath(*BUNDLED_SHARE) for prefix in prefixes if prefix]
    return list(dict.fromkeys(roots))


def bundled_file(rel_path: str) -> Optional[Path]:
    """An engine-bundled file (``config.json``, ``assets/sprites/starter_hero.png``...), or None if no root has it."""
    for root in bundled_data_roots():
        candidate = root / rel_path
        if candidate.is_file():
            return candidate
    return None


def bundled_dir(rel_path: str) -> Path:
    """An engine-bundled folder (``assets/icons``...): the first root that has it, else where the source tree keeps it
    (so a caller's missing-file handling reports a sensible path)."""
    for root in bundled_data_roots():
        if (root / rel_path).is_dir():
            return root / rel_path
    return engine_source_root() / rel_path


def pin_launched_project_root(root: Path, *, config: object | None = None) -> Path:
    """Pin the launched game project root for standalone runs."""
    global _LAUNCHED_PROJECT_ROOT

    resolved = Path(root).expanduser().resolve()
    _LAUNCHED_PROJECT_ROOT = resolved
    os.environ["MESH_REPO_ROOT"] = str(resolved)

    from engine.paths import pin_config, reset_path_caches  # noqa: PLC0415

    reset_path_caches()
    if config is not None:
        from engine.config import EngineConfig  # noqa: PLC0415

        pin_config(cast(EngineConfig, config))

    return resolved


def get_launched_project_root() -> Path | None:
    """Return the pinned standalone launch root, if any."""
    return _LAUNCHED_PROJECT_ROOT


def clear_launched_project_root() -> None:
    """Clear the pinned launch root (tests/tooling)."""
    global _LAUNCHED_PROJECT_ROOT
    _LAUNCHED_PROJECT_ROOT = None
    os.environ.pop("MESH_REPO_ROOT", None)


def launched_project_root_blocks_switch(target: str) -> bool:
    """Return True when ``target`` would switch away from a pinned launch root."""
    if _LAUNCHED_PROJECT_ROOT is None:
        return False
    text = str(target or "").strip()
    if not text:
        return False
    try:
        candidate = Path(text).expanduser().resolve()
    except Exception:
        _log_swallow("REPO-002", "engine/repo_root.py pass-only blanket swallow")
        return True
    return candidate != _LAUNCHED_PROJECT_ROOT.resolve()


# An exported game (``mesh export build``) carries Mesh's engine beside its own files, so its folder is also where the
# engine's source is; its manifest says it is a game, not Mesh's checkout.
EXPORTED_GAME_MARKER = "bundle_manifest.json"


def is_standalone_project_root(root: Path) -> bool:
    """Return True when ``root`` is not the engine source checkout (an exported game, with the engine inside it, is a
    project: it starts its game, not Mesh's project browser)."""
    try:
        resolved = Path(root).expanduser().resolve()
        if resolved != engine_source_root().resolve():
            return True
        return (resolved / EXPORTED_GAME_MARKER).is_file()
    except Exception:
        _log_swallow("REPO-003", "engine/repo_root.py pass-only blanket swallow")
        return True


# A Mesh project's root: what the project browser opens (#910: the one rule every resolver below follows). With
# nothing selected, a packs/ folder that the config.json project above it lists in its ``content_roots`` is that
# project's content, not a project of its own (``_owner``); a selection is honoured as given.
PROJECT_CONFIG = "config.json"
PROJECT_PACKS = "packs"
TOOLING_MARKER = "pyproject.toml"  # a tooling repo (Mesh's checkout, the CLI tests' temporary repos): a root, not a game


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


def _selection(*, strict: bool = False) -> Optional[Path]:
    """The selected project, ``MESH_REPO_ROOT`` (a main-menu switch or a pinned launch sets it), or None when nothing
    is selected. Honoured as given, and never walked up from (#910: the folder above a wrong selection is another
    project's). One that is missing or not a project (nor a tooling repo) is an error: strict raises, else it is logged
    once per value (``log_utils.log_once``: the project browser resolves it every frame) and still the answer, a
    folder holding no project (its config is the defaults, based there)."""
    raw = (os.environ.get("MESH_REPO_ROOT") or "").strip()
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
    from engine.log_utils import log_once  # noqa: PLC0415  # (only for this error: the registry it keeps is process state)

    log_once(f"repo_root.selection:{msg}", msg, logger=_LOG, level=logging.WARNING)
    return folder


def get_repo_root(
    start: Optional[Path] = None,
    *,
    override: Optional[Path] = None,
    strict: bool = False,
) -> Path:
    """The root of the project (or tooling repo) being worked on.

    Priority:
      1) `override` if provided (must be a directory)
      2) the selection, `MESH_REPO_ROOT`, as given (``_selection``: one that is not a project nor a tooling repo is
         an error, strict raises; never a folder above it, #910)
      3) upward-walk from `start` for a project or tooling repo; with no `start`, from the current folder (#910: the
         project worked in, as ``load_config`` reads it), and when that is in none, from this module (Mesh's own
         folder, as before: a checkout's ``user_settings.json``)
      4) fallback to `Path.cwd()`
    Mesh's own bundled files are never found here: ``engine_source_root`` / ``bundled_file``.
    """
    if override is not None:
        candidate = Path(override).expanduser()
        if not candidate.exists() or not candidate.is_dir():
            raise ValueError(f"override repo root is not a directory: {candidate.as_posix()}")
        return candidate.resolve()

    selected = _selection(strict=strict)
    if selected is not None:
        return selected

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


def find_repo_root(start: Optional[Path] = None) -> Optional[Path]:
    """The root of the project (or tooling repo) being worked on, else None: the selection (``MESH_REPO_ROOT``, as
    given: ``_selection``), else the nearest one at or above ``start`` (default: the current folder).

    This is a discovery helper (may return None); use `get_repo_root()` if you
    need a non-optional root with precedence and fallbacks.
    """
    selected = _selection()
    if selected is not None:
        return selected

    return nearest_project_root(start or Path.cwd())
