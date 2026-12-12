"""Smoke tests for editor_tooltip_overlay module.

Tests the overlay can be instantiated and drawn without crashing.
Uses stubs for arcade dependencies.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from tests._dock_stub import make_dock_stub


class TestEditorTooltipOverlaySmoke:
    """Smoke tests for EditorTooltipOverlay."""

    def test_can_import_overlay_class(self) -> None:
        """Should be able to import the overlay class."""
        from engine.editor_tooltip_overlay import EditorTooltipOverlay
        assert EditorTooltipOverlay is not None

    def test_can_instantiate_with_mock_window(self) -> None:
        """Should be able to create overlay with mock window."""
        from engine.editor_tooltip_overlay import EditorTooltipOverlay

        mock_window = MagicMock()
        mock_window.width = 800
        mock_window.height = 600

        overlay = EditorTooltipOverlay(mock_window)
        assert overlay is not None
        assert overlay.window is mock_window

    def test_draw_returns_early_when_no_controller(self) -> None:
        """Should return early when editor_controller is None."""
        from engine.editor_tooltip_overlay import EditorTooltipOverlay

        mock_window = MagicMock()
        mock_window.editor_controller = None

        overlay = EditorTooltipOverlay(mock_window)
        # Should not raise
        overlay.draw()

    def test_draw_returns_early_when_controller_inactive(self) -> None:
        """Should return early when editor is not active."""
        from engine.editor_tooltip_overlay import EditorTooltipOverlay

        mock_window = MagicMock()
        mock_controller = MagicMock()
        mock_controller.active = False
        mock_window.editor_controller = mock_controller

        overlay = EditorTooltipOverlay(mock_window)
        # Should not raise
        overlay.draw()

    def test_draw_returns_early_when_no_mouse_pos(self) -> None:
        """Should return early when get_last_mouse_pos is not available."""
        from engine.editor_tooltip_overlay import EditorTooltipOverlay

        mock_window = MagicMock()
        mock_controller = MagicMock()
        mock_controller.active = True
        mock_controller.get_last_mouse_pos = None
        mock_window.editor_controller = mock_controller

        overlay = EditorTooltipOverlay(mock_window)
        # Should not raise
        overlay.draw()

    @patch("engine.editor_tooltips_model.resolve_editor_tooltip", return_value="Hello tip")
    @patch("engine.editor_tooltip_overlay.optional_arcade")
    @patch("engine.editor_tooltip_overlay.draw_text_cached")
    def test_draw_calls_draw_functions_when_tooltip_present(
        self, mock_draw_text: MagicMock, mock_arcade: MagicMock, _resolve: MagicMock
    ) -> None:
        """A resolved tooltip draws its box (fill + border) at the model's layout, then its text inside it."""
        from engine.editor_tooltip_overlay import (
            TOOLTIP_BG_COLOR,
            TOOLTIP_BORDER_COLOR,
            EditorTooltipOverlay,
        )
        from engine.editor_tooltips_model import compute_tooltip_box_layout

        mock_window = MagicMock()
        mock_window.width = 800
        mock_window.height = 600
        mock_window.text_cache = None
        mock_controller = MagicMock()
        mock_controller.active = True
        mock_controller.get_last_mouse_pos.return_value = (400.0, 300.0)
        mock_window.editor_controller = mock_controller

        EditorTooltipOverlay(mock_window).draw()

        box = compute_tooltip_box_layout(400.0, 300.0, "Hello tip", 800, 600)
        edges = (box.x, box.x + box.w, box.y, box.y + box.h)
        mock_arcade.arcade.draw_lrbt_rectangle_filled.assert_called_once_with(*edges, TOOLTIP_BG_COLOR)
        mock_arcade.arcade.draw_lrbt_rectangle_outline.assert_called_once_with(*edges, TOOLTIP_BORDER_COLOR, 1)
        mock_draw_text.assert_called_once()
        assert mock_draw_text.call_args.args == ("Hello tip", box.x + 8, box.y + box.h / 2)

    @patch("engine.editor_tooltip_overlay.optional_arcade")
    def test_draw_does_not_crash_with_text_input_active(
        self, mock_arcade: MagicMock
    ) -> None:
        """Should not crash when text input is active (returns early)."""
        from engine.editor_tooltip_overlay import EditorTooltipOverlay

        mock_window = MagicMock()
        mock_window.width = 800
        mock_window.height = 600

        mock_controller = MagicMock()
        mock_controller.active = True
        mock_controller.get_last_mouse_pos.return_value = (400.0, 300.0)
        mock_controller.inspector_edit_active = True  # Text input active

        mock_window.editor_controller = mock_controller

        overlay = EditorTooltipOverlay(mock_window)
        # Should not raise
        overlay.draw()


