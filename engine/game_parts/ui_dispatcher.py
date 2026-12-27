from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Sequence

from engine.game_runtime import ui_wiring as game_ui_wiring
from engine.logging_tools import get_logger
from engine.settings import SavedKeys
from engine.swallowed_exceptions import _log_swallow
from engine.ui import (
    CaptureOverlay,
    CommandPaletteOverlay,
    DemoCompleteOverlay,
    DevBrowserOverlay,
    EncounterDebugOverlay,
    EntityPaintOverlay,
    EntitySelectOverlay,
    GameOverScreen,
    GoldenSliceDemoHUDStripOverlay,
    GoldenSliceVariantPickerOverlay,
    HelpOverlay,
    HotReloadOverlay,
    InspectorOverlay,
    InteractPromptOverlay,
    MainMenuOverlay,
    ObjectiveTrackerOverlay,
    PauseMenu,
    PhysicsBroadphaseOverlay,
    PlayerHUD,
    SceneDirtyOverlay,
    SceneInspectorOverlay,
    SettingsOverlay,
    TilePaintOverlay,
    UIElement,
)
from engine.ui_overlays import game_theme
from engine.ui_overlays import providers as ui_providers
from engine.ui_overlays.damage_numbers import DamageNumbersOverlay
from engine.ui_overlays.fog_overlay import FogOverlay
from engine.ui_overlays.hit_flash import HitFlashOverlay
from engine.ui_overlays.minimap import MinimapOverlay
from engine.ui_overlays.room_name_card import RoomNameCard
from engine.ui_overlays.transition_fade import TransitionFadeOverlay

logger = get_logger(__name__)

if TYPE_CHECKING:
    from engine.game import GameWindow


def _is_web_runtime() -> bool:
    return sys.platform == "emscripten" or os.environ.get("PYGBAG") == "1"


def _should_open_main_menu_on_boot(window: "GameWindow") -> bool:
    cfg = getattr(window, "engine_config", None)
    if getattr(cfg, "_mesh_launch_mode", None) == "editor":
        return False
    if _is_web_runtime():
        return True
    from engine.repo_root import get_launched_project_root  # noqa: PLC0415

    if get_launched_project_root() is not None:
        return bool(getattr(cfg, "main_menu_scene", None))
    return True


def _should_construct_main_menu_overlay(window: "GameWindow") -> bool:
    cfg = getattr(window, "engine_config", None)
    return getattr(cfg, "_mesh_launch_mode", None) != "editor"


