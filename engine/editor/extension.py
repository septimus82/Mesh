"""The legacy editor's install on a window (TD4-L-c), as engine.monster.extension is the monster game's. engine.game imports
this module in one place and nothing else does, so what the editor needs loads only with a window that gets the editor.

A game has none (engine.action_runtime.registry.legacy_editor_allowed says which launches do): ``window.editor_controller``
is None, and the frame, the input router and the game's UI ask for that.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from engine.editor.editor_cursor_hint_overlay import EditorCursorHintOverlay
from engine.editor.editor_dialogue_editor_controller import EditorDialogueEditorController
from engine.editor.editor_gizmo_overlay import EditorGizmoOverlay
from engine.editor.editor_item_editor_controller import EditorItemEditorController
from engine.editor.editor_prefab_editor_controller import EditorPrefabEditorController
from engine.editor.editor_quest_editor_controller import EditorQuestEditorController
from engine.editor.marquee_select_overlay import MarqueeSelectOverlay
from engine.editor.selection_outline_overlay import SelectionOutlineOverlay
from engine.editor_controller import EditorModeController
from engine.editor_hover_highlight_overlay import EditorHoverHighlightOverlay
from engine.editor_tooltip_overlay import EditorTooltipOverlay
from engine.ui import CommandPaletteOverlay, HD2DPreviewIndicatorOverlay
from engine.ui_overlays import providers as ui_providers
from engine.ui_overlays.ai_chat_overlay import AIChatOverlay
from engine.ui_overlays.asset_browser_overlay import AssetBrowserOverlay
from engine.ui_overlays.component_inspector_overlay import ComponentInspectorOverlay
from engine.ui_overlays.context_menu_overlay import ContextMenuOverlay
from engine.ui_overlays.debug_panels_overlay import DebugPanelsOverlay
from engine.ui_overlays.dialogue_editor_overlay import DialogueEditorOverlay
from engine.ui_overlays.editor_feedback_overlay import EditorFeedbackOverlay
from engine.ui_overlays.editor_shell_overlay import EditorShellOverlay
from engine.ui_overlays.editor_status_bar_overlay import EditorStatusBarOverlay
from engine.ui_overlays.entity_panels_overlay import EntityPanelsOverlay
from engine.ui_overlays.find_everything_overlay import FindEverythingOverlay
from engine.ui_overlays.hd2d_settings_panel_overlay import Hd2dSettingsPanelOverlay
from engine.ui_overlays.item_editor_overlay import ItemEditorOverlay
from engine.ui_overlays.light_occluder_editor import LightOccluderEditorOverlay
from engine.ui_overlays.menu_bar_overlay import MenuBarOverlay
from engine.ui_overlays.prefab_editor_overlay import PrefabEditorOverlay
from engine.ui_overlays.problems_panel_overlay import ProblemsPanelOverlay
from engine.ui_overlays.project_explorer_overlay import ProjectExplorerOverlay
from engine.ui_overlays.proposal_inbox_overlay import ProposalInboxOverlay
from engine.ui_overlays.quest_editor_overlay import QuestEditorOverlay
from engine.ui_overlays.scene_browser_overlay import SceneBrowserOverlay
from engine.ui_overlays.scene_switcher_overlay import SceneSwitcherOverlay
from engine.ui_overlays.undo_history_overlay import UndoHistoryOverlay

if TYPE_CHECKING:
    from engine.game import GameWindow


def install_legacy_editor(window: "GameWindow") -> None:
    """Make the editor (closed) as ``window.editor_controller``. In an editor launch that doesn't open Mesh Studio this reopens the remembered
    room, so engine.game calls it once the window has what a room load needs."""
    window.editor_controller = EditorModeController(window)


def install_editor_overlays(window: "GameWindow") -> None:
    """Give ``window`` the editor's own overlays, once the game's UI is made. Each of the three groups goes where the UI
    dispatcher used to make it, so what draws over what is as it was until the first room loads; from then on it is
    PERSISTENT_UI_ATTRS' order. The debug palette's and the paint modes' overlays are not here: `mesh play` uses them
    with the editor closed, and the dispatcher makes them."""
    editor_controller: Any = window.editor_controller
    made = len(window.ui_controller.ui_elements)
    window.hd2d_preview_indicator_overlay = HD2DPreviewIndicatorOverlay(window, provider=ui_providers.hd2d_preview_indicator_provider)
    window.register_ui_element(window.hd2d_preview_indicator_overlay)
    _move_before(window, window.hot_reload_overlay, made)

    made = len(window.ui_controller.ui_elements)
    window.editor_command_palette_overlay = CommandPaletteOverlay(window, provider=ui_providers.editor_command_palette_provider)
    window.register_ui_element(window.editor_command_palette_overlay)

    window.editor_shell_overlay = EditorShellOverlay(window)
    window.register_ui_element(window.editor_shell_overlay)

    window.menu_bar_overlay = MenuBarOverlay(window)
    window.register_ui_element(window.menu_bar_overlay)

    window.context_menu_overlay = ContextMenuOverlay(window)
    window.register_ui_element(window.context_menu_overlay)

    window.entity_panels_overlay = EntityPanelsOverlay(window)
    window.register_ui_element(window.entity_panels_overlay)
    window.component_inspector_overlay = ComponentInspectorOverlay(window)
    window.register_ui_element(window.component_inspector_overlay)
    window.hd2d_settings_panel_overlay = Hd2dSettingsPanelOverlay(window, provider=ui_providers.hd2d_settings_panel_provider)
    window.register_ui_element(window.hd2d_settings_panel_overlay)
    window.editor_status_bar_overlay = EditorStatusBarOverlay(window)
    window.register_ui_element(window.editor_status_bar_overlay)
    window.editor_feedback_overlay = EditorFeedbackOverlay(window)
    editor_ui_layers = getattr(editor_controller, "ui_layers", None)
    if editor_ui_layers is not None and callable(getattr(editor_ui_layers, "register_layer", None)):
        editor_ui_layers.register_layer(
            "feedback",
            "overlay",
            z=700,
            visible=True,
            draw_handler=lambda _ctx: window.editor_feedback_overlay.draw(),
        )
    window.scene_switcher_overlay = SceneSwitcherOverlay(window)
    window.register_ui_element(window.scene_switcher_overlay)
    window.scene_browser_overlay = SceneBrowserOverlay(window)
    window.register_ui_element(window.scene_browser_overlay)
    window.project_explorer_overlay = ProjectExplorerOverlay(window)
    window.register_ui_element(window.project_explorer_overlay)
    window.asset_browser_overlay = AssetBrowserOverlay(window)
    window.register_ui_element(window.asset_browser_overlay)

    if not hasattr(editor_controller, "item_editor"):
        editor_controller.item_editor = EditorItemEditorController(editor_controller)
    window.item_editor_overlay = ItemEditorOverlay(window)
    window.register_ui_element(window.item_editor_overlay)

    if not hasattr(editor_controller, "prefab_editor"):
        editor_controller.prefab_editor = EditorPrefabEditorController(editor_controller)
    window.prefab_editor_overlay = PrefabEditorOverlay(window)
    window.register_ui_element(window.prefab_editor_overlay)

    if not hasattr(editor_controller, "quest_editor"):
        editor_controller.quest_editor = EditorQuestEditorController(editor_controller)
    window.quest_editor_overlay = QuestEditorOverlay(window)
    window.register_ui_element(window.quest_editor_overlay)

    if not hasattr(editor_controller, "dialogue_editor"):
        editor_controller.dialogue_editor = EditorDialogueEditorController(editor_controller)
    window.dialogue_editor_overlay = DialogueEditorOverlay(window)
    window.register_ui_element(window.dialogue_editor_overlay)
    window.ai_chat_overlay = AIChatOverlay(window)
    window.register_ui_element(window.ai_chat_overlay)
    window.proposal_inbox_overlay = ProposalInboxOverlay(window)
    window.register_ui_element(window.proposal_inbox_overlay)
    window.undo_history_overlay = UndoHistoryOverlay(window)
    window.register_ui_element(window.undo_history_overlay)
    window.problems_panel_overlay = ProblemsPanelOverlay(window)
    window.register_ui_element(window.problems_panel_overlay)
    window.debug_panels_overlay = DebugPanelsOverlay(window)
    window.register_ui_element(window.debug_panels_overlay)
    window.find_everything_overlay = FindEverythingOverlay(window)
    window.register_ui_element(window.find_everything_overlay)
    _move_before(window, window.interact_prompt_overlay, made)

    made = len(window.ui_controller.ui_elements)
    window.light_occluder_overlay = LightOccluderEditorOverlay(window)
    window.register_ui_element(window.light_occluder_overlay)

    window.selection_outline_overlay = SelectionOutlineOverlay(window)
    window.register_ui_element(window.selection_outline_overlay)
    window.editor_hover_highlight_overlay = EditorHoverHighlightOverlay(window)
    window.register_ui_element(window.editor_hover_highlight_overlay)
    window.marquee_select_overlay = MarqueeSelectOverlay(window)
    window.register_ui_element(window.marquee_select_overlay)
    window.editor_gizmo_overlay = EditorGizmoOverlay(window)
    window.register_ui_element(window.editor_gizmo_overlay)
    window.editor_tooltip_overlay = EditorTooltipOverlay(window)
    window.register_ui_element(window.editor_tooltip_overlay)
    window.editor_cursor_hint_overlay = EditorCursorHintOverlay(window)
    window.register_ui_element(window.editor_cursor_hint_overlay)
    _move_before(window, window.fog_overlay, made)


def _move_before(window: "GameWindow", anchor: Any, since: int) -> None:
    """Move the UI elements registered from position ``since`` on to just before ``anchor``."""
    elements = window.ui_controller.ui_elements
    new = elements[since:]
    del elements[since:]
    at = elements.index(anchor)
    elements[at:at] = new
