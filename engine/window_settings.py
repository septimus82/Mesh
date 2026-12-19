"""A player's window settings in a game (H9.1 per-player settings): windowed, fullscreen or borderless, and the window
size. Mesh Studio and the editor never apply them (their window is the editor's).

- ``window_mode`` "" (the game's own: config ``fullscreen``), "windowed", "fullscreen" (pyglet's: the whole screen at
  the desktop resolution, no display-mode change) or "borderless" (a borderless window at screen size).
- ``window_size`` None (the game's own size) or a preset [w, h], for a window (not fullscreen or borderless), made to fit
  the screen's work area with its title bar and frame.

At start-up the window is made as chosen (engine.game.GameWindow). Live: windowed <-> fullscreen and the size apply at
once; a window style can't change after the window is made, so choosing borderless (or leaving it) applies at the next
start, and the menu says so.

Only a game's own window: ``GameWindow(..., player_window=True)``, as a game's ``main.py`` makes it. Tools (``mesh
perf``, ``mesh trace``, the public runtime API), ``mesh play`` and Studio never pass it: their window is the size asked.
A screen or window call that fails (no display, a driver's refusal) is logged and leaves the window as it is.
"""

from __future__ import annotations

import sys
from typing import Any

from engine.logging_tools import get_logger
from engine.swallowed_exceptions import _log_swallow

_LOG = get_logger("engine.window_settings")
_PLAIN_FAILURES: tuple[type[BaseException], ...] = (OSError, AttributeError, ValueError, RuntimeError, ImportError)

WINDOW_MODES = ("windowed", "fullscreen", "borderless")
SIZE_PRESETS: tuple[tuple[int, int], ...] = ((1280, 720), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160))
MIN_SIZE = (480, 270)  # GameWindow's minimum size
BORDERLESS = "borderless"


def is_studio(window: Any) -> bool:
    """Mesh Studio's or the editor's window, or a Studio play-test (the game runs inside Studio)."""
    launch_mode = getattr(getattr(window, "engine_config", None), "_mesh_launch_mode", None)
    return launch_mode == "editor" or getattr(window, "studio", None) is not None


def is_game_window(window: Any) -> bool:
    """A game's own window (``player_window``), never Studio's or the editor's: the player's window settings apply."""
    return bool(getattr(window, "player_window", False)) and not is_studio(window)


def _failures() -> tuple[type[BaseException], ...]:
    """What a screen or window call can raise: pyglet's window errors (no display, a refused mode), OS and ctypes
    errors, and a headless shim without the call."""
    try:
        from pyglet.window import WindowException  # noqa: PLC0415
    except ImportError:  # (no pyglet: the headless arcade shim)
        _log_swallow("WINS-001", "engine.window_settings: no pyglet, plain failures only")
        return _PLAIN_FAILURES
    return (*_PLAIN_FAILURES, WindowException)


def _failed(tag: str, what: str) -> None:
    _log_swallow(tag, f"engine.window_settings: {what}")
    _LOG.warning("[Mesh][Window] %s failed; the window is left as it is", what, exc_info=True)


def screen_size() -> tuple[int, int] | None:
    """The default screen's size in the pixels this process sees, or None (no display: logged)."""
    try:
        import pyglet  # noqa: PLC0415  # (after the engine's arcade import: the DPI mode is already fixed)

        screen = pyglet.display.get_display().get_default_screen()
        return int(screen.width), int(screen.height)
    except _failures():
        _failed("WINS-002", "reading the screen size")
        return None


def work_area_and_frame() -> tuple[tuple[int, int], tuple[int, int]] | None:
    """The primary screen's work area (without the taskbar) and a normal window's frame (title bar and borders), in
    the pixels this process sees (logical when DPI-unaware, the screen's own with native pixels), or None when that
    can't be read (logged). Elsewhere than Windows: the screen, no frame."""
    # ponytail: primary monitor only; per-monitor work area (MonitorFromWindow) when multi-monitor players need it
    if sys.platform == "win32":
        try:
            import ctypes  # noqa: PLC0415
            from ctypes import wintypes  # noqa: PLC0415

            user32: Any = getattr(ctypes, "windll").user32
            work, frame = wintypes.RECT(), wintypes.RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):  # SPI_GETWORKAREA
                user32.AdjustWindowRectEx(ctypes.byref(frame), 0x00CF0000, False, 0)  # WS_OVERLAPPEDWINDOW
                return ((work.right - work.left, work.bottom - work.top),
                        (frame.right - frame.left, frame.bottom - frame.top))
        except _failures():
            _failed("WINS-003", "reading the work area")
    screen = screen_size()
    return (screen, (0, 0)) if screen is not None else None


