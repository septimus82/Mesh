"""Automated runs never write a person's real Mesh folders.

Mesh keeps per-user data in places derived from ``APPDATA`` / ``XDG_*`` / the home folder: the recent-projects list and
logs (``user_data_dir``, here since TD3-T3f; ``engine.projects.user_data_dir`` is the same function), new projects
(``projects.default_projects_dir``), an exported game's saves and settings (``save_runtime.storage.user_data_home``) and
a Mesh checkout's own ``user_settings.json``. Each has an override variable (``override(name)``: set and not blank).
Each calls ``require_override`` only when no override is set, about to fall back to the derived place: in an automated
run (below) that raises, naming the variable to set; it never writes the real place.

An automated run is a process that is not a person's: pytest is loaded or running (a test, and any subprocess it
starts that keeps ``PYTEST_CURRENT_TEST``); or it is marked: ``MESH_AUTOMATION`` set to anything but ``0`` or empty,
inherited by its children. The mark is set by ``GameWindow`` when its window is created hidden (the product never
does) and by ``tooling.hidden_windows.no_activate`` (every hidden test and tooling window starts with it).

What this cannot see, and so does not guard: a script with no window, no pytest and no override that calls
``engine.projects`` directly; a write made before any hidden window exists; a hidden plain ``arcade.Window`` made
without ``no_activate`` (the guard hooks ``GameWindow``, not the library); a child whose environment was scrubbed of
``MESH_*`` and ``PYTEST_*`` (set the overrides in it); the visible windows ``tooling/gui_driver.py`` starts (they run
the product as a person does). Set the overrides in such a script: the error names the variable.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

MARKER = "MESH_AUTOMATION"


class RealUserDataError(RuntimeError):
    """An automated run reached a person's real per-user place."""


def mark_automation() -> None:
    os.environ[MARKER] = "1"


def is_automation() -> bool:
    return (os.environ.get(MARKER, "").strip() not in ("", "0")
            or bool(os.environ.get("PYTEST_CURRENT_TEST")) or "pytest" in sys.modules)


def override(variable: str) -> str:
    """The override ``variable`` gives, or "" (unset or blank)."""
    return (os.environ.get(variable) or "").strip()


def require_override(variable: str, what: str) -> None:
    """The caller has no override and is about to use the derived place for ``what``: refuse in an automated run."""
    if is_automation():
        kind = "a file" if variable.endswith("_PATH") else "a folder"
        raise RealUserDataError(
            f"{what} would be written in an automated run (pytest, a hidden window or {MARKER}) with no override. "
            f"Set {variable} to {kind} in a temporary folder first."
        )


def user_data_dir() -> Path:
    """Where Mesh keeps per-user data (recent projects, logs): never inside the engine folder.

    ``MESH_USER_DIR`` overrides it (tests use a temporary one).
    """
    if override("MESH_USER_DIR"):
        return Path(override("MESH_USER_DIR"))
    require_override("MESH_USER_DIR", "Mesh's user data folder (recent projects, logs)")
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.environ.get("XDG_CONFIG_HOME")
    return Path(base) / "Mesh" if base else Path.home() / ".mesh"
