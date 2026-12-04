"""#806 E26: what a defeat does (engine.game_runtime.defeat): config defeat_mode "game_over" (the default, the screen as
always) or "respawn" (back in a room, through the ordinary room load). The decision, without a window."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.config import EngineConfig
from engine.events import MeshEventBus
from engine.game_runtime.defeat import PENDING, player_defeated, respawn_target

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


def _window(cfg: EngineConfig) -> Any:
    asked: list[tuple[str, Any]] = []
    window = SimpleNamespace(
        engine_config=cfg, event_bus=MeshEventBus(), scene_controller=SimpleNamespace(room_path=HERE), asked=asked,
        set_next_spawn_point=lambda spawn: asked.append(("spawn", spawn)),
        request_scene_change=lambda room: asked.append(("room", room)))
    return window


def _heard(window: Any, event_type: str) -> list[dict[str, Any]]:
    heard: list[dict[str, Any]] = []
    window.event_bus.subscribe(event_type, lambda event: heard.append(dict(event.payload)))
    return heard


def test_game_over_mode_says_so_and_asks_for_no_room() -> None:
    window = _window(EngineConfig())
    heard = _heard(window, "player_defeated")
    assert player_defeated(window) is False
    assert heard == [{"scene": HERE, "mode": "game_over"}]
    assert window.asked == []


def test_respawn_asks_for_the_room_once_however_often_the_player_falls() -> None:
    window = _window(_cfg(defeat_mode="respawn", respawn_spawn="camp"))
    heard = _heard(window, "player_defeated")
    assert player_defeated(window) is True
    assert window.asked == [("spawn", "camp"), ("room", HERE)]
    assert player_defeated(window) is True  # (again before the room is back: no second load, no game over)
    assert window.asked == [("spawn", "camp"), ("room", HERE)]
    assert heard == [{"scene": HERE, "mode": "respawn"}]
    assert getattr(window, PENDING) is not None
