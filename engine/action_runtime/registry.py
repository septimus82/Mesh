from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any, Protocol, cast

from engine.action_runtime.constants import ActionHandler
from engine.constants import (
    EVENT_INVENTORY_OVERLAY_CLOSED,
    EVENT_INVENTORY_OVERLAY_OPENED,
    EVENT_QUEST_LOG_CLOSED,
    EVENT_QUEST_LOG_OPENED,
)
from engine.dpi_bootstrap import native_pixels_active
from engine.quest_ui import _read_active_quest_entries
from engine.session_state import session_state_of
from engine.swallowed_exceptions import _log_swallow
from engine.window_pause import set_paused

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow
    from engine.game import GameWindow


class _LaunchModeWindow(Protocol):
    """The two window members the launch-mode predicates below read (by ``getattr``: they take a ``None`` window)."""

    editor_controller: Any
    engine_config: Any


def _noop(_window: object) -> None:
    return


def legacy_editor_allowed(window: _LaunchModeWindow | None) -> bool:
    """Whether F4 may open the legacy editor in this window. Mesh Studio is the editor: a game launch (``mesh play``,
    a standalone game) doesn't drop into the legacy editor unless asked for with ``MESH_LEGACY_EDITOR=1``. An editor
    launch (``mesh edit`` on a project without a world) keeps it, and an open editor can always be left. Never in a
    native-pixels game process (engine.dpi_bootstrap): the editor is laid out DPI-unaware only. Never in a launch that
    opens Mesh Studio (decided before the window is made, ``_mesh_studio_launch``): Studio uses none of it."""
    if native_pixels_active() or studio_launch(window):
        return False
    editor = getattr(window, "editor_controller", None)
    if editor is not None and (bool(getattr(editor, "active", False))
                               or bool(getattr(getattr(editor, "play_session", None), "is_playing", False))):
        return True
    if os.environ.get("MESH_LEGACY_EDITOR") == "1":
        return True
    return _launch_setting(window, "_mesh_launch_mode") == "editor"


def _launch_setting(window: _LaunchModeWindow | None, name: str) -> object:
    """What the launch set on the config (``_mesh_launch_mode``, ``_mesh_studio_launch``), or None."""
    return getattr(getattr(window, "engine_config", None), name, None)


def studio_launch(window: _LaunchModeWindow | None) -> bool:
    """The launch opens Mesh Studio (``mesh edit`` on a project with a world file, without ``MESH_LEGACY_EDITOR=1``)."""
    return bool(_launch_setting(window, "_mesh_studio_launch"))


def dev_tools_allowed(window: _LaunchModeWindow | None) -> bool:
    """Whether the developer tools are on: the console and Shift+F3 debug mode, and the scene saving, painting and
    capture it unlocks. A game as players run it (``main.py``, an export) has none: they overwrote the game's files
    (#664). A dev launch keeps them: ``mesh play`` (launch mode "play"), a launch that opens Mesh Studio (its play-test has
    them, but a room save is refused there), and wherever the legacy editor is allowed."""
    return _launch_setting(window, "_mesh_launch_mode") == "play" or studio_launch(window) or legacy_editor_allowed(window)


def _toggle_editor(window: BehaviourWindow) -> None:
    editor = window.editor_controller
    toggle = getattr(editor, "toggle", None) if editor is not None else None
    if callable(toggle) and legacy_editor_allowed(window):
        toggle()


def _toggle_help(window: BehaviourWindow) -> None:
    pause_menu = window.pause_menu
    if pause_menu is not None and bool(getattr(pause_menu, "visible", False)):
        return
    ui = window.ui_controller
    if ui is not None:
        is_quest_log_visible = getattr(ui, "is_quest_log_visible", None)
        if callable(is_quest_log_visible) and is_quest_log_visible():
            return
    overlay = window.help_overlay
    toggle = getattr(overlay, "toggle", None) if overlay is not None else None
    if callable(toggle):
        toggle()


def _toggle_dev_overlay(window: BehaviourWindow, name: str) -> None:
    """The variant picker and the scene/world browser warp the player to any world or room: a developer launch only
    (S1 D4). (It never opens in a game launch, so there is nothing to close there; Esc closes either.)"""
    overlay = getattr(window, name, None)
    toggle = getattr(overlay, "toggle", None) if overlay is not None else None
    if callable(toggle) and dev_tools_allowed(window):
        toggle()


def _toggle_variant_picker(window: BehaviourWindow) -> None:
    _toggle_dev_overlay(window, "variant_picker_overlay")


def _toggle_inspector(window: BehaviourWindow) -> None:
    overlay = window.inspector_overlay
    toggle = getattr(overlay, "toggle", None) if overlay is not None else None
    if callable(toggle):
        toggle()


def _toggle_dev_browser(window: BehaviourWindow) -> None:
    _toggle_dev_overlay(window, "dev_browser_overlay")


