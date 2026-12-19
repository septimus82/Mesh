"""#806 E49: a game's own autosave can save without the "Game saved" toast (save_game(slot, quiet=True)); a player's
save still says so, and a quiet save that fails still says that."""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

HERO = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "sprite": PIC}


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def test_a_quiet_save_writes_the_slot_without_a_toast(arena: Arena) -> None:
    arena.write_room(HERO)
    arena.enter()
    arena.window.player_hud.clear_toasts()
    assert arena.manager.save_game("autosave", quiet=True) is True
    assert (arena.saves / "autosave.json").is_file()
    assert "Game saved" not in arena.toasts()
    assert arena.manager.save_game("slot1") is True
    assert "Game saved" in arena.toasts()


def test_a_quiet_save_that_fails_still_says_so(arena: Arena) -> None:
    arena.write_room(HERO)
    arena.enter()
    arena.window.player_hud.clear_toasts()
    (arena.saves / "autosave.json").mkdir(parents=True)  # (a folder where the file goes: the write fails)
    assert arena.manager.save_game("autosave", quiet=True) is False
    assert any("save" in t.lower() for t in arena.toasts())
