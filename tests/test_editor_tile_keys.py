"""S12 item 9 (keyboard acceptance, legacy editor P2): the tile panel's keys, with real arcade's key names.

``MESH_LEGACY_EDITOR=1 mesh edit`` opens on the tile panel, and ``handle_tile_input`` compared every key past Esc, Up
and Down with ``arcade.key.LEFT_BRACKET``: arcade 3.3.3 calls it ``BRACKETLEFT`` (only engine.arcade_fallback had
``LEFT_BRACKET``), so any other key raised AttributeError out of the key handler."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine import optional_arcade
from engine.editor.editor_tile_controller import EditorTileController

pytestmark = [pytest.mark.fast,
              pytest.mark.skipif(not optional_arcade.has_arcade(),
                                 reason="needs real arcade's key names: the lane runs this on an install with arcade")]


def test_the_tile_panel_takes_any_key_and_brackets_change_the_layer() -> None:
    key = optional_arcade.arcade.key
    assert not hasattr(key, "LEFT_BRACKET"), "real arcade, not the fallback"
    editor = SimpleNamespace(tile_panel_active=True, tile_layers=["ground", "walls", "roof"], tile_layer_index=0,
                             tile_palette=[1, 2, 3], tile_palette_index=0)
    tiles = EditorTileController(editor)

    assert tiles.handle_tile_input(key.A, 0) is False  # (not the panel's: on to the editor's other keys)
    assert tiles.handle_tile_input(key.F5, 0) is False
    assert tiles.handle_tile_input(key.BRACKETRIGHT, 0) is True and editor.tile_layer_index == 1
    assert tiles.handle_tile_input(key.BRACKETLEFT, 0) is True and editor.tile_layer_index == 0
    assert tiles.handle_tile_input(key.BRACKETLEFT, 0) is True and editor.tile_layer_index == 2  # (wraps round)
    assert tiles.handle_tile_input(key.DOWN, 0) is True and editor.tile_palette_index == 1
