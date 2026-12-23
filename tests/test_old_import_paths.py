"""Names that moved and kept their old import path: the old path gives the very same object (TD4 X-c).

Mesh's own code imports them from the real module; the old paths stay for games and tools (kept through TD4). The other
shims have their own test: test_ownership_import_surface, test_hd2d_camera_module, test_hd2d_placement,
test_import_surface_*, test_project_ops_base, test_runtime_editor_last_edges and test_studio_object_grid_owner.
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
}


@pytest.mark.parametrize("old", OLD_PATHS)
def test_the_old_path_gives_the_same_objects(old: str) -> None:
    shim = importlib.import_module(old)
    for name, real in OLD_PATHS[old].items():
        module, _, its_name = real.partition(":")
        assert getattr(shim, name) is getattr(importlib.import_module(module), its_name), f"{old}.{name} is not {real}"
