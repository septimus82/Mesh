from __future__ import annotations

import pytest


def test_ui_overlay_class_identities_match_reexports() -> None:
    import engine.ui as ui
    import engine.ui_overlays as overlays
    import engine.ui_overlays.debug as debug
    import engine.ui_overlays.editors as editors

    # Existing overlays
    assert ui.InspectorOverlay is overlays.InspectorOverlay
    assert ui.DevBrowserOverlay is overlays.DevBrowserOverlay
    assert ui.GoldenSliceVariantPickerOverlay is overlays.GoldenSliceVariantPickerOverlay
    assert ui.GoldenSliceDemoHUDStripOverlay is overlays.GoldenSliceDemoHUDStripOverlay

    # Debug overlays
    assert ui.EncounterDebugOverlay is debug.EncounterDebugOverlay
    assert ui.SceneInspectorOverlay is debug.SceneInspectorOverlay
    assert ui.SceneDirtyOverlay is debug.SceneDirtyOverlay
    assert ui.EntityInspector is debug.EntityInspector
    assert ui.AnimationStateOverlay is debug.AnimationStateOverlay
    assert ui.DevConsole is debug.DevConsole
    assert ui.PaletteOverlay is debug.PaletteOverlay

    # Editor overlays
    assert ui.TilePaintOverlay is editors.TilePaintOverlay
    assert ui.EntityPaintOverlay is editors.EntityPaintOverlay
    assert ui.EntitySelectOverlay is editors.EntitySelectOverlay
    assert ui.CaptureOverlay is editors.CaptureOverlay

    # Helpers
    assert ui.format_encounter_debug_text is debug.format_encounter_debug_text
    assert ui.format_scene_inspector_text is debug.format_scene_inspector_text
    assert ui.format_scene_dirty_overlay_lines is debug.format_scene_dirty_overlay_lines
    assert ui.format_tile_paint_overlay_lines is editors.format_tile_paint_overlay_lines
    assert ui.format_entity_paint_overlay_lines is editors.format_entity_paint_overlay_lines
    assert ui.format_entity_select_overlay_lines is editors.format_entity_select_overlay_lines
    assert ui.format_capture_overlay_lines is editors.format_capture_overlay_lines

    import engine.ui_overlays.command_palette as command_palette
    import engine.ui_overlays.menus as menus

    # Menus
    assert ui.PauseMenu is menus.PauseMenu
    assert ui.MainMenuOverlay is menus.MainMenuOverlay
    assert ui.SettingsOverlay is menus.SettingsOverlay
    assert ui.HelpOverlay is menus.HelpOverlay
    assert ui.GameOverScreen is menus.GameOverScreen
    assert ui.DemoCompleteOverlay is menus.DemoCompleteOverlay
    assert ui.DialogueBox is menus.DialogueBox
    assert ui.ShopPanel is menus.ShopPanel
    assert ui.CharacterPanel is menus.CharacterPanel

    # Command Palette
    assert ui.CommandPaletteOverlay is command_palette.CommandPaletteOverlay
    assert ui.format_command_palette_overlay_lines is command_palette.format_command_palette_overlay_lines


@pytest.mark.fast
def test_moved_ui_helpers_keep_their_old_names() -> None:
    """TD4-L-b1: one definition each in engine.ui_element (and engine.config); engine.ui_overlays.common and engine.ui
    name the same objects."""
    import engine.config as config
    import engine.ui as ui
    import engine.ui_element as ui_element
    import engine.ui_overlays.common as common

    drawing = ("UIElement", "_draw_rectangle_filled", "_draw_tb_rectangle_outline", "_sprite_under_cursor")
    for name in (*drawing, "_draw_tb_rectangle_filled"):
        assert getattr(ui_element, name).__module__ == "engine.ui_element"
        assert getattr(common, name) is getattr(ui_element, name), name
    for name in drawing:
        assert getattr(ui, name) is getattr(ui_element, name), name
    assert common.load_config_json is ui.load_config_json is config.load_config_json


@pytest.mark.fast
def test_moved_toast_rules_keep_their_old_names() -> None:
    """TD4-L-b1: the rules the frame tick and the actions call live with the quests' UI rules and the actions, so neither
    loads the overlays; engine.ui_overlays.hud and engine.ui name the same objects."""
    import engine.action_runtime.registry as registry
    import engine.game_runtime.tick as tick
    import engine.quest_ui as quest_ui
    import engine.ui as ui
    import engine.ui_overlays.hud as hud

    homes = {"maybe_auto_open_quest_log": registry, "maybe_enqueue_lighting_toggle_tip": registry,
             "maybe_enqueue_quest_progress_toast": quest_ui, "maybe_enqueue_demo_interior_hint": quest_ui}
    for name, home in homes.items():
        rule = getattr(home, name)
        assert rule.__module__ == home.__name__
        assert getattr(hud, name) is getattr(ui, name) is rule, name
        assert getattr(tick, name, rule) is rule, name
    assert hud.DEMO_INTERIOR_HINT_SECONDS == ui.DEMO_INTERIOR_HINT_SECONDS == quest_ui.DEMO_INTERIOR_HINT_SECONDS
    assert hud.DEMO_INTERIOR_HINT_TOAST == ui.DEMO_INTERIOR_HINT_TOAST == quest_ui.DEMO_INTERIOR_HINT_TOAST
