"""Helpers for translating human-readable key names to Arcade key codes."""

from __future__ import annotations

from typing import Callable, Dict, Iterable, Set

import engine.optional_arcade as optional_arcade
from engine.input import InputManager

ACTION_SHOW_CHARACTER = "show_character"

# Default actions the engine expects to exist.
DEFAULT_ACTIONS: tuple[str, ...] = (
    "move_up",
    "move_down",
    "move_left",
    "move_right",
    "interact",
    "interact_next",
    "attack",
    "show_quests",
    "show_inventory",
    ACTION_SHOW_CHARACTER,
    "toggle_editor",
    "toggle_help",
    "toggle_inspector",
    "pause_menu",
    "editor_dialogue",
    "editor_animation",
    "editor_tile",
    "editor_lights",
)

# The actions a player uses, in the order and words of the Controls page (Settings); it shows those the game gives a
# key. Not here: the developers' and the old editor's.
PLAYER_ACTIONS: dict[str, str] = {
    "move_up": "Walk up",
    "move_down": "Walk down",
    "move_left": "Walk left",
    "move_right": "Walk right",
    "interact": "Talk / use",
    "interact_next": "Next in reach",
    "attack": "Attack",
    "show_inventory": "Inventory",
    "show_quests": "Quest Log",
    ACTION_SHOW_CHARACTER: "Character",
    "toggle_help": "Help",
    "toggle_inspector": "Inspector",
    "pause_menu": "Pause",
    "quick_save": "Quick save",
    "quick_load": "Quick load",
}
# Shown there, not changeable: their usual key does them whatever is bound (input_dispatch, the key router).
FIXED_ACTIONS = ("pause_menu", "quick_save", "quick_load")
# Give their key up to an action the player puts on it: what E reaches next (as R always did), and the overlays of a
# developer launch.
YIELDING_ACTIONS = ("interact_next", "toggle_variant_picker", "toggle_dev_browser")
# Keys no action can have, beside the router's own (``taken_keys``): what input_dispatch.on_key_press takes before the
# bindings, Enter (the menus' key) and the keys that only change or lock others.
_ENGINE_KEYS = ("ESCAPE", "GRAVE", "INSERT", "F3", "F4", "F6", "F7", "F8", "F12", "ENTER", "RETURN", "NUM_ENTER",
                "LCTRL", "RCTRL", "LALT", "RALT", "LMETA", "RMETA", "LWINDOWS", "RWINDOWS", "LCOMMAND", "RCOMMAND",
                "LOPTION", "ROPTION", "CAPSLOCK", "NUMLOCK", "SCROLLLOCK", "PRINT", "MENU")

_KEY_NAME_TO_CODE: Dict[str, int] | None = None
_CODE_TO_NAME: Dict[int, str] | None = None
_KEY_MAPS_SOURCE: object | None = None


def _ensure_key_maps(arcade_module=optional_arcade.arcade) -> tuple[Dict[str, int], Dict[int, str]]:
    """Build and cache key name <-> code lookups from ``arcade_module.key``.

    The cache is keyed to the key module it was built from: arcade_fallback has a
    much smaller key table, and a map cached from it must not answer for real arcade.
    """
    global _KEY_NAME_TO_CODE, _CODE_TO_NAME, _KEY_MAPS_SOURCE
    source = arcade_module.key
    if _KEY_NAME_TO_CODE is not None and _CODE_TO_NAME is not None and _KEY_MAPS_SOURCE is source:
        return _KEY_NAME_TO_CODE, _CODE_TO_NAME

    name_to_code: Dict[str, int] = {}
    code_to_name: Dict[int, str] = {}
    for name, value in arcade_module.key.__dict__.items():
        if not name.isupper():
            continue
        if not isinstance(value, int):
            continue
        code = int(value)
        name_to_code[name] = code
        previous = code_to_name.get(code)
        if previous is None or previous.startswith("MOD_"):
            code_to_name[code] = name

    _KEY_NAME_TO_CODE = name_to_code
    _CODE_TO_NAME = code_to_name
    _KEY_MAPS_SOURCE = source
    return name_to_code, code_to_name


