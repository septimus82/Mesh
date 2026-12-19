"""Compatibility import path; the code lives in :mod:`engine.scene_controller_core` (see ``engine.scene_controller``)."""

from __future__ import annotations

from engine.scene_controller_core import *  # noqa: F401,F403
from engine.scene_controller_core import (  # noqa: F401
    SceneController,
    _apply_scene_state_runtime,
    _build_scene_snapshot_runtime,
    _perform_scene_change_runtime,
    _reload_scene_runtime,
)