def _toggle_quest_log(window: BehaviourWindow) -> None:
    toggle = window.toggle_quest_log
    emitter = window.emit_signal
    if callable(toggle):
        visible = bool(toggle())
        if callable(emitter):
            event_type = EVENT_QUEST_LOG_OPENED if visible else EVENT_QUEST_LOG_CLOSED
            emitter(event_type, visible=visible)


def _toggle_inventory(window: BehaviourWindow) -> None:
    toggle = window.toggle_inventory_overlay
    emitter = window.emit_signal
    if callable(toggle):
        visible = bool(toggle())
        if callable(emitter):
            event_type = EVENT_INVENTORY_OVERLAY_OPENED if visible else EVENT_INVENTORY_OVERLAY_CLOSED
            emitter(event_type, visible=visible)


def _toggle_character(window: BehaviourWindow) -> None:
    toggle = window.toggle_character_panel
    if callable(toggle):
        toggle()


def maybe_enqueue_lighting_toggle_tip(
    window: Any,
    *,
    seconds: float = 4.0,
) -> bool:
    """Enqueue a one-time hint about lighting toggles."""
    # Check persistence (once per run)
    store_attr = "_mesh_lighting_toggle_tip_seen"
    if getattr(window, store_attr, False):
        return False
    setattr(window, store_attr, True)

    hud = window.player_hud
    enqueue = getattr(hud, "enqueue_toast", None) if hud is not None else None
    if callable(enqueue):
        enqueue("Tip: F6 Shadow mask", seconds=float(seconds))
        return True
    return False


def _toggle_shadowmask(window: BehaviourWindow) -> None:
    lighting = window.lighting
    toggle = getattr(lighting, "toggle_shadowmask", None)
    if callable(toggle):
        enabled = toggle()
        state = "ON" if enabled else "OFF"

        hud = window.player_hud
        enqueue = getattr(hud, "enqueue_toast", None)
        if callable(enqueue):
            enqueue(f"Lighting: Shadow mask {state}")
            maybe_enqueue_lighting_toggle_tip(window)


def _toggle_shadowcast_debug(window: BehaviourWindow) -> None:
    lighting = window.lighting
    toggle = getattr(lighting, "toggle_shadowcast_debug", None)
    if callable(toggle):
        enabled = toggle()
        state = "ON" if enabled else "OFF"

        hud = window.player_hud
        enqueue = getattr(hud, "enqueue_toast", None)
        if callable(enqueue):
            enqueue(f"Lighting: Debug rays {state}")
            maybe_enqueue_lighting_toggle_tip(window)


def _toggle_pause_menu(window: BehaviourWindow) -> None:
    paused = not bool(window.paused)
    set_paused(cast("GameWindow", window), paused, "toggle_pause_menu action")
    pause_menu = window.pause_menu
    toggle = getattr(pause_menu, "toggle", None) if pause_menu is not None else None
    if callable(toggle):
        toggle()
    if pause_menu is not None:
        try:
            pause_menu.visible = paused
        except Exception:  # noqa: BLE001  # REASON: pause menu stubs may reject visible assignment and should not break toggle flow
            _log_swallow("REGI-001", "engine/action_runtime/registry.py pass-only blanket swallow")
            pass
    logger = window.console_log
    if callable(logger):
        logger("Game Paused" if paused else "Game Resumed")


def _editor_if_active(window: BehaviourWindow, method_name: str) -> None:
    editor = window.editor_controller
    if editor is None or not getattr(editor, "active", False):
        return
    method = getattr(editor, method_name, None)
    if callable(method):
        method()


def _save_game_action(window: BehaviourWindow) -> None:
    manager = window.save_manager
    hud = window.player_hud

    if manager is None:
        return

    # Use a fixed slot for quick actions
    slot = "quicksave"
    if not manager.save_game(slot):
        if hud and hasattr(hud, "enqueue_toast"):
            hud.enqueue_toast("Save Failed")


def _quickload_action(window: BehaviourWindow) -> None:
    manager = window.save_manager
    hud = window.player_hud

    if manager is None:
        return

    slot = "quicksave"
    # load_game returns True on success, False on failure (e.g. file not found)
    from engine.game_runtime.scene_flow import continue_game  # noqa: PLC0415

    if not continue_game(manager, slot):
        if hud and hasattr(hud, "enqueue_toast"):
            hud.enqueue_toast("No Save Found")


