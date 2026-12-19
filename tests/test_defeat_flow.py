"""#806 E26: what a defeat does (engine.game_runtime.defeat): config defeat_mode "game_over" (the default, the screen as
always) or "respawn" (back in a room, through the ordinary room load, finished by ``settle`` once that load has run).
The decisions, without a window."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.config import EngineConfig
from engine.events import MeshEventBus
from engine.game_runtime.defeat import PENDING, player_defeated, respawn_target, settle

pytestmark = pytest.mark.fast

HERE = "scenes/arena.json"


def _cfg(**kw: Any) -> EngineConfig:
    return EngineConfig(**kw)


def test_the_default_is_the_game_over_screen() -> None:
    assert EngineConfig().defeat_mode == "game_over"
    assert respawn_target(EngineConfig(), HERE) is None
    assert respawn_target(_cfg(respawn_room="scenes/camp.json", respawn_spawn="camp"), HERE) is None  # (mode decides)


def test_respawn_defaults_to_the_room_of_the_defeat_where_it_puts_its_player() -> None:
    assert respawn_target(_cfg(defeat_mode="respawn"), HERE) == (HERE, None)


def test_respawn_in_the_chosen_room_at_the_chosen_spot() -> None:
    cfg = _cfg(defeat_mode="respawn", respawn_room=" scenes/camp.json ", respawn_spawn="campfire")
    assert respawn_target(cfg, HERE, room_exists=lambda room: True) == ("scenes/camp.json", "campfire")


def test_a_chosen_room_that_is_not_there_is_the_game_over_screen() -> None:
    cfg = _cfg(defeat_mode="respawn", respawn_room="scenes/gone.json")
    assert respawn_target(cfg, HERE, room_exists=lambda room: False) is None
    assert respawn_target(_cfg(defeat_mode="respawn"), HERE, room_exists=lambda room: False) == (HERE, None)  # (its own)
    assert respawn_target(_cfg(defeat_mode="respawn"), None) is None  # (no room at all: nowhere to come back)


class _Health:
    def __init__(self, hp: float) -> None:
        self.hp, self.max_hp = hp, 10.0


Health = type("Health", (_Health,), {})  # (matched by its class name, as the engine does)


class _Game:
    """A window as far as defeat uses it: a room load asked for stays queued until ``load`` runs it."""

    def __init__(self, cfg: EngineConfig) -> None:
        self.engine_config, self.event_bus, self.asked = cfg, MeshEventBus(), []
        self.game_state_controller = SimpleNamespace(state=object())
        self.cutscene_controller = None
        self.ui_controller = None
        self.player_hud = None
        self.game_over, self.paused, self.game_over_screen = False, False, SimpleNamespace(visible=False)
        self.player = SimpleNamespace(mesh_behaviours_runtime=[Health(3)])
        self.scene_controller = SimpleNamespace(room_path=HERE, current_scene_path=HERE, loaded_scene_file=HERE,
                                                _pending_scene_path=None, _find_player_sprite=lambda: None)
        self.heard: dict[str, list[dict[str, Any]]] = {"player_defeated": [], "player_respawned": []}
        for kind, seen in self.heard.items():
            self.event_bus.subscribe(kind, lambda event, seen=seen: seen.append(dict(event.payload)))

    def set_next_spawn_point(self, spawn: str) -> None:
        self.asked.append(("spawn", spawn))

    def request_scene_change(self, room: str) -> None:
        self.asked.append(("room", room))
        self.scene_controller._pending_scene_path = room

    def load(self, room: str = HERE, *, player: bool = True) -> None:
        """The queued load runs: ``room`` is built (with or without a player)."""
        controller = self.scene_controller
        controller._pending_scene_path, controller.current_scene_path, controller.room_path = None, room, room
        controller.loaded_scene_file = room
        controller._find_player_sprite = (lambda: self.player) if player else (lambda: None)


def test_game_over_mode_says_so_and_asks_for_no_room() -> None:
    game = _Game(EngineConfig())
    assert player_defeated(game) is False
    assert game.heard["player_defeated"] == [{"scene": HERE, "mode": "game_over"}]
    assert game.asked == [] and getattr(game, PENDING, None) is None


def test_respawn_asks_once_and_finishes_only_after_its_room_has_loaded() -> None:
    game = _Game(_cfg(defeat_mode="respawn", respawn_spawn="camp"))
    assert player_defeated(game) is True
    assert game.asked == [("spawn", "camp"), ("room", HERE)]
    assert player_defeated(game) is True  # (again before the room is back: no second load, no game over)
    assert game.asked == [("spawn", "camp"), ("room", HERE)]
    assert game.heard["player_defeated"] == [{"scene": HERE, "mode": "respawn"}]
    settle(game)  # (the load hasn't run: nothing yet)
    assert game.heard["player_respawned"] == [] and getattr(game, PENDING) is not None
    game.load()
    settle(game)
    assert game.heard["player_respawned"] == [{"scene": HERE, "spawn": "camp"}]
    assert game.player.mesh_behaviours_runtime[0].hp == 10.0 and getattr(game, PENDING) is None
    settle(game)
    assert len(game.heard["player_respawned"]) == 1


@pytest.mark.parametrize("how", ["another_room", "new_game"])
def test_a_load_that_is_not_the_respawns_drops_it(how: str) -> None:
    """A Continue that took over the fade loads its save file, New Game / Studio Play or Stop begins a new session:
    neither is the respawn (no full HP, no event), and nothing is left pending."""
    game = _Game(_cfg(defeat_mode="respawn"))
    assert player_defeated(game) is True
    if how == "new_game":
        game.game_state_controller.state = object()  # (GameStateController.replace_state)
    game.load("saves/slot1.json" if how == "another_room" else HERE)
    settle(game)
    assert game.heard["player_respawned"] == [] and game.player.mesh_behaviours_runtime[0].hp == 3
    assert getattr(game, PENDING) is None
    assert player_defeated(game) is True and len(game.asked) == 2  # (a later defeat respawns again)


def test_a_respawn_that_brings_no_player_back_is_the_game_over_screen() -> None:
    """Its load failed or was refused: the defeated player is gone, so the game ends as without the setting, never a
    room left without its player."""
    game = _Game(_cfg(defeat_mode="respawn"))
    player_defeated(game)
    game.load(player=False)
    settle(game)
    assert game.game_over and game.paused and game.game_over_screen.visible
    assert game.heard["player_respawned"] == [] and getattr(game, PENDING) is None


def test_a_defeat_before_the_tick_settled_the_last_respawn_finishes_it_first() -> None:
    game = _Game(_cfg(defeat_mode="respawn"))
    player_defeated(game)
    game.load()
    assert player_defeated(game) is True  # (killed on the frame it came back)
    assert len(game.heard["player_respawned"]) == 1 and game.asked == [("room", HERE), ("room", HERE)]
