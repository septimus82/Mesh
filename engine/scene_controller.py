"""Compatibility import path for ``SceneController``; the code lives in :mod:`engine.scene_controller_core`.

A plain re-export: patch or monkeypatch ``engine.scene_controller_core`` (where the code reads its globals), not this
module. ``tests/test_scene_controller_shim_patch_guard.py`` fails on a patch aimed here.
"""

from __future__ import annotations

from engine.scene_controller_core import *  # noqa: F401,F403
from engine.scene_controller_core import (  # noqa: F401
    SceneController,
    _apply_scene_state_runtime,
    _build_scene_snapshot_runtime,
    _perform_scene_change_runtime,
    _reload_scene_runtime,
)