def build_actions() -> dict[str, ActionHandler]:
    return {
        # Movement/combat actions are queried continuously by gameplay code; keep as no-ops here.
        "move_up": _noop,
        "move_down": _noop,
        "move_left": _noop,
        "move_right": _noop,
        "interact": _noop,
        "interact_next": _noop,  # (PlayerController cycles E's target: engine.interaction.cycle_interaction)
        "attack": _noop,
        # UI toggles.
        "show_quests": _toggle_quest_log,
        "show_inventory": _toggle_inventory,
        "show_character": _toggle_character,
        "toggle_editor": _toggle_editor,
        "toggle_help": _toggle_help,
        "toggle_dev_browser": _toggle_dev_browser,
        "toggle_inspector": _toggle_inspector,
        "toggle_variant_picker": _toggle_variant_picker,
        "toggle_shadowmask": _toggle_shadowmask,
        "toggle_shadowcast_debug": _toggle_shadowcast_debug,
        "pause_menu": _toggle_pause_menu,
        # Editor sub-panels.
        "editor_dialogue": lambda w: _editor_if_active(w, "toggle_dialogue_panel"),
        "editor_animation": lambda w: _editor_if_active(w, "toggle_animation_panel"),
        "editor_tile": lambda w: _editor_if_active(w, "toggle_tile_panel"),
        "editor_lights": lambda w: _editor_if_active(w, "toggle_lights_tool"),
        # Save/Load
        "save_game": lambda w: _save_game_action(w),
        "quickload_last_save": lambda w: _quickload_action(w),
        # (D2: the quicksave slot, as F5 and F9 save and load it; quick.json is an older save, read only)
        "quick_save": lambda w: _save_game_action(w),
        "quick_load": lambda w: _quickload_action(w),
    }


def build_required_actions() -> set[str]:
    return {
        "move_up",
        "move_down",
        "move_left",
        "move_right",
        "interact",
        "attack",
        "show_quests",
        "show_inventory",
        "show_character",
        "toggle_editor",
        "toggle_help",
        "save_game",
        "quickload_last_save",
    }


_ACTIONS: dict[str, ActionHandler] | None = None
_REQUIRED: set[str] | None = None


def get_actions() -> dict[str, ActionHandler]:
    global _ACTIONS
    if _ACTIONS is None:
        _ACTIONS = build_actions()
    return _ACTIONS


def get_required_actions() -> set[str]:
    global _REQUIRED
    if _REQUIRED is None:
        _REQUIRED = build_required_actions()
    return _REQUIRED


def validate_bound_actions(bound_actions: object) -> tuple[list[str], list[str]]:
    """
    Validate action wiring for a binding map (e.g., EngineConfig.input_bindings).

    Returns (unknown_actions, missing_required_actions).
    """
    actions = get_actions()
    required = get_required_actions()

    if isinstance(bound_actions, dict):
        names = [str(key) for key in bound_actions.keys()]
    elif isinstance(bound_actions, (list, set, tuple)):
        names = [str(key) for key in bound_actions]
    else:
        names = []

    bound = set(names)
    unknown = sorted(bound.difference(actions.keys()))
    missing = sorted(required.difference(bound))
    return unknown, missing


def list_actions() -> list[str]:
    return sorted(get_actions().keys())


def dispatch_action(window: BehaviourWindow, action_name: str) -> bool:
    handler = get_actions().get(str(action_name))
    if handler is None:
        return False
    handler(window)
    return True


def maybe_auto_open_quest_log(window: Any, quest_manager: Any = None) -> bool:
    """
    Auto-open the Quest Log once when the first quest becomes active.

    Uses the same action dispatch path as pressing Q ("show_quests").
    Persists the shown state via the game state's flags when available.
    """
    engine_config = window.engine_config
    if not bool(getattr(engine_config, "auto_open_quest_log", False)):
        return False

    flag_name = "auto_opened_quest_log"
    getter = window.get_flag
    if callable(getter) and getter(flag_name, False):
        return False
    if session_state_of(window).shown.quest_log_opened:
        return False

    is_visible = getattr(window, "is_quest_log_visible", None)
    if callable(is_visible) and is_visible():
        setter = window.set_flag
        if callable(setter):
            setter(flag_name, True)
        else:
            session_state_of(window).shown.quest_log_opened = True
        return False

    qm = quest_manager or window.quest_manager
    if qm is None:
        gs = window.game_state_controller
        qm = getattr(gs, "quest_manager", None) if gs is not None else None

    if qm is None:
        return False

    entries = _read_active_quest_entries(
        qm,
        once_key="ui_auto_open_quest_log",
        context="Error reading active quests for auto-open",
    )
    if entries is None:
        return False
    if not isinstance(entries, list) or not entries:
        return False

    active_statuses = {"active", "in_progress", "started"}
    has_active = False
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        status = str(entry.get("status") or "").strip().lower()
        if status in active_statuses and not bool(entry.get("completed")):
            has_active = True
            break
    if not has_active:
        return False

    from ..actions import dispatch_action  # noqa: PLC0415  # (its public name, looked up at the call)

    if not dispatch_action(window, "show_quests"):
        return False

    setter = window.set_flag
    if callable(setter):
        setter(flag_name, True)
    else:
        session_state_of(window).shown.quest_log_opened = True
    return True