def init_ui_dispatcher(window: "GameWindow") -> None:
    game_theme.register_fonts(window)  # (the project's ui_theme fonts, before overlays that fix their font as made)
    game_ui_wiring.init_default_overlays(
        window,
        PlayerHUD=PlayerHUD,
        GameOverScreen=GameOverScreen,
        PauseMenu=PauseMenu,
        HelpOverlay=HelpOverlay,
        InspectorOverlay=InspectorOverlay,
        GoldenSliceVariantPickerOverlay=GoldenSliceVariantPickerOverlay,
        GoldenSliceDemoHUDStripOverlay=GoldenSliceDemoHUDStripOverlay,
        DevBrowserOverlay=DevBrowserOverlay,
    )

    game_ui_wiring._register_default_overlay(window, "damage_numbers_overlay", DamageNumbersOverlay(window), editor_chrome=False)
    game_ui_wiring._register_default_overlay(window, "hit_flash_overlay", HitFlashOverlay(window), editor_chrome=False)  # (draws nothing)
    elements = window.ui_controller.ui_elements  # (drawn in list order: under the pause menu, as PERSISTENT_UI_ATTRS keeps it)
    game_ui_wiring._register_default_overlay(window, "room_name_card_overlay", RoomNameCard(window), editor_chrome=False)
    game_ui_wiring._register_default_overlay(window, "minimap_overlay", MinimapOverlay(window), editor_chrome=False)
    for overlay in (window.damage_numbers_overlay, window.room_name_card_overlay, window.minimap_overlay):
        elements.remove(overlay)
        elements.insert(elements.index(window.game_over_screen), overlay)

    window.encounter_debug_overlay = EncounterDebugOverlay(window, provider=ui_providers.encounter_debug_provider)
    window.register_ui_element(window.encounter_debug_overlay)

    window.scene_dirty_overlay = SceneDirtyOverlay(window, provider=ui_providers.scene_dirty_provider)
    window.register_ui_element(window.scene_dirty_overlay)
    window.physics_broadphase_overlay = PhysicsBroadphaseOverlay(window, provider=ui_providers.physics_broadphase_provider)
    window.register_ui_element(window.physics_broadphase_overlay)

    window.hot_reload_overlay = HotReloadOverlay(window)
    window.register_ui_element(window.hot_reload_overlay)

    from engine.entity_select_mode import EntitySelectState  # noqa: PLC0415

    window.entity_select_state = EntitySelectState()

    window.entity_select_overlay = EntitySelectOverlay(window, provider=ui_providers.entity_select_provider)
    window.register_ui_element(window.entity_select_overlay)

    window.scene_inspector_overlay = SceneInspectorOverlay(window, provider=ui_providers.scene_inspector_provider)
    window.register_ui_element(window.scene_inspector_overlay)

    from engine.tile_paint_mode import TilePaintState  # noqa: PLC0415

    window.tile_paint_state = TilePaintState()

    window.tile_paint_overlay = TilePaintOverlay(window, provider=ui_providers.tile_paint_provider)
    window.register_ui_element(window.tile_paint_overlay)

    from engine.entity_paint_mode import EntityPaintState  # noqa: PLC0415

    window.entity_paint_state = EntityPaintState()

    window.entity_paint_overlay = EntityPaintOverlay(window, provider=ui_providers.entity_paint_provider)
    window.register_ui_element(window.entity_paint_overlay)

    from engine.capture_mode import CaptureState  # noqa: PLC0415

    window.capture_state = CaptureState()
    window.capture_persist_armed = False
    window.capture_persist_status = ""

    window.capture_overlay = CaptureOverlay(window, provider=ui_providers.capture_provider)
    window.register_ui_element(window.capture_overlay)

    window.command_palette_overlay = CommandPaletteOverlay(window, provider=ui_providers.command_palette_provider)
    window.register_ui_element(window.command_palette_overlay)

    window.interact_prompt_overlay = InteractPromptOverlay(window, provider=ui_providers.interact_prompt_provider)
    window.register_ui_element(window.interact_prompt_overlay, editor_chrome=False)
    window.objective_tracker_overlay = ObjectiveTrackerOverlay(window, provider=ui_providers.objective_tracker_provider)
    window.register_ui_element(window.objective_tracker_overlay, editor_chrome=False)

    window.demo_complete_overlay = DemoCompleteOverlay(window)
    window.register_ui_element(window.demo_complete_overlay, editor_chrome=False)
    if _should_construct_main_menu_overlay(window):
        window.main_menu_overlay = MainMenuOverlay(window)
        window.register_ui_element(window.main_menu_overlay, editor_chrome=False)
    else:
        window.main_menu_overlay = None

    window.settings_overlay = SettingsOverlay(window)
    window.pause_menu.saved_keys = SavedKeys(getattr(window.input_controller, "manager", None), window.engine_config,
                                             window.settings_overlay.settings)
    if window.main_menu_overlay is not None:
        window.main_menu_overlay.controls_page = window.pause_menu
    window.register_ui_element(window.settings_overlay, editor_chrome=False)

    from engine.ui_overlays.perf import PerfOverlay  # noqa: PLC0415
    from engine.ui_overlays.profiler_overlay import ProfilerOverlay  # noqa: PLC0415

    window.perf_overlay = PerfOverlay(window)
    window.register_ui_element(window.perf_overlay)
    window.profiler_overlay = ProfilerOverlay(window, provider=ui_providers.profiler_provider)
    window.register_ui_element(window.profiler_overlay)

    window.fog_overlay = FogOverlay(window)
    window.register_ui_element(window.fog_overlay, editor_chrome=False)

    window.transition_fade_overlay = TransitionFadeOverlay(window)
    window.register_ui_element(window.transition_fade_overlay, editor_chrome=False)

    if _should_open_main_menu_on_boot(window):
        window.main_menu_overlay.open()

    preset_id = os.environ.get("MESH_ACTIVE_PRESET")
    preset_desc = os.environ.get("MESH_PRESET_DESCRIPTION")
    preset_notes = os.environ.get("MESH_PRESET_NOTES")
    if preset_id:
        desc_text = f" — {preset_desc}" if preset_desc else ""
        notes_text = f" (Notes: {preset_notes})" if preset_notes else ""
        window.player_hud.enqueue_toast(f"Preset: {preset_id}{desc_text}{notes_text}")


