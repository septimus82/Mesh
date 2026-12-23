from __future__ import annotations

from pathlib import Path
from typing import Any

import engine.optional_arcade as optional_arcade
from engine.logging_tools import get_logger

logger = get_logger(__name__)


def maybe_start_live_bridge(editor: Any) -> None:
    if not _should_start_live_bridge(editor):
        return
    existing = getattr(editor, "live_bridge", None)
    if existing is not None:
        refresh = getattr(existing, "refresh_discovery", None)
        if callable(refresh):
            try:
                refresh()
            except Exception as exc:  # noqa: BLE001  # REASON: discovery refresh must not break an active editor session
                logger.warning("[Editor][LiveBridge] Failed to refresh live session discovery: %s", exc)
        return
    try:
        from engine import project_ownership  # noqa: PLC0415
        from engine.live_session_bridge import EditorLiveSessionBridge  # noqa: PLC0415

        workspace_root = _workspace_root_for_editor(editor)
        # (#462 R2: the hold the launch took on the project, if this editor was launched on it; else the bridge's own)
        held = getattr(getattr(editor, "window", None), "project_ownership", None)
        usable = held is not None and held.held and Path(held.root) == project_ownership.ownership_root(workspace_root)
        bridge = EditorLiveSessionBridge(editor, workspace_root, ownership=held if usable else None)
        bridge.start()
        # A launch that took no hold (F4 in ``mesh play`` with MESH_LEGACY_EDITOR=1): the bridge's is the window's from
        # here, or its own room saves are refused as another editor's. It ends with the bridge (``held_by`` asks).
        if held is None or not held.held:
            editor.window.project_ownership = bridge.ownership
    except Exception as exc:  # noqa: BLE001  # REASON: live bridge startup is optional and must not block editor boot
        logger.warning("[Editor][LiveBridge] Live session bridge unavailable: %s", exc, exc_info=True)
        if getattr(editor, "live_bridge", None) is not None:
            setattr(editor, "live_bridge", None)


def stop_live_bridge(editor: Any) -> None:
    bridge = getattr(editor, "live_bridge", None)
    if bridge is None:
        return
    try:
        stop = getattr(bridge, "stop", None)
        if callable(stop):
            stop()
    except Exception as exc:  # noqa: BLE001  # REASON: bridge shutdown is best-effort during editor teardown
        logger.warning("[Editor][LiveBridge] Failed to stop live session bridge: %s", exc, exc_info=True)
    finally:
        if getattr(editor, "live_bridge", None) is bridge:
            setattr(editor, "live_bridge", None)


def refresh_live_bridge_scene(editor: Any) -> None:
    bridge = getattr(editor, "live_bridge", None)
    if bridge is None:
        return
    refresh = getattr(bridge, "refresh_discovery", None)
    if not callable(refresh):
        return
    try:
        refresh()
    except Exception as exc:  # noqa: BLE001  # REASON: discovery refresh must not break an active editor session
        logger.warning("[Editor][LiveBridge] Failed to refresh live session discovery: %s", exc, exc_info=True)


def _workspace_root_for_editor(editor: Any) -> Path:
    getter = getattr(editor, "_get_repo_root", None)
    if callable(getter):
        return Path(getter()).resolve()
    from engine.repo_root import get_repo_root  # noqa: PLC0415

    return get_repo_root().resolve()


def _should_start_live_bridge(editor: Any) -> bool:
    window = getattr(editor, "window", None)
    if window is None:
        return False
    config = getattr(window, "engine_config", None)
    if getattr(config, "cocreative_live_bridge_enabled", True) is False:
        return False
    if getattr(window, "_mesh_live_bridge_interactive", False) is True:
        return True
    if not optional_arcade.has_arcade():
        return False
    if getattr(optional_arcade.arcade, "__mesh_headless_stub__", False):
        return False
    window_cls = getattr(optional_arcade.arcade, "Window", None)
    if window_cls is None or not isinstance(window, window_cls):
        return False
    return bool(getattr(editor, "active", False))
