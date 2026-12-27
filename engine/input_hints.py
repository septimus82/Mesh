"""Input hint helpers for UI surfaces."""

from __future__ import annotations

from typing import Iterable

from engine.paths import on_project_changed

_GAMEPAD_HINTS: dict[str, str] = {
    "interact": "A",
    "interact_next": "RB",
    "toggle_help": "B",
    "attack": "X",
    "show_inventory": "Y",
    "pause_menu": "Start",
}

_DEFAULT_KEYBOARD_HINTS: dict[str, str] = {
    "interact": "E",
    "interact_next": "R",
    "attack": "Space",
    "pause_menu": "Esc",
    "toggle_help": "H",
    "show_inventory": "Tab",
}

_KEYBOARD_HINTS: dict[str, str] = {}

# The keys the player chose (Settings, Controls: engine.settings.SavedKeys), as {action: key code}. A text or a panel
# with a key written into it asks here, and is as written while the player changed nothing.
_OWN_KEYS: dict[str, int] = {}


def set_own_keys(keys: dict[str, int]) -> None:
    _OWN_KEYS.clear()
    _OWN_KEYS.update(keys)


def own_keys() -> dict[str, int]:
    return dict(_OWN_KEYS)


def key_text(action: str, written: str) -> str:
    """The player's own key for ``action`` in words, else ``written``."""
    if action not in _OWN_KEYS:
        return written
    from engine.input_runtime.bindings import key_words  # noqa: PLC0415

    return key_words(_OWN_KEYS[action]) or written


def is_key_of(action: str, key: int, *written: int) -> bool:
    """Whether ``key`` is the player's own key for ``action``, or one of ``written`` while it is unchanged."""
    return key == _OWN_KEYS[action] if action in _OWN_KEYS else key in written


@on_project_changed
def clear_keyboard_hints() -> None:
    """Another project binds its own keys (an action it leaves unbound showed the last project's key: #719)."""
    _KEYBOARD_HINTS.clear()
    _OWN_KEYS.clear()


def _format_key_label(label: str) -> str:
    text = str(label or "").strip()
    if not text:
        return ""
    if text.isupper():
        return text.title()
    return text


def set_keyboard_hints(bindings: dict[str, Iterable[str]] | None) -> None:
    """Update keyboard hints from a bindings snapshot."""
    if not isinstance(bindings, dict):
        return
    for action, keys in bindings.items():
        if isinstance(keys, str):
            keys = [keys]
        if not isinstance(keys, Iterable):
            continue
        for key in keys:
            label = _format_key_label(str(key))
            if label:
                _KEYBOARD_HINTS[str(action)] = label
                break


def get_action_hint(action: str, input_source: str) -> str:
    """Return a short hint label for the given action/source."""
    action = str(action or "")
    source = str(input_source or "").strip().lower()
    if source == "gamepad":
        return _GAMEPAD_HINTS.get(action, "")
    hint = key_text(action, _KEYBOARD_HINTS.get(action, ""))
    if hint:
        return hint
    return _DEFAULT_KEYBOARD_HINTS.get(action, "")
