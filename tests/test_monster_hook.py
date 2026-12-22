"""TD4-G2 (owner decision D5, plan Q7a): the monster game's battle mode, battle and party-view methods, debug-battle
starters and the debug keys' console help come from its one install call (engine.monster.extension); game.py and the
console hold none of it. Headless: the GameWindow here is built with its subsystems stubbed (no GL)."""

from __future__ import annotations

import types
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from engine.console_controller import ConsoleController
from engine.game_state_controller import GameStateController
from engine.monster import extension
from engine.monster.battle_mode import MonsterBattleMode
from engine.monster.battle_model import MonsterInstance
from engine.monster.companion_mind import bonded_starter_companion_mind
from engine.monster.data_load import load_battle_terms, load_monster_catalog
from engine.monster.egg_lifecycle import create_breeding_egg
from engine.monster.overworld_egg_steps import OVERWORLD_PIXELS_PER_EGG_STEP
from engine.paths import resolve_monster_data_dir
from engine.tooling.generate_docs import _fetch_console_help_sections
from tests._typing import as_any
from tests.test_game_window_init_order_contract import _build_window_with_editor_restore

pytestmark = pytest.mark.fast

_METHODS = ("start_monster_battle", "end_monster_battle", "open_monster_party_view", "start_debug_monster_battle",
            "start_debug_trainer_monster_battle", "start_debug_companion_monster_battle")


def _stub_window() -> Any:
    window = types.SimpleNamespace(console_log=MagicMock(),
                                   engine_config=types.SimpleNamespace(_mesh_launch_mode="play"),  # (mesh play: S1 D4)
                                   scene_controller=types.SimpleNamespace(current_scene_path="scenes/test_scene.json"))
    window.console_controller = ConsoleController(as_any(window))
    window.game_state_controller = GameStateController(as_any(window))
    extension.install_monster_extension(as_any(window))
    return window


def test_a_game_window_installs_the_monster_game_once() -> None:
    class PassiveEditor:
        def __init__(self, window: Any) -> None:
            self.window = window

    with patch.object(extension, "install_monster_extension", wraps=extension.install_monster_extension) as install:
        window = _build_window_with_editor_restore(PassiveEditor)
    install.assert_called_once_with(window)
    assert isinstance(window.monster_battle_mode, MonsterBattleMode)
    assert window.monster_battle_mode.window is window
    assert window.monster_battle_mode_active is False
    for name in _METHODS:
        method = getattr(window, name)
        assert (method.func, method.args) == (getattr(extension, name), (window,)), name


def test_the_debug_starter_runs_the_battle_through_the_window_battle_mode() -> None:
    window = _stub_window()
    window.monster_battle_mode = MagicMock(active=False)

    window.start_debug_monster_battle()
    window.end_monster_battle("won")

    kwargs = window.monster_battle_mode.start_battle.call_args.kwargs
    assert kwargs["return_context"] == {"source": "debug_key", "scene_path": "scenes/test_scene.json"}
    assert (kwargs["player_monster"].species.id, kwargs["opponent_monster"].species.id) == ("sproutling", "shelltide")
    window.monster_battle_mode.end_battle.assert_called_once_with("won")


def test_the_console_itself_lists_no_monster_key() -> None:
    bare = dict(ConsoleController(as_any(types.SimpleNamespace())).help_sections())["hotkeys"]
    assert not {"F7", "F8", "F12"} & {key for key, _ in bare}


@pytest.mark.parametrize("where", ["installed window's console", "docs/console.md generator"])
def test_the_debug_keys_help_lines_keep_their_places_in_the_console_hotkeys(where: str) -> None:
    sections = (_stub_window().console_controller.help_sections() if where.startswith("installed")
                else _fetch_console_help_sections())
    hotkeys = dict(sections)["hotkeys"]
    keys = [key for key, _ in hotkeys]
    at = keys.index("F7")
    assert keys[at - 1:at + 3] == ["F2", "F7", "F8", "F9"]
    assert keys[keys.index("F12") - 1:keys.index("F12") + 2] == ["F11", "F12", "Ctrl+F12"]
    assert hotkeys[at:at + 2] == [("F7", "Start debug trainer monster battle (debug)"),
                                  ("F8", "Start debug companion monster battle (debug)")]
    assert hotkeys[keys.index("F12")] == ("F12", "Start debug wild monster battle (debug)")


def test_the_hatch_notice_names_the_species_title_cased() -> None:
    window = _stub_window()
    catalog, validation = load_monster_catalog(resolve_monster_data_dir())
    terms, _ = load_battle_terms(resolve_monster_data_dir())
    assert validation.ok and catalog is not None
    sprout = catalog.species["sproutling"]
    create_breeding_egg(window.game_state_controller.state.values, hatch_steps=1, mind=bonded_starter_companion_mind(),
                        offspring=MonsterInstance(sprout, level=1, known_moves=sprout.learnset))

    window.game_state_controller.record_overworld_walk_distance(OVERWORLD_PIXELS_PER_EGG_STEP)

    lines = [call.args[0] for call in window.console_log.call_args_list]
    assert terms.format_egg_hatched(name="Sproutling") in lines
