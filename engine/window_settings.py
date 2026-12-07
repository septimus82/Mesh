"""A player's window settings in a game (H9.1 per-player settings): windowed, fullscreen or borderless, and the window
size. Mesh Studio and the editor never apply them (their window is the editor's).

- ``window_mode`` "" (the game's own: config ``fullscreen``), "windowed", "fullscreen" (pyglet's: the whole screen at
  the desktop resolution, no display-mode change) or "borderless" (a borderless window at screen size).
- ``window_size`` None (the game's own size) or a preset [w, h], for a window (not fullscreen or borderless), made to fit
  the screen's work area with its title bar and frame.

At start-up the window is made as chosen (engine.game.GameWindow). Live: windowed <-> fullscreen and the size apply at
once; a window style can't change after the window is made, so choosing borderless (or leaving it) applies at the next
start, and the menu says so.
"""

from __future__ import annotations

import sys
from typing import Any

WINDOW_MODES = ("windowed", "fullscreen", "borderless")
SIZE_PRESETS: tuple[tuple[int, int], ...] = ((1280, 720), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160))
MIN_SIZE = (480, 270)  # GameWindow's minimum size
BORDERLESS = "borderless"


def is_game_window(window: Any) -> bool:
    """Not Mesh Studio's or the editor's window (they keep their own size and mode)."""
    launch_mode = getattr(getattr(window, "engine_config", None), "_mesh_launch_mode", None)
    return launch_mode != "editor" and getattr(window, "studio", None) is None


def screen_size() -> tuple[int, int]:
    import pyglet  # noqa: PLC0415  # (after the engine's arcade import: the DPI mode is already fixed)

    screen = pyglet.display.get_display().get_default_screen()
    return int(screen.width), int(screen.height)


def work_area_and_frame() -> tuple[tuple[int, int], tuple[int, int]]:
    """The primary screen's work area (without the taskbar) and a normal window's frame (title bar and borders), in
    the pixels this process sees (logical when DPI-unaware, the screen's own with native pixels). Elsewhere than
    Windows: the screen, no frame."""
    # ponytail: primary monitor only; per-monitor work area (MonitorFromWindow) when multi-monitor players need it
    if sys.platform != "win32":
        return screen_size(), (0, 0)
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    user32: Any = getattr(ctypes, "windll").user32
    work, frame = wintypes.RECT(), wintypes.RECT()
    if not user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(work), 0):  # SPI_GETWORKAREA
        return screen_size(), (0, 0)
    user32.AdjustWindowRectEx(ctypes.byref(frame), 0x00CF0000, False, 0)  # WS_OVERLAPPEDWINDOW
    return (work.right - work.left, work.bottom - work.top), (frame.right - frame.left, frame.bottom - frame.top)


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


def startup_window(width: int, height: int, fullscreen: bool) -> tuple[int, int, bool, str | None]:
    """The game window as the player last chose it: (width, height, fullscreen, pyglet style or None)."""
    from engine.runtime_settings import RuntimeSettings  # noqa: PLC0415
    from engine.runtime_settings_storage import load_runtime_settings  # noqa: PLC0415

    settings = load_runtime_settings(None, base=RuntimeSettings())
    mode = settings.window_mode
    if mode == "fullscreen":
        return width, height, True, None
    if mode == BORDERLESS:
        return (*screen_size(), False, BORDERLESS)
    if mode == "windowed":
        fullscreen = False
    if settings.window_size is not None and not fullscreen:
        width, height = clamp_size(settings.window_size, *work_area_and_frame())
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
    if mode == "fullscreen" and not window.fullscreen:
        set_fullscreen(True)
    elif mode == "windowed" and window.fullscreen:
        set_fullscreen(False)
    size = getattr(settings, "window_size", None)
    if size is not None and not window.fullscreen:
        width, height = clamp_size(size, *work_area_and_frame())
        if (int(window.width), int(window.height)) != (width, height):
            window.set_size(width, height)


def restart_needed(window: Any, mode: str) -> bool:
    """Whether the chosen mode waits for the next start (borderless chosen, or left, on a live window)."""
    return (mode == BORDERLESS) != (getattr(window, "style", None) == BORDERLESS)
