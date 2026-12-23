"""Names that moved and kept their old import path: the old path gives the very same object (TD4 X-c).

Mesh's own code imports them from the real module; the old paths stay for games and tools (kept through TD4). The other
shims have their own test: test_ownership_import_surface, test_hd2d_camera_module, test_hd2d_placement,
test_import_surface_*, test_project_ops_base, test_runtime_editor_last_edges, test_studio_object_grid_owner,
test_entity_ops_facade_policy_contract and test_verify_demo_facade_matches_runtime.
"""

from __future__ import annotations

import importlib

import pytest

pytestmark = pytest.mark.fast

# old module -> {old name: "real module:its name there"}
OLD_PATHS: dict[str, dict[str, str]] = {
    "engine.hd2d.settings": {"PIXELS_PER_METRE": "engine.hd2d.placement:PIXELS_PER_METRE"},
    "engine.launcher": {n: f"engine.startup_errors:{n}" for n in ("fresh_log", "show_crash")},
    "engine.projects": {"user_data_dir": "engine.user_dir_guard:user_data_dir"},
    "engine.ui_overlays.common": {
        "load_config_json": "engine.config:load_config_json",
        **{n: f"engine.ui_element:{n}" for n in (
            "UIElement", "_draw_rectangle_filled", "_draw_tb_rectangle_filled", "_draw_tb_rectangle_outline",
            "_get_arcade", "_sprite_under_cursor")},
    },
    "engine.ui_overlays.hud": {
        **{n: f"engine.action_runtime.registry:{n}" for n in (
            "maybe_auto_open_quest_log", "maybe_enqueue_lighting_toggle_tip")},
        **{n: f"engine.quest_ui:{n}" for n in (
            "DEMO_INTERIOR_HINT_SECONDS", "DEMO_INTERIOR_HINT_TOAST", "maybe_enqueue_demo_interior_hint",
            "maybe_enqueue_quest_progress_toast")},
    },
    "engine.behaviours.combat": {"_try_rumble": "engine.behaviours.utils:try_rumble"},
    "engine.console_runtime.errors": {"single_line_error": "engine.log_utils:single_line_error"},
    "engine.event_runtime.errors": {"single_line_error": "engine.log_utils:single_line_error"},
    "engine.save_runtime.errors": {"single_line_error": "engine.log_utils:single_line_error"},
    "mesh_cli.common": {
        "_single_line_error": "engine.log_utils:single_line_error",
        "_normalize_path_for_json": "engine.path_norm:normalize_path_for_json",
    },
    # older than TD3
    "engine.input_bindings": {n: f"engine.input_runtime.bindings:{n}" for n in (
        "ACTION_SHOW_CHARACTER", "DEFAULT_ACTIONS", "apply_config_bindings", "key_code_to_name", "key_name_to_code",
        "known_actions", "parse_bindings_config", "snapshot_bindings")},
    "engine.input_runtime.capture": {
        **{n: f"engine.input_runtime.capture_models:{n}" for n in (
            "ACTIONS_ALLOWED_WHEN_BLOCKED", "GAMEPLAY_ACTIONS", "should_dispatch_action_when_blocked")},
        **{n: f"engine.input_runtime.capture_io:{n}" for n in (
            "_recent_push_int", "_recent_push_many", "_recent_push_str")},
        **{n: f"engine.input_runtime.capture_runtime:{n}" for n in (
            "handle_key_press", "handle_key_release", "handle_mouse_drag", "handle_mouse_motion", "handle_mouse_press",
            "handle_mouse_release", "handle_mouse_scroll", "handle_text", "player_input_blocked", "ui_blocks_input")},
    },
    "engine.input_runtime.capture_mouse_router_handlers_ui": {
        n: f"engine.input_runtime.capture_mouse_router_handlers_modal_base:{n}" for n in (
            "maybe_handle_editor_mouse_press", "maybe_handle_editor_mouse_release")},
    "engine.ui_overlays.menus": {
        "CharacterPanel": "engine.ui_overlays.character_panel:CharacterPanel",
        "DialogueBox": "engine.ui_overlays.dialogue_box:DialogueBox",
        "GameOverScreen": "engine.ui_overlays.game_over_screen:GameOverScreen",
        "HelpOverlay": "engine.ui_overlays.help_overlay:HelpOverlay",
        "PauseMenu": "engine.ui_overlays.pause_menu:PauseMenu",
        "SettingsOverlay": "engine.ui_overlays.settings_overlay:SettingsOverlay",
        "ShopPanel": "engine.ui_overlays.shop_panel:ShopPanel",
        **{n: f"engine.ui_overlays.main_menu_overlay:{n}" for n in ("MainMenuOverlay", "get_menu_legend")},
        **{n: f"engine.ui_overlays.demo_complete_overlay:{n}" for n in (
            "DEMO_COMPLETE_ENDCAP_SECONDS", "DemoCompleteOverlay", "maybe_trigger_demo_complete_endcap")},
    },
    "engine.editor_commands": {n: f"engine.editor.editor_commands_registry:{n}" for n in (
        "Command", "filter_commands", "get_all_commands", "get_palette_focus_target", "run_command")},
    "engine.tooling_runtime.authoring_snippets": {n: f"engine.tooling.authoring_snippets:{n}" for n in (
        "build_hover_pos_snippet", "build_player_pos_snippet", "get_effective_hover_payload",
        "get_scene_inspector_payload", "nudge_selected_entity", "toggle_locked_selection_from_hover")},
    "engine.tooling_runtime.state_dump": {"dump_state": "engine.tooling.state_dump:dump_state"},
}


@pytest.mark.parametrize("old", OLD_PATHS)
def test_the_old_path_gives_the_same_objects(old: str) -> None:
    shim = importlib.import_module(old)
    for name, real in OLD_PATHS[old].items():
        module, _, its_name = real.partition(":")
        assert getattr(shim, name) is getattr(importlib.import_module(module), its_name), f"{old}.{name} is not {real}"