def fitted(size: tuple[int, int]) -> tuple[int, int]:
    """``size`` made to fit this screen's work area (as it is when the work area can't be read)."""
    area = work_area_and_frame()
    return clamp_size(size, *area) if area is not None else size


def fits(size: tuple[int, int], work: tuple[int, int], frame: tuple[int, int]) -> bool:
    return size[0] + frame[0] <= work[0] and size[1] + frame[1] <= work[1]


def clamp_size(size: tuple[int, int], work: tuple[int, int], frame: tuple[int, int]) -> tuple[int, int]:
    """``size`` shrunk (keeping its shape) until the window with its frame fits the work area; never below MIN_SIZE."""
    room_w, room_h = work[0] - frame[0], work[1] - frame[1]
    scale = min(1.0, room_w / size[0], room_h / size[1])
    return max(MIN_SIZE[0], round(size[0] * scale)), max(MIN_SIZE[1], round(size[1] * scale))


def size_choices(work: tuple[int, int], frame: tuple[int, int]) -> list[tuple[int, int]]:
    """The presets a window of that size fits the work area at."""
    return [size for size in SIZE_PRESETS if fits(size, work, frame)]


def offered_sizes() -> list[tuple[int, int]]:
    """The presets offered on this screen: those that fit, or all of them when the work area can't be read."""
    area = work_area_and_frame()
    return size_choices(*area) if area is not None else list(SIZE_PRESETS)


def startup_window(width: int, height: int, fullscreen: bool) -> tuple[int, int, bool, str | None]:
    """The game window as the player last chose it: (width, height, fullscreen, pyglet style or None)."""
    from engine.runtime_settings import RuntimeSettings  # noqa: PLC0415
    from engine.runtime_settings_storage import load_runtime_settings  # noqa: PLC0415

    settings = load_runtime_settings(None, base=RuntimeSettings())
    mode = settings.window_mode
    if mode == "fullscreen":
        return width, height, True, None
    if mode == BORDERLESS:
        screen = screen_size()
        if screen is not None:
            return (*screen, False, BORDERLESS)
        fullscreen = False  # (no screen size to cover: an ordinary window, logged)
    if mode == "windowed":
        fullscreen = False
    if settings.window_size is not None and not fullscreen:
        width, height = fitted(settings.window_size)
    return width, height, fullscreen, None


def apply_window_settings(window: Any, settings: Any) -> None:
    """The choices that can change on a live window: windowed <-> fullscreen, and the window's size. Only when they
    change: a window the player resized keeps its size when another setting (a volume) is changed."""
    set_fullscreen = getattr(window, "set_fullscreen", None)
    if not callable(set_fullscreen) or not is_game_window(window):
        return
    mode = getattr(settings, "window_mode", "")
    chosen = (mode, getattr(settings, "window_size", None))
    if getattr(window, "_mesh_window_choice", None) == chosen:
        return
    window._mesh_window_choice = chosen
    if getattr(window, "style", None) == BORDERLESS or mode == BORDERLESS:
        return  # (a window's style is fixed when it is made: the next start)
    try:
        if mode == "fullscreen" and not window.fullscreen:
            set_fullscreen(True)
        elif mode == "windowed" and window.fullscreen:
            set_fullscreen(False)
        size = getattr(settings, "window_size", None)
        if size is not None and not window.fullscreen:
            width, height = fitted(size)
            if (int(window.width), int(window.height)) != (width, height):
                window.set_size(width, height)
    except _failures():
        _failed("WINS-004", f"changing the window ({mode or 'game default'}, {getattr(settings, 'window_size', None)})")


def restart_needed(window: Any, mode: str) -> bool:
    """Whether the chosen mode waits for the next start (borderless chosen, or left, on a live window)."""
    return (mode == BORDERLESS) != (getattr(window, "style", None) == BORDERLESS)
