"""A hidden player a cutscene moved: the mark that they may be put down names the place the cutscene left them, so a
height a script gives them while they are hidden is theirs (it is no longer taken for the cutscene's carrying)."""

from __future__ import annotations

import pytest

from engine.cutscene_controller import CutsceneController
from engine.hd2d.world import World, elevation_of, place_of
from tests.test_movers_hd2d import (  # noqa: F401  # (no_2d_walls and world: fixtures)
    DT,
    MOMENT,
    P,
    at,
    character,
    no_2d_walls,
    play,
    room_of,
    world,
)

pytestmark = pytest.mark.fast


def test_the_cutscene_marks_the_place_not_just_true(world: World) -> None:  # noqa: F811
    hero = character(10, 12, tag="player", name="hero", behaviour="PlayerController")
    window = room_of(world, hero)
    scenes = CutsceneController(window)
    window.cutscene_controller = scenes
    x, y = at(16, 8)
    scenes.register_cutscenes([{"id": "walk", "steps": [{"type": "move_entity", "entity": "hero", "x": x, "y": y,
                                                         "duration": 0.0}, {"type": "wait", "duration": 1.0}]}])
    assert scenes.play_cutscene("walk")
    scenes.update(DT)
    assert hero.mesh_hd2d_carried == place_of(hero)


def test_a_height_a_script_gives_a_hidden_player_is_theirs_when_they_are_shown(world: World) -> None:  # noqa: F811
    hero = character(10, 12, tag="player", name="hero", behaviour="PlayerController")
    hero.visible = False
    window = room_of(world, hero)
    scenes = CutsceneController(window)
    window.cutscene_controller = scenes
    x, y = at(16, 8)
    scenes.register_cutscenes([{"id": "walk", "steps": [{"type": "move_entity", "entity": "hero", "x": x, "y": y,
                                                         "duration": 0.0}, {"type": "wait", "duration": 0.2}]}])
    assert scenes.play_cutscene("walk")
    while scenes.is_running:
        scenes.update(DT)
        play(window, 1)
    play(window, MOMENT)
    hero.mesh_entity_data["elevation"] = 2 * P  # (a script lifts them while they are hidden)
    hero.visible = True
    play(window, MOMENT * 2, each=lambda: elevation_of(hero) == 2.0)
