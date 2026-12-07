"""#806 E26: a real defeat in a hidden GameWindow. With config defeat_mode "respawn" the player's Health reaching 0
brings them back (no game-over screen) through the ordinary room load, run by the window's own on_update: in the
chosen room at the chosen spawn point, with full health, what the defeat interrupted cleared, ``player_respawned`` said
once the room is up, and a save made afterwards loads. With the transition fade the load runs when the fade-out ends,
and a Continue or New Game that takes over that fade is not treated as the respawn. The default (no setting) still
shows the game-over screen."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine.cutscene_controller import Cutscene, CutsceneStep
from engine.game_runtime.defeat import PENDING
from tests._b01_arena import PIC, Arena, close_window, goblin, hp_of, make_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]


def hero(x: float, y: float, hp: float) -> dict[str, Any]:
    return {"id": "hero", "name": "Hero", "tag": "player", "x": x, "y": y, "sprite": PIC,
            "behaviours": ["Health"], "behaviour_config": {"Health": {"max_hp": 10, "hp": hp}}}


DT = 1 / 60
CAMP = {"id": "camp_marker", "name": "Camp", "tag": "spawn_point", "spawn_id": "camp", "x": 200, "y": 120,
        "sprite": PIC}


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _heard(arena: Arena, event_type: str) -> list[dict[str, Any]]:
    heard: list[dict[str, Any]] = []
    arena.window.event_bus.subscribe(event_type, lambda event: heard.append(dict(event.payload)))
    return heard


def _defeat(arena: Arena) -> None:
    health = next(b for b in arena.by_id("hero").mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(100, source_entity="Goblin")


def _run(arena: Arena, seconds: float) -> None:
    for _ in range(round(seconds / DT)):
        arena.window.on_update(DT)


def _scene(path: Path) -> str:
    return str(path).replace("\\", "/")


def test_without_the_setting_a_defeat_is_the_game_over_screen(arena: Arena) -> None:
    arena.write_room(hero(50, 50, 10), goblin("gob", 90, 50))
    arena.enter()
    defeated = _heard(arena, "player_defeated")
    _defeat(arena)
    window = arena.window
    assert (window.game_over, window.paused, window.game_over_screen.visible) == (True, True, True)
    assert arena.controller._pending_scene_path is None  # (no room load: the screen waits for SPACE, as always)
    assert defeated == [{"scene": _scene(arena.room), "mode": "game_over"}]


def test_respawn_in_the_room_at_its_spawn_point_with_full_health(arena: Arena) -> None:
    cfg = arena.window.engine_config
    cfg.defeat_mode, cfg.respawn_spawn, cfg.respawn_message = "respawn", "camp", "UI_DEFEAT_RESPAWNED"
    arena.write_room(hero(50, 50, 4), CAMP, goblin("gob", 90, 50))  # (the room gives the hero 4 of 10)
    arena.enter()
    window = arena.window
    window.cutscene_controller.active = Cutscene(id="ambush", steps=[CutsceneStep(type="wait", data={"seconds": 9})])
    window.ui_controller.show_dialogue([{"speaker": "Goblin", "text": "Got you!"}], owner="npc")
    window.input_controller.lock_player_input(owner="cutscene")
    respawned = _heard(arena, "player_respawned")
    loaded = _heard(arena, "scene_loaded")

    _defeat(arena)
    assert (window.game_over, window.paused, window.game_over_screen.visible) == (False, False, False)
    assert not window.cutscene_controller.is_running and not window.ui_controller.is_dialogue_active()
    assert respawned == []  # (not before the room is back)
    _run(arena, 2 * DT)  # the respawn's room load, a frame later; finished the frame after

    back = arena.by_id("hero")
    assert (back.center_x, back.center_y, hp_of(back)) == (200, 120, 10)
    assert window.player is back and not window.is_input_locked()
    assert loaded == [{"scene": _scene(arena.room), "entered": False}]  # (a respawn where the player fell: no entry)
    assert respawned == [{"scene": _scene(arena.room), "spawn": "camp"}]
    assert "You were defeated." in arena.toasts()

    _defeat(arena)  # defeated again: back again (the first respawn left nothing pending)
    _run(arena, 2 * DT)
    assert hp_of(arena.by_id("hero")) == 10 and len(respawned) == 2 and not window.game_over


def test_respawn_in_another_room_and_a_save_made_then_loads(arena: Arena) -> None:
    camp = arena.root / "camp.json"
    camp.write_text(json.dumps({"name": "Camp", "schema_version": 1, "version": 1, "layers": [],
                                "entities": [hero(150, 70, 10)]}), encoding="utf-8")
    cfg = arena.window.engine_config
    cfg.defeat_mode, cfg.respawn_room = "respawn", str(camp)
    arena.write_room(hero(50, 50, 10), goblin("gob", 90, 50))
    arena.enter()
    respawned = _heard(arena, "player_respawned")
    _defeat(arena)
    _run(arena, 2 * DT)
    assert arena.controller.room_path == _scene(camp)
    back = arena.by_id("hero")
    assert (back.center_x, back.center_y, hp_of(back)) == (150, 70, 10)
    assert respawned == [{"scene": _scene(camp), "spawn": None}]

    arena.save("slot1")
    assert arena.load("slot1")
    assert arena.controller.room_path == _scene(camp)
    assert hp_of(arena.by_id("hero")) == 10 and not arena.window.game_over


def _fade(arena: Arena, out_s: float = 0.4) -> None:
    cfg = arena.window.engine_config
    cfg.scene_fade_enabled, cfg.scene_fade_out_s, cfg.scene_fade_in_s = True, out_s, 0.2


def test_with_the_fade_on_the_respawn_loads_when_the_fade_out_ends(arena: Arena) -> None:
    cfg = arena.window.engine_config
    cfg.defeat_mode, cfg.respawn_spawn = "respawn", "camp"
    _fade(arena)
    arena.write_room(hero(50, 50, 4), CAMP, goblin("gob", 90, 50))
    arena.enter()
    loads: list[Any] = []
    arena.window.event_bus.subscribe("scene_loaded", loads.append)
    where: list[tuple[float, float]] = []
    arena.window.event_bus.subscribe(
        "player_respawned", lambda event: where.append((arena.window.player.center_x, arena.window.player.center_y)))
    respawned = _heard(arena, "player_respawned")
    _defeat(arena)
    _run(arena, 0.3)  # (fading out: nothing loaded yet)
    assert loads == [] and respawned == [] and arena.window.transition_fade_overlay.is_fading_out
    _run(arena, 0.2)
    assert len(loads) == 1 and respawned == [{"scene": _scene(arena.room), "spawn": "camp"}]
    back = arena.by_id("hero")
    assert (back.center_x, back.center_y, hp_of(back)) == (200, 120, 10)
    assert where == [(200, 120)]  # (said with the player where the change put them)


@pytest.mark.parametrize("how", ["continue", "new_game"])
def test_a_continue_or_new_game_that_takes_over_the_fade_is_not_the_respawn(arena: Arena, how: str) -> None:
    cfg = arena.window.engine_config
    cfg.defeat_mode, cfg.respawn_message = "respawn", "UI_DEFEAT_RESPAWNED"
    arena.write_room(hero(50, 50, 4), goblin("gob", 90, 50))  # (the room gives the hero 4 of 10)
    arena.enter()
    arena.save("slot1")  # (made here: the save's room is the respawn's room too)
    _fade(arena)
    respawned = _heard(arena, "player_respawned")
    _defeat(arena)
    _run(arena, 0.2)  # the player opens the menu while the screen fades out
    if how == "continue":
        assert arena.manager.load_game("slot1")
    else:
        arena.window.game_state_controller.replace_state({})  # (New Game, Studio Play / Stop)
        arena.window.request_scene_change(str(arena.room))
    _run(arena, 0.6)
    assert arena.controller.room_path == _scene(arena.room)
    assert hp_of(arena.by_id("hero")) == 4  # as saved / as the room gives it: no respawn's full health
    assert respawned == [] and "You were defeated." not in arena.toasts()
    assert getattr(arena.window, PENDING) is None

    _defeat(arena)  # and a later defeat still respawns
    _run(arena, 0.7)
    assert len(respawned) == 1 and hp_of(arena.by_id("hero")) == 10 and not arena.window.game_over