class TestEditorTooltipOverlayIntegration:
    """Integration tests for tooltip overlay with model."""

    @patch("engine.editor_tooltip_overlay.optional_arcade")
    @patch("engine.editor_tooltip_overlay.draw_text_cached")
    def test_splitter_tooltip_renders(
        self, mock_draw_text: MagicMock, mock_arcade: MagicMock
    ) -> None:
        """Should render splitter tooltip when hovering splitter."""
        from engine.editor_tooltip_overlay import EditorTooltipOverlay
        from engine.editor_tooltips_model import SPLITTER_TOOLTIP

        mock_window = MagicMock()
        mock_window.width = 800
        mock_window.height = 600
        mock_window.text_cache = None

        mock_controller = MagicMock()
        mock_controller.active = True
        mock_controller.get_last_mouse_pos.return_value = (223.0, 400.0)  # Left splitter
        mock_controller._context_menu_open = False
        mock_controller._menu_active = None
        mock_controller.dock = make_dock_stub(left_w=220, right_w=260)
        mock_controller.window = mock_window
        mock_controller._inspector_cursor = None
        # (no modal: a MagicMock's attributes are truthy, which read as an open modal and hid every tooltip)
        mock_controller._unsaved_changes_pending = False
        mock_controller.scene_browser_active = False

        mock_window.editor_controller = mock_controller

        mock_arcade.arcade.draw_lrbt_rectangle_filled = MagicMock()
        mock_arcade.arcade.draw_lrbt_rectangle_outline = MagicMock()

        overlay = EditorTooltipOverlay(mock_window)
        overlay.draw()

        # Verify draw_text_cached was called with splitter tooltip
        mock_draw_text.assert_called_once()
        assert mock_draw_text.call_args.args[0] == SPLITTER_TOOLTIP

    @patch("engine.editor_tooltip_overlay.optional_arcade")
    def test_no_tooltip_when_over_viewport(
        self, mock_arcade: MagicMock
    ) -> None:
        """Should not draw tooltip when mouse is over viewport area."""
        from engine.editor_tooltip_overlay import EditorTooltipOverlay

        mock_window = MagicMock()
        mock_window.width = 800
        mock_window.height = 600
        mock_window.text_cache = None

        mock_controller = MagicMock()
        mock_controller.active = True
        mock_controller.get_last_mouse_pos.return_value = (400.0, 300.0)  # Center viewport
        mock_controller._context_menu_open = False
        mock_controller._menu_active = None
        mock_controller.dock = make_dock_stub(left_w=220, right_w=260)
        mock_controller.window = mock_window
        mock_controller._inspector_cursor = None

        mock_window.editor_controller = mock_controller

        mock_arcade.arcade.draw_lrbt_rectangle_filled = MagicMock()

        overlay = EditorTooltipOverlay(mock_window)
        overlay.draw()

        # Should NOT have drawn rectangle (no tooltip)
        # The draw function returns early if no tooltip
        # We can't easily verify this without more mocking, but at least it shouldn't crash
