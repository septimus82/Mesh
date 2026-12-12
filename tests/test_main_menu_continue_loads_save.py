from __future__ import annotations

import shutil
import types
from pathlib import Path

import pytest

import engine.optional_arcade as optional_arcade
from engine.save_manager import SaveManager
from engine.savegame import SaveGameV1, save_savegame
from engine.ui import MainMenuOverlay
from tests._save_store_worker import menu_project
from tests._typing import as_any

pytestmark = pytest.mark.fast

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class _Window:
    """D2: Continue is the game's SaveManager's (its newest slot; with none, the older save_1.json)."""

    def __init__(self, saves: Path) -> None:
        self.save_manager = SaveManager(self, save_dir=saves)  # type: ignore[arg-type]
        self.width = 800
        self.height = 600
        self.paused = False
        self.scene_changes: list[str] = []
        self.game_state_controller = types.SimpleNamespace(state=types.SimpleNamespace(flags={"x": True}))

    def request_scene_change(self, scene_path: str) -> None:
        self.scene_changes.append(str(scene_path))


def test_main_menu_continue_loads_save(tmp_path: Path, monkeypatch) -> None:
    save_path = tmp_path / "savegame.json"
    monkeypatch.setenv("MESH_SAVEGAME_PATH", str(save_path))
    menu_project(tmp_path, monkeypatch)  # (the chosen project is tmp_path, its saves too: never the checkout's, S6b)

    save = SaveGameV1(
        scene_path="scenes/door_field.json",
        player_x=10.0,
        player_y=20.0,
        flags={"demo.objective_started": True},
    )
    save_savegame(save_path, save)

    window = _Window(tmp_path / "saves")
    menu = MainMenuOverlay(as_any(window))
    menu.open()
    if getattr(menu, "state", "") == "project_browser":
        # "Use current repo" (#675: a recent project left by an earlier test is another project, which starts afresh
        # at its own start scene)
        menu._project_index = [item["kind"] for item in menu._project_items()].index("current")
        menu._activate_project_selection()
    assert menu.visible is True

    # Continue is first when present.
    menu.on_key_press(optional_arcade.arcade.key.ENTER, 0)

    assert window.scene_changes == ["scenes/door_field.json"]
    assert window.paused is False
    assert menu.visible is False
    assert window.game_state_controller.state.flags.get("demo.objective_started") is True


def test_main_menu_continue_loads_the_newest_slot_before_save_1(tmp_path: Path, monkeypatch) -> None:
    """D2: a slot is the canonical save; save_1.json is Continue's only when no slot loads."""
    monkeypatch.setenv("MESH_SAVEGAME_PATH", str(tmp_path / "save_1.json"))
    menu_project(tmp_path, monkeypatch)  # (the chosen project is tmp_path, its saves too: never the checkout's, S6b)
    save_savegame(tmp_path / "save_1.json", SaveGameV1(scene_path="scenes/door_field.json", player_x=1.0,
                                                       player_y=2.0, flags={}))
    (tmp_path / "saves").mkdir()
    shutil.copyfile(FIXTURES / "saved_world" / "pre390_2d.json", tmp_path / "saves" / "slot1.json")
    from tests._save_store_worker import Window  # (a window a slot restores into: game state, room, saves)

    window = Window(tmp_path / "saves")
    window.scene_loader.saved_room.side_effect = lambda room, **_kw: {"entities": []}
    menu = MainMenuOverlay(as_any(window))
    menu.open()
    menu.state = "main"
    menu.on_key_press(optional_arcade.arcade.key.ENTER, 0)  # (Continue, first)
    assert window.scene_changes == [str(tmp_path / "saves" / "slot1.json")]
    assert menu.visible is False
