"""TD4-Z (B-09): the three menus that start or load a game ask the open legacy editor about unsaved edits first, through
one function (``engine.ui_element.ask_about_unsaved_edits``)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.main_menu import MainMenuBehaviour
from engine.game_runtime import scene_flow
from engine.ui_overlays.main_menu_overlay import MainMenuOverlay
from engine.ui_overlays.pause_menu import PauseMenu

pytestmark = pytest.mark.fast


def _new_game(menu: Any) -> None:
    menu.start_new_game()


def _load_selected(menu: Any) -> None:
    menu.save_slots, menu.selected_save_index = ["slot"], 0
    menu.load_selected_save()


def _continue(menu: Any) -> None:
    menu._continue_slot = "slot"
    menu._handle_continue()


@pytest.mark.parametrize(("menu_class", "use", "reason"), [
    (MainMenuOverlay, MainMenuOverlay._handle_start_game, "Start Game"),
    (MainMenuOverlay, _continue, "Load Game"),
    (PauseMenu, lambda menu: menu._load_slot("slot"), "Load Game"),
    (MainMenuBehaviour, _new_game, "Start New Game"),
    (MainMenuBehaviour, _load_selected, "Load Game"),
])
def test_a_menu_waits_for_the_answer_about_unsaved_edits(menu_class: Any, use: Any, reason: str,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    went: list[str] = []
    monkeypatch.setattr(scene_flow, "new_game", lambda _window, **_kwargs: went.append("game") or SimpleNamespace(
        refused=False, started=False))
    monkeypatch.setattr(scene_flow, "continue_game", lambda _manager, _slot: went.append("game") or True)
    asked: list[tuple[str, Any]] = []

    def used(editor: Any) -> list[str]:
        menu = menu_class.__new__(menu_class)
        menu.window = SimpleNamespace(editor_controller=editor, save_manager=object(), paused=True)
        menu.close = lambda: None
        went.clear()
        use(menu)
        return list(went)

    def editor(active: bool, unsaved: bool) -> Any:
        return SimpleNamespace(active=active, confirm_unsaved_changes=lambda *ask: asked.append(ask) or unsaved)

    assert used(None) == used(editor(active=False, unsaved=True)) == ["game"] and asked == [], "a game: nobody asks"
    assert used(editor(active=True, unsaved=False)) == ["game"]
    asked.clear()
    assert used(editor(active=True, unsaved=True)) == [] and [ask[0] for ask in asked] == [reason]
    asked[0][1]()  # (the person agrees)
    assert went == ["game"]
