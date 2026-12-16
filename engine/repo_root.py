from __future__ import annotations

import logging
import sysconfig
from pathlib import Path
from typing import Optional, cast

from engine import project_context
from engine.project_context import deselect, select
from engine.swallowed_exceptions import _log_swallow

from .logging_tools import get_logger

_LOG = get_logger("engine.repo_root")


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
    """Pin the launched game project root for standalone runs: ``project_context.select(source="launch")``, then the
    path caches reset and, given one, the config pinned."""
    resolved = select(root, source="launch")

    from engine.paths import pin_config, reset_path_caches  # noqa: PLC0415

    reset_path_caches()
    if config is not None:
        from engine.config import EngineConfig  # noqa: PLC0415

        pin_config(cast(EngineConfig, config))

    return resolved


def clear_launched_project_root() -> None:
    """Alias of ``project_context.deselect``: clear the pinned launch root (tests/tooling)."""
    deselect()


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


# The project-root rule moved to ``engine.project_context`` (TD3-T2a-1). These names are its aliases, for the public
# API and the callers that import them from here.
PROJECT_CONFIG = project_context.PROJECT_CONFIG
PROJECT_PACKS = project_context.PROJECT_PACKS
TOOLING_MARKER = project_context.TOOLING_MARKER
_owner = project_context._owner
_is_root = project_context._is_root
_walk_up_for_markers = project_context._walk_up_for_markers


def report_bad_selection(message: str) -> None:
    """Log a bad ``MESH_REPO_ROOT`` once per value (``log_utils.log_once``: the project browser resolves it every
    frame). The engine's callers pass this to ``project_context``, which imports no logging helper."""
    from engine.log_utils import log_once  # noqa: PLC0415  # (only for this error: the registry it keeps is process state)

    log_once(f"repo_root.selection:{message}", message, logger=_LOG, level=logging.WARNING)


def _selection(*, strict: bool = False) -> Optional[Path]:
    return project_context.selection(strict=strict, report=report_bad_selection)


def is_project_root(path: str | Path) -> bool:
    """Alias of ``project_context.is_project_root``."""
    return project_context.is_project_root(path)


def project_of(path: str | Path) -> Path | None:
    """Alias of ``project_context.project_of``: the project ``path`` is in, else None; never the current folder's."""
    return project_context.project_of(path)


def nearest_project_root(start: Path) -> Optional[Path]:
    """Alias of ``project_context.nearest_project_root``: for a caller that was given a folder (the environment's
    selection must not replace it, #917 D1)."""
    return project_context.nearest_project_root(start)


def get_repo_root(start: Optional[Path] = None, *, override: Optional[Path] = None, strict: bool = False) -> Path:
    """Alias of ``project_context.current``: the root of the project (or tooling repo) being worked on (precedence:
    that module's docstring)."""
    return project_context.current(start, override=override, strict=strict, report=report_bad_selection)


def find_repo_root(start: Optional[Path] = None) -> Optional[Path]:
    """Alias of ``project_context.find``: that root, else None (a discovery helper)."""
    return project_context.find(start, report=report_bad_selection)


def get_launched_project_root() -> Path | None:
    """Alias of ``project_context.get_launched``: the pinned standalone launch root, if any."""
    return project_context.get_launched()


def launched_project_root_blocks_switch(target: str) -> bool:
    """Alias of ``project_context.blocks_switch``: whether ``target`` would switch away from a pinned launch root."""
    return project_context.blocks_switch(target)