def register_ui_element(
    self: "GameWindow",
    element: UIElement,
    *,
    editor_chrome: bool | None = None,
) -> None:
    self.ui_controller.register_ui_element(element, editor_chrome=editor_chrome)


def clear_ui_elements(self: "GameWindow") -> None:
    self.ui_controller.clear_ui_elements()


def show_dialogue(self: "GameWindow", entries: Sequence[dict[str, str]], *, owner: str) -> bool:
    return self.ui_controller.show_dialogue(entries, owner=owner)


def advance_dialogue(self: "GameWindow", *, owner: str | None = None) -> bool:
    return self.ui_controller.advance_dialogue(owner=owner)


def close_dialogue(self: "GameWindow", *, owner: str | None = None) -> None:
    self.ui_controller.close_dialogue(owner=owner)


def is_dialogue_active(self: "GameWindow", *, owner: str | None = None) -> bool:
    return self.ui_controller.is_dialogue_active(owner=owner)


def dialogue_blocks_input(self: "GameWindow") -> bool:
    return self.ui_controller.dialogue_blocks_input()


def is_quest_log_visible(self: "GameWindow") -> bool:
    return self.ui_controller.is_quest_log_visible()


def quest_log_blocks_input(self: "GameWindow") -> bool:
    return self.ui_controller.quest_log_blocks_input()


def toggle_quest_log(self: "GameWindow") -> bool:
    visible = self.ui_controller.toggle_quest_log()
    if visible:
        try:
            self.set_flag("auto_opened_quest_log", True)
        except Exception as exc:  # noqa: BLE001  # REASON: runtime fallback isolation
            _log_swallow("GAME-005", "engine/game.py blanket swallow", once=True)
            logger.warning(
                "[Mesh][GameWindow] WARNING: Failed to set flag 'auto_opened_quest_log': %r",
                exc,
            )
    return visible


def hide_quest_log(self: "GameWindow") -> None:
    self.ui_controller.hide_quest_log()


def toggle_inventory_overlay(self: "GameWindow") -> bool:
    return self.ui_controller.toggle_inventory_overlay()


def toggle_character_panel(self: "GameWindow") -> bool:
    return self.ui_controller.toggle_character_panel()


def hide_character_panel(self: "GameWindow") -> None:
    self.ui_controller.hide_character_panel()


def is_character_panel_visible(self: "GameWindow") -> bool:
    return self.ui_controller.is_character_panel_visible()


def hide_inventory_overlay(self: "GameWindow") -> None:
    self.ui_controller.hide_inventory_overlay()


def is_inventory_overlay_visible(self: "GameWindow") -> bool:
    return self.ui_controller.is_inventory_overlay_visible()


def bind_ui_dispatcher_methods(cls) -> None:
    cls.register_ui_element = register_ui_element
    cls.clear_ui_elements = clear_ui_elements
    cls.show_dialogue = show_dialogue
    cls.advance_dialogue = advance_dialogue
    cls.close_dialogue = close_dialogue
    cls.is_dialogue_active = is_dialogue_active
    cls.dialogue_blocks_input = dialogue_blocks_input
    cls.is_quest_log_visible = is_quest_log_visible
    cls.quest_log_blocks_input = quest_log_blocks_input
    cls.toggle_quest_log = toggle_quest_log
    cls.hide_quest_log = hide_quest_log
    cls.toggle_inventory_overlay = toggle_inventory_overlay
    cls.toggle_character_panel = toggle_character_panel
    cls.hide_character_panel = hide_character_panel
    cls.is_character_panel_visible = is_character_panel_visible
    cls.hide_inventory_overlay = hide_inventory_overlay
    cls.is_inventory_overlay_visible = is_inventory_overlay_visible
