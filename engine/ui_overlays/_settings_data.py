"""What the title and pause menus share of their settings page: the rows, their choices, and keeping what was chosen."""

from __future__ import annotations

from typing import Any

from ..runtime_settings import ensure_runtime_settings
from ..runtime_settings_storage import save_runtime_settings
from ..ui_element import UIElement

SETTINGS_ROWS: tuple[tuple[str, str, str], ...] = (
    ("music_volume", "Music Volume", "slider"),
    ("sfx_volume", "SFX Volume", "slider"),
    ("ambience_volume", "Ambience Volume", "slider"),  # rain, wind, water, birds (Milestone 21B)
    ("fog_enabled", "Fog", "toggle"),
    ("reduced_flicker", "Calmer Flickering", "toggle"),  # gentler flicker, no stutter (accessibility)
    ("window_mode", "Window", "choice"),  # engine.window_settings: a game's own window only
    ("window_size", "Window Size", "choice"),
    ("text_scale", "Text Size", "choice"),
    ("back", "Back", "action"),
)
_WINDOW_ROWS = ("window_mode", "window_size")
TEXT_SCALES = (0.75, 1.0, 1.25, 1.5, 2.0)


CONTROLS_ROW = ("controls", "Controls", "action")


def settings_rows(window: Any, *, controls: bool = False) -> tuple[tuple[str, str, str], ...]:
    """The rows this window's menu shows: the window rows only in a game's own window (``player_window``), no
    Text Size in Mesh Studio or its play-tests (Studio's text is its own), and Controls above Back where there are keys
    to change (``controls``)."""
    from ..window_settings import is_game_window, is_studio  # noqa: PLC0415

    hidden: set[str] = set() if is_game_window(window) else set(_WINDOW_ROWS)
    if is_studio(window):
        hidden.add("text_scale")
    rows = tuple(row for row in SETTINGS_ROWS if row[0] not in hidden)
    return (*rows[:-1], CONTROLS_ROW, rows[-1]) if controls else rows


def _choices(window: Any, key: str) -> list[tuple[Any, str]]:
    from .. import window_settings as ws  # noqa: PLC0415

    if key == "window_mode":
        return [(mode, mode.capitalize()) for mode in ws.WINDOW_MODES]
    if key == "window_size":
        sizes = ws.offered_sizes()
        return [(None, "Game Default")] + [(size, f"{size[0]} x {size[1]}") for size in sizes]
    if key == "text_scale":
        return [(scale, f"{int(round(scale * 100))}%") for scale in TEXT_SCALES]
    return []


def _current(window: Any, settings: Any, key: str) -> Any:
    value = getattr(settings, key, None)
    if key == "window_mode" and not value:
        return "fullscreen" if getattr(window, "fullscreen", False) else "windowed"
    if key == "text_scale":
        value = float(value if value is not None else 1.0)
        return min(TEXT_SCALES, key=lambda scale: abs(scale - value))
    return value


def choice_text(window: Any, settings: Any, key: str) -> str:
    """The choice row's value as shown (a mode that waits for the next start says so)."""
    from ..window_settings import restart_needed  # noqa: PLC0415

    current = _current(window, settings, key)
    if key == "window_size":  # (a size kept from a bigger screen is shown as kept: it is shrunk to fit when applied)
        return "Game Default" if current is None else f"{current[0]} x {current[1]}"
    label = next((text for value, text in _choices(window, key) if value == current), "")
    if key == "window_mode" and restart_needed(window, str(current)):
        label += " (next start)"
    return label


def cycle_choice(window: Any, settings: Any, key: str, step: int) -> None:
    """Move a choice row ``step`` options on (wrapping)."""
    values = [value for value, _text in _choices(window, key)]
    if not values:
        return
    current = _current(window, settings, key)
    index = values.index(current) if current in values else -1 if step > 0 else 0
    setattr(settings, key, values[(index + step) % len(values)])


def toast_settings_saved(window: Any) -> None:
    """Tell the player their settings were kept: once while that message shows, not once a slider step (Milestone
    21B.1: five presses of LEFT made five "UI_SETTINGS_SAVED" toasts)."""
    _toast_once(window, "UI_SETTINGS_SAVED")


def toast_settings_not_saved(window: Any) -> None:
    """Tell the player their settings could not be kept (H9.1: never "saved" when they weren't), the same way."""
    _toast_once(window, "UI_SETTINGS_NOT_SAVED")


def _toast_once(window: Any, key: str) -> None:
    from ..i18n import tr  # noqa: PLC0415

    hud = getattr(window, "player_hud", None)
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if not callable(enqueue):
        return
    text = tr(key)
    showing = getattr(hud, "active_toasts", None)
    if callable(showing) and text in showing():
        return
    enqueue(text, seconds=2.0)


class SettingsMenu(UIElement):
    """A menu with a settings page."""

    def _runtime_settings(self) -> Any:
        return ensure_runtime_settings(self.window)

    def _save_runtime_settings(self) -> None:
        saved = save_runtime_settings(getattr(self.window, "runtime_settings_path", None), self._runtime_settings())
        if saved:
            toast_settings_saved(self.window)
        else:
            toast_settings_not_saved(self.window)
