"""Automated runs never write a person's real Mesh folders.

Mesh keeps per-user data in places derived from ``APPDATA`` / ``XDG_*`` / the home folder: the recent-projects list and
logs (``projects.user_data_dir``), new projects (``default_projects_dir``), an exported game's saves and settings
(``save_runtime.storage.user_data_home``) and the checkout's own ``user_settings.json``. Each has an override variable.
Every one of them asks ``require_override`` before it falls back to the derived place: in an automated run (below)
that fallback raises, naming the variable to set; it never writes the real folder.

An automated run is a process that is not a person's: pytest is loaded or running (a test, and any subprocess it
starts, which inherits ``PYTEST_CURRENT_TEST``); or it marked itself with ``MESH_AUTOMATION=1`` (inherited by its
children). The mark is set by ``GameWindow`` when its window is created hidden (the product never does) and by
``tooling.hidden_windows.no_activate`` (every hidden test and tooling window starts with it).

What this cannot see: a script with no window, no pytest and no override that calls ``engine.projects`` directly. Set
the overrides in such a script (the error names the variable).
"""

from __future__ import annotations

import os
import sys

MARKER = "MESH_AUTOMATION"


class RealUserDataError(RuntimeError):
    """An automated run reached a person's real per-user folder."""


def mark_automation() -> None:
    os.environ[MARKER] = "1"


def is_automation() -> bool:
    return bool(os.environ.get(MARKER) or os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules)


def require_override(variable: str, what: str) -> None:
    """Raise when this is an automated run and ``variable`` (the override of ``what``) is not set."""
    if is_automation() and not (os.environ.get(variable) or "").strip():
        raise RealUserDataError(
            f"{what} would be the real per-user folder in an automated run (pytest, a hidden window or "
            f"{MARKER}=1). Set {variable} to a temporary folder first."
        )
