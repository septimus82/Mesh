"""TD3-T2b-2: ``EditorWindow`` (engine/editor_window.py), the legacy editor's narrow view of ``GameWindow``.

mypy can't prove the Protocol's members exist on ``GameWindow``: the class derives from arcade's untyped ``Window``
(an ``Any`` base), so the static assignment below holds for any member list. Two runtime checks do that work:

- in every lane, each member is a name of the real window's manifest (tests/fixtures/game_window_attributes.txt,
  regenerated from a real window by tests/test_fake_only_window_attributes.py) or of arcade's own ``Window``;
- in the gpu lane, each member is present on a real hidden ``GameWindow`` straight after construction (a member the
  editor creates on first use would be an ``AttributeError`` for a plain ``window.x`` read).
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from engine import optional_arcade
from engine.editor_window import EditorWindow
from tests._fake_window import window_attributes

if TYPE_CHECKING:
    from engine.game import GameWindow

pytestmark = [pytest.mark.integration]

SOURCE = Path(__file__).resolve().parents[1] / "engine" / "editor_window.py"
# Real-window members the manifest scan (tests/test_fake_only_window_attributes.py) does not list, and that are not
# class attributes of arcade.Window: ``camera`` is created by arcade's Window.__init__, ``player_hud`` by the UI
# dispatcher's init helper, ``command_palette_help_enabled`` is GameWindow.__init__'s annotated default. The gpu-lane
# test below checks each of them on a real window.
_NOT_IN_THE_MANIFEST = {"camera", "player_hud", "command_palette_help_enabled"}


def _game_window_is_an_editor_window(window: GameWindow) -> EditorWindow:
    """The one static check (mypy; never called): a GameWindow is accepted wherever an EditorWindow is."""
    return window


def _members() -> list[str]:
    cls = next(n for n in ast.parse(SOURCE.read_text(encoding="utf-8")).body if isinstance(n, ast.ClassDef))
    names: list[str] = []
    for node in cls.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.append(node.target.id)
        elif isinstance(node, ast.FunctionDef) and node.name not in names:
            names.append(node.name)
    return names


def test_the_protocol_lists_members_and_no_duplicates() -> None:
    members = _members()
    assert len(members) > 50
    assert len(members) == len(set(members))


def test_every_member_is_an_attribute_of_the_real_window() -> None:
    known = set(window_attributes()) | _NOT_IN_THE_MANIFEST
    if optional_arcade.has_arcade():
        known |= {n for n in dir(optional_arcade.arcade.Window) if not n.startswith("__")}
    else:
        known |= {"width", "height", "close", "set_mouse_cursor", "_mouse_x", "_mouse_y"}
    assert sorted(set(_members()) - known) == []


@pytest.mark.skipif(
    os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
    reason="real-GPU window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)",
)
def test_every_member_exists_on_a_freshly_built_game_window() -> None:
    from tests._b01_arena import close_window, make_window

    window: Any = make_window()
    try:
        missing = [name for name in _members() if not hasattr(window, name)]
        assert missing == []
    finally:
        close_window(window)
