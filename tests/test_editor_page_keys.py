"""S12 item 10 (S12-D1): PageUp and PageDown in the legacy editor, with real arcade's key names.

arcade 3.3.3 calls them ``PAGEUP`` and ``PAGEDOWN`` (only engine.arcade_fallback had ``PAGE_UP``). The confirm modal
compared keys with ``arcade.key.PAGE_UP``, and a focused search field's key tuple listed it, so a key reaching either
raised AttributeError out of the key handler."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine import optional_arcade
from engine.editor.editor_confirm_modal_controller import EditorConfirmModalController
from engine.editor_runtime.editor_input_key_handlers import handle_pre_routed_keys

pytestmark = [pytest.mark.fast,
              pytest.mark.skipif(not optional_arcade.has_arcade(),
                                 reason="needs real arcade's key names: the lane runs this on an install with arcade")]


def test_the_confirm_modal_pages_its_message() -> None:
    key = optional_arcade.arcade.key
    modal = EditorConfirmModalController(SimpleNamespace())
    modal.request_confirmation("Delete?", [f"line {i}" for i in range(60)], lambda: None, lambda: None)
    assert modal.handle_input(key.PAGEDOWN, 0) and modal.scroll_y == modal.visible_rows_count
    assert modal.handle_input(key.PAGEUP, 0) and modal.scroll_y == 0
    assert modal.handle_input(key.END, 0)  # (keys past the page keys are reached too)


@pytest.mark.parametrize("name", ["PAGEUP", "PAGEDOWN"])
def test_a_page_key_in_a_focused_search_goes_to_its_panel(name: str) -> None:
    sent: list[int] = []
    search = SimpleNamespace(is_search_focused=lambda: True, get_search_focus=lambda: "assets")

    def assets(key: int, _modifiers: int) -> bool:
        sent.append(key)
        return True

    controller: Any = SimpleNamespace(search=search, _handle_asset_browser_input=assets)
    page = getattr(optional_arcade.arcade.key, name)
    assert handle_pre_routed_keys(controller, page, 0) is True
    assert sent == [page]


def test_page_keys_name_their_shortcuts() -> None:
    """A keymap override "PageUp" / "Ctrl+PageDown" matches the key (the resolver named them by PAGE_UP: "")."""
    from engine.editor.shortcut_resolver_model import normalize_shortcut_event

    key = optional_arcade.arcade.key
    assert normalize_shortcut_event(key.PAGEUP, 0) == "PageUp"
    assert normalize_shortcut_event(key.PAGEDOWN, key.MOD_CTRL) == "Ctrl+PageDown"
