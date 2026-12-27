"""Win32 process DPI bootstrap.

Windows DPI awareness is set once per process. Pyglet forces per-monitor DPI
awareness at import time; calling ``set_process_dpi_unaware()`` before the
first ``import pyglet`` / ``import arcade`` keeps Mesh DPI-unaware so logical
window coordinates match the framebuffer on every monitor (#304). Windows then
bitmap-stretches the window on a scaled display (125%: a 1920x1080 game is
drawn at 2400x1350, soft).

Native pixels (opt-in, games only): a game's own entry point calls
``set_game_dpi_mode()`` instead. When ``MESH_NATIVE_PIXELS=1`` is set, or the
game's ``config.json`` has ``"native_pixels": true`` (``MESH_NATIVE_PIXELS=0``
turns it off whatever the config says), the process is made per-monitor DPI
aware and pyglet's ``dpi_scaling`` is set to ``"real"`` once arcade has set its
own ``"stretch"`` (``engine.optional_arcade``). The window's size is then its
framebuffer's, in the screen's own pixels, as the engine sees it when
DPI-unaware: nothing is stretched, so a 1920x1080 game is 1920x1080 on screen
(UI drawn in pixels looks smaller on a scaled display). Windows only; elsewhere
the setting does nothing. Mesh Studio and the editor never call
``set_game_dpi_mode()`` and refuse to open in a native-pixels process
(``engine.game_launch.launch_editor``).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, cast

NATIVE_PIXELS_ENV = "MESH_NATIVE_PIXELS"
NATIVE_PIXELS_KEY = "native_pixels"

# (DPI_AWARENESS_CONTEXT, PROCESS_DPI_AWARENESS) pairs: SetProcessDpiAwarenessContext, else SetProcessDpiAwareness
_UNAWARE = (-1, 0)
_PER_MONITOR_AWARE = (-4, 2)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, PROCESS_PER_MONITOR_DPI_AWARE

_applied = False
_native = False


def _win32_set_awareness(context: int, process_awareness: int) -> bool:
    """Set the process's DPI awareness; whether Windows took it (it refuses once awareness is set)."""
    from engine.swallowed_exceptions import _log_swallow

    try:
        import ctypes  # (here, not at the top: every engine import reaches this module, a web build too)
    except ImportError:  # (a Python without ctypes, e.g. CPython-wasm: nothing to set)
        _log_swallow("DPI-002", "engine.dpi_bootstrap: no ctypes")
        return False
    try:
        ctypes_module = cast(Any, ctypes)
        user32 = ctypes_module.windll.user32
        set_context = getattr(user32, "SetProcessDpiAwarenessContext", None)
        if set_context is not None and set_context(ctypes.c_void_p(context)):
            return True

        shcore = ctypes_module.windll.shcore
        set_awareness = getattr(shcore, "SetProcessDpiAwareness", None)
        return set_awareness is not None and set_awareness(process_awareness) == 0
    except (AttributeError, OSError, ctypes.ArgumentError):  # (no windll / no such API / a refused argument: an
        # old or unusual Windows; the caller decides)
        _log_swallow("DPI-001", "engine.dpi_bootstrap: DPI awareness call unavailable")
        return False


def set_process_dpi_unaware() -> None:
    """Mark the Mesh process DPI-unaware on Windows; no-op elsewhere."""
    global _applied
    if _applied:
        return
    _applied = True
    if sys.platform != "win32":
        return
    _win32_set_awareness(*_UNAWARE)


def native_pixels_requested(config_path: str | Path = "config.json") -> bool:
    """``MESH_NATIVE_PIXELS`` ("1" on, "0" off), else the game's ``config.json`` ``native_pixels`` (read raw: this runs
    before the engine, and its config loader, may be imported)."""
    env = os.environ.get(NATIVE_PIXELS_ENV, "").strip()
    if env:
        return env == "1"
    try:
        raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(raw, dict) and raw.get(NATIVE_PIXELS_KEY) is True


def set_game_dpi_mode(config_path: str | Path = "config.json") -> bool:
    """A game's entry point (``main.py``), before pyglet or arcade is imported: native pixels when asked for
    (Windows), else DPI-unaware as always. True when native pixels are on. Never called by Studio or the editor.
    The first engine call of every such ``main.py``, so a game with no console gets its log and its box here too: whatever
    fails from now on says so (#918; ``load_config``, for a ``main.py`` older than this call)."""
    global _applied, _native
    if sys.platform == "win32":  # (not in a web build: engine.startup_errors needs ctypes)
        from engine.startup_errors import install_no_console_reporting

        install_no_console_reporting()
    if (not _applied and sys.platform == "win32" and "pyglet" not in sys.modules
            and native_pixels_requested(config_path)):
        _applied = True
        _native = _win32_set_awareness(*_PER_MONITOR_AWARE)
        if not _native:  # (Windows refused: the game runs DPI-unaware, as always)
            _win32_set_awareness(*_UNAWARE)
        return _native
    set_process_dpi_unaware()
    return _native


def native_pixels_active() -> bool:
    return _native


def apply_pyglet_dpi_scaling(pyglet_module: Any) -> None:
    """After ``import arcade`` (which sets ``"stretch"``), before any window: ``"real"`` in a native-pixels game, so
    window size, framebuffer and mouse coordinates are all the screen's pixels."""
    if _native:
        pyglet_module.options.dpi_scaling = "real"
