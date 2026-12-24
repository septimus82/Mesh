"""Which Mesh this is: its version, its own git commit, and the Python, arcade, pyglet and system it runs on.

``about`` is the one place that says it: ``mesh --version``, ``mesh doctor`` and the game's and Studio's log show
``about_line``. What can't be known is ``unknown``, never a guess. No line holds a path or a name.

The commit is the engine's own, whatever folder Mesh was started in (``engine_state``). It is read from git's files, so
a game's start runs no git (a process start each time) and a PC without git still knows it.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

_VERSION_RE = re.compile(r'^ENGINE_VERSION\s*=\s*"([^"]+)"\s*$', re.MULTILINE)
_SHA_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_MESH_RE = re.compile(r'^name\s*=\s*"mesh-engine"\s*$', re.MULTILINE)
_LOGGED = "engine.version_info.about"
_MANIFEST = "bundle_manifest.json"  # an exported game's mark (engine.repo_root.EXPORTED_GAME_MARKER, a higher layer)

UNKNOWN = "unknown"
GIT_SECONDS = 5.0  # all of one question's git calls together: a git that hangs costs this once, then "unknown"
CACHE_DIRS = ("__pycache__", ".pytest_cache", ".mypy_cache")
_git_until: ContextVar[float | None] = ContextVar("mesh_git_until", default=None)


def get_version_file_path() -> Path:
    """Return the canonical version source file."""
    return Path(__file__).resolve().parents[1] / "engine" / "version.py"


def read_tool_version(path: Path | None = None) -> str:
    """Read the version directly from the canonical file (cache-safe)."""
    version_path = path or get_version_file_path()
    try:
        text = version_path.read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    matches = _VERSION_RE.findall(text)
    if len(matches) != 1:
        return "unknown"
    return str(matches[0]).strip() or "unknown"


def get_tool_version() -> str:
    """Return the canonical Mesh tool version string."""
    return read_tool_version()


# --------------------------------------------------------------------- git
@contextmanager
def git_limit() -> Iterator[None]:
    """The git calls inside share one ``GIT_SECONDS`` (an outer ``git_limit``'s, when there is one)."""
    token = _git_until.set(_git_until.get() or time.monotonic() + GIT_SECONDS)
    try:
        yield
    finally:
        _git_until.reset(token)


def run_git(folder: Path, *args: str) -> str | None:
    """What ``git <args>`` prints in ``folder``, or None (no git, no repository, an error, no time left: ``git_limit``).
    A git hook's own ``GIT_DIR`` and the like don't send it to another repository, and it takes no lock there."""
    until = _git_until.get()
    seconds = GIT_SECONDS if until is None else until - time.monotonic()
    if seconds <= 0:
        return None
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    try:
        done = subprocess.run(["git", "--no-optional-locks", *args], cwd=folder, env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=seconds)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


@git_limit()
def git_state(folder: Path, *, without: Iterable[Path] = ()) -> tuple[str | None, bool | None]:
    """The commit that holds ``folder``, and whether anything in ``folder``, but for the paths ``without``, differs from
    it. (None, None) outside git, and for a folder a repository around it doesn't track (that commit says nothing about
    it)."""
    found = run_git(folder, "rev-parse", "HEAD", "HEAD:./")
    if found is None:
        return None, None
    top = folder.resolve()
    left_out = [p.relative_to(top).as_posix() for p in (path.resolve() for path in without) if p.is_relative_to(top)]
    status = run_git(folder, "status", "--porcelain", "--untracked-files=all", "--", ".",
                     *(f":(exclude,literal){path}" for path in left_out))
    return found.split()[0], None if status is None else bool(status)


def _head_commit(root: Path) -> str | None:
    """The commit checked out in ``root``, read from its ``.git`` (a folder, or a worktree's or submodule's file)."""
    try:
        git_dir = root / ".git"
        if git_dir.is_file():
            git_dir = root / git_dir.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.removeprefix("ref:").strip()
            common = git_dir / "commondir"  # (a worktree's branches are the main checkout's)
            refs = git_dir / common.read_text(encoding="utf-8").strip() if common.is_file() else git_dir
            if (refs / ref).is_file():
                head = (refs / ref).read_text(encoding="utf-8").strip()
            else:
                packed = (refs / "packed-refs").read_text(encoding="utf-8").splitlines()
                head = next((line.split()[0] for line in packed if line.endswith(f" {ref}")), "")
    except (OSError, ValueError):
        return None
    return head if _SHA_RE.fullmatch(head) else None


# --------------------------------------------------------------------- the engine
def engine_root() -> Path:
    """The folder that holds this ``engine`` package."""
    return Path(__file__).resolve().parents[1]


def is_mesh_checkout(root: Path) -> bool:
    """Whether ``root`` is the top of a git checkout of Mesh: not a pip install, an exported game, or an ``engine``
    folder copied into another project's repository (whose commit isn't Mesh's)."""
    if (root / _MANIFEST).is_file() or not (root / ".git").exists():
        return False
    try:
        return bool(_MESH_RE.search((root / "pyproject.toml").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return False


def is_cache(rel_path: str) -> bool:
    """Whether an export leaves a file of the engine's folder out (``engine.tooling.export_bundle`` asks this): only
    caches. Everything else there ships, also what git ignores."""
    return rel_path.endswith((".pyc", ".pyo")) or any(part in CACHE_DIRS for part in rel_path.split("/")[:-1])


def _changed(root: Path) -> bool | None:
    """Whether what ``root`` ships differs from its commit (None: git didn't say). A file git ignores is no change to
    git, but an export copies it, so it is one here."""
    shipped = _shipped(root)
    status = run_git(root, "status", "--porcelain", "--", *shipped)
    if status is None or status:
        return None if status is None else True
    ignored = run_git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--", *shipped)
    return None if ignored is None else any(path and not is_cache(path) for path in ignored.split("\0"))


def _shipped(root: Path) -> list[str]:
    """What of a Mesh checkout can end up in a build or a wheel: the packages, and the data files ``pyproject.toml``
    lists. Notes, tests, tools and a game kept in the checkout can't."""
    import tomllib  # noqa: PLC0415  # (a game's start never needs it)

    try:
        listed = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["data-files"]
        data = [str(path) for paths in listed.values() for path in paths]
    except (OSError, ValueError, KeyError):
        data = []
    return ["engine", "mesh_cli", "mesh_net", "pyproject.toml", *data]


def engine_state(root: Path | None = None, *, check_changes: bool = True) -> tuple[str | None, str]:
    """The engine's own commit (None: unknown), and whether what it ships (``_shipped``) had uncommitted changes:
    ``yes``, ``no``, ``unknown`` or ``not checked`` (``check_changes=False``: only git can say, and a game's start
    doesn't run it).

    A checkout's is its own; an exported game's is the one its manifest names; anything else is unknown."""
    root = root or engine_root()
    manifest = root / _MANIFEST
    if manifest.is_file():
        try:
            made_with = json.loads(manifest.read_text(encoding="utf-8")).get("provenance") or {}
            commit, dirty = str(made_with.get("git_commit")), made_with.get("git_dirty")
        except (OSError, ValueError, AttributeError):
            return None, UNKNOWN
        return (commit if _SHA_RE.fullmatch(commit) else None), "yes" if dirty is True else "no" if dirty is False else UNKNOWN
    commit_here = _head_commit(root) if is_mesh_checkout(root) else None
    if commit_here is None:
        return None, UNKNOWN
    if not check_changes:
        return commit_here, "not checked"
    changed = _changed(root)
    return commit_here, UNKNOWN if changed is None else "yes" if changed else "no"


def _package_version(name: str) -> str:
    """The version of ``name``: the imported module's own (in a game it is loaded, and asking pip's records takes a
    tenth of a second), else the installed package's."""
    module = sys.modules.get(name)
    for attribute in ("__version__", "version"):
        value = getattr(module, attribute, None)
        if isinstance(value, str) and value:
            return value
    from importlib import metadata  # noqa: PLC0415

    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return UNKNOWN


def _system() -> str:
    """The operating system. Not ``platform.platform()``: on Windows it asks WMI, which takes a tenth of a second."""
    windows = getattr(sys, "getwindowsversion", None)
    if windows is None:
        return f"{platform.system()} {platform.release()}".strip() or UNKNOWN
    v = windows()
    name = "Windows 11" if v.product_type == 1 and v.build >= 22000 else "Windows"  # (11 still calls itself 10.0)
    return f"{name} ({v.major}.{v.minor}.{v.build})"


def about(*, check_changes: bool = True) -> dict[str, str]:
    """Which Mesh this is, and what it runs on."""
    commit, changes = engine_state(check_changes=check_changes)
    return {"version": get_tool_version(), "commit": commit or UNKNOWN, "uncommitted_changes": changes,
            "python": platform.python_version(), "arcade": _package_version("arcade"),
            "pyglet": _package_version("pyglet"), "system": _system()}


def about_line(facts: dict[str, str]) -> str:
    """``about`` on one line."""
    commit = facts["commit"]
    if commit != UNKNOWN:
        commit = f"{commit[:12]} (uncommitted changes: {facts['uncommitted_changes']})"
    return (f"Mesh Engine {facts['version']}, commit {commit}, Python {facts['python']}, arcade {facts['arcade']}, "
            f"pyglet {facts['pyglet']}, {facts['system']}")


# --------------------------------------------------------------------- the log
def log_about() -> None:
    """``about_line`` in the log, once a process: a game's or Studio's first line. Runs no git."""
    from engine.log_utils import get_log_once_count, get_logger, log_once  # noqa: PLC0415  # (the CLI needs no log)

    if not get_log_once_count(_LOGGED):
        log_once(_LOGGED, f"[Mesh] {about_line(about(check_changes=False))}", logger=get_logger("engine.version_info"))


def log_graphics(gl_context: Any) -> None:
    """The graphics card and driver of a window's OpenGL context, in the log (nothing without a real window). A driver
    that fails to say is no reason to stop a start: ``unknown``."""
    if not hasattr(gl_context, "get_info"):
        return
    from pyglet.gl import GLException  # noqa: PLC0415  # (a context: pyglet is loaded)

    from engine.log_utils import get_logger  # noqa: PLC0415
    from engine.swallowed_exceptions import _log_swallow  # noqa: PLC0415

    try:
        info = gl_context.get_info()
        said = [info.get_vendor(), info.get_renderer(), info.get_version_string()]
    except (GLException, OSError, ValueError):
        _log_swallow("VERSION-001", "engine.version_info: the graphics driver didn't say what it is")
        said = [None, None, None]
    get_logger("engine.version_info").info("[Mesh] Graphics: %s, %s, OpenGL %s", *(text or UNKNOWN for text in said))