def key_name_to_code(
    key_name: str,
    *,
    warn: Callable[[str], None] | None = None,
    arcade_module=optional_arcade.arcade,
) -> int | None:
    """Convert a string name like 'SPACE' to an optional_arcade.arcade key code."""
    name_to_code, _ = _ensure_key_maps(arcade_module)
    cleaned = str(key_name or "").strip().upper()
    if not cleaned:
        return None
    code = name_to_code.get(cleaned)
    if code is None and warn is not None:
        warn(f"Unknown key name '{key_name}'")
    return code


def key_code_to_name(key_code: int, *, arcade_module=optional_arcade.arcade) -> str:
    """Convert a raw key code back into its canonical name."""
    _, code_to_name = _ensure_key_maps(arcade_module)
    return code_to_name.get(int(key_code), str(key_code))


def key_words(key_code: int, *, arcade_module=optional_arcade.arcade) -> str:
    """A key as a player reads it: "E", "1", "Space", "Left Shift"; "" for a key without a name."""
    code = int(key_code)
    if 0x21 <= code <= 0x7E:  # (letters, digits and signs: their code is the character's)
        return chr(code).upper()
    name = _ensure_key_maps(arcade_module)[1].get(code, "").removeprefix("MOTION_")
    if name == "ESCAPE":
        return "Esc"
    if name[1:] in ("SHIFT", "CTRL", "ALT"):
        name = {"L": "LEFT ", "R": "RIGHT "}[name[0]] + name[1:]
    return name.replace("_", " ").title()


def taken_keys(*, arcade_module=optional_arcade.arcade) -> set[int]:
    """The keys the engine keeps for itself: an action bound to one would never hear it, or do two things at once.
    (Compared with the dispatcher's branches in tests/test_controls_page.py.)"""
    from .capture_key_router_model import SCOPE_GLOBAL, build_route_table  # noqa: PLC0415

    keys = {int(route.combo.key) for route in build_route_table()
            if route.scope == SCOPE_GLOBAL and not route.combo.mods and route.action_id != "capture.interact.primary"}
    return keys | {code for name in _ENGINE_KEYS if (code := key_name_to_code(name, arcade_module=arcade_module)) is not None}


def parse_bindings_config(
    bindings: dict[str, Iterable[str]] | None,
    *,
    warn: Callable[[str], None] | None = None,
    arcade_module=optional_arcade.arcade,
) -> dict[str, list[int]]:
    """
    Parse a config input_bindings map into InputManager-friendly codes.

    Unknown key names are ignored with an optional warning callback.
    """
    if not isinstance(bindings, dict):
        return {}

    parsed: dict[str, list[int]] = {}
    for action, names in bindings.items():
        if isinstance(names, str):
            names = [names]
        if not isinstance(names, Iterable):
            continue
        codes: list[int] = []
        for name in names:
            code = key_name_to_code(name, warn=warn, arcade_module=arcade_module)
            if code is not None:
                codes.append(code)
        if codes:
            parsed[str(action)] = codes
    return parsed


def apply_config_bindings(
    manager: InputManager,
    bindings: dict[str, Iterable[str]] | None,
    *,
    warn: Callable[[str], None] | None = None,
    arcade_module=optional_arcade.arcade,
) -> bool:
    """Apply parsed bindings to the manager; return True if any applied."""
    parsed = parse_bindings_config(bindings, warn=warn, arcade_module=arcade_module)
    if not parsed:
        return False
    parsed_iter: dict[str, Iterable[int]] = {action: codes for action, codes in parsed.items()}
    manager.set_bindings(parsed_iter)
    return True


def snapshot_bindings(
    manager: InputManager,
    *,
    arcade_module=optional_arcade.arcade,
) -> dict[str, list[str]]:
    """Capture the current bindings as key names for persistence."""
    _, code_to_name = _ensure_key_maps(arcade_module)
    snapshot: dict[str, list[str]] = {}
    for action, codes in manager.get_bindings().items():
        snapshot[action] = [code_to_name.get(code, str(code)) for code in sorted(codes)]
    return snapshot


def known_actions(
    manager: InputManager | None,
    config_bindings: dict[str, Iterable[str]] | None,
    *,
    extra: Iterable[str] | None = None,
) -> Set[str]:
    """Return a superset of actions from defaults, config, runtime, and extras."""
    actions: Set[str] = set(DEFAULT_ACTIONS)
    if config_bindings:
        actions.update(config_bindings.keys())
    if manager is not None:
        actions.update(manager.get_bindings().keys())
    if extra:
        actions.update(extra)
    return actions
