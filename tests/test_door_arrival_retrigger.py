"""A touch door (``SceneTransition`` with ``trigger_on_touch``) the player is already standing in when it first looks
(the room loaded with them there: a door's arrival spot, a save loaded, a respawn; or the door was made, or its touch
turned on, where they stand) counts as already crossed until they step out. Walking back in is a crossing, asked once
(E31). Before, such a door asked at once: two rooms whose arrival spots lay in each other's doors sent the player back
and forth. In an HD-2D room a picture stands up (north) from its feet, so an arrival spot just south of a north door
overlaps it with the feet more than a metre clear (the reported case: 0.84 m below a 76.8 x 19.2 px door's centre).

Real windows and rooms: tests/test_door_arrival_retrigger_window.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from engine.behaviours.scene_transition import SceneTransition
from engine.hd2d.placement import PIXELS_PER_METRE as M

pytestmark = pytest.mark.fast

DOOR = (320.0, 600.0)  # px: a north-edge door's centre
AREA = (76.8, 19.2)  # px: the reported door's area
ARRIVAL_Y = DOOR[1] - 0.84 * M  # the reported arrival spot (the player picture's centre), 0.84 m below the door's centre
OUT_Y = ARRIVAL_Y - 1.0 * M  # a metre further south: out of the doorway


class Picture(SimpleNamespace):
    """A sprite as the door reads it: a 32 x 48 px picture (an HD-2D billboard stands up from its bottom edge)."""

    @property
    def left(self) -> float:
        return float(self.center_x - 16)

    @property
    def right(self) -> float:
        return float(self.center_x + 16)

    @property
    def bottom(self) -> float:
        return float(self.center_y - 24)

    @property
    def top(self) -> float:
        return float(self.center_y + 24)


def _flat_world() -> Any:
    """An HD-2D room's World: sculpted ground, flat at 0 where the door is (one bump far from it)."""
    from engine import project_ops as ops
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.world import build_world

    room = {"entities": [], "settings": {"world_width": 1024, "world_height": 768,
                                         "hd2d": {"ground": {"to": [1024, 768]}}}}
    hd2d = ops.sculpt_terrain_stroke(room, "raise", [[900, 100, 40]], 64)["settings"]["hd2d"]
    world = build_world(parse_hd2d(hd2d), [], lambda rel: rel)[0]
    assert world is not None
    return world


def _door(kind: str, player: Picture, flags: dict[str, bool] | None = None, **config: Any
          ) -> tuple[SceneTransition, MagicMock]:
    """A walk-in door at DOOR with the reported area, in a 2D room (no World) or an HD-2D one."""
    data = {"id": "door", "name": "Door", "x": DOOR[0], "y": DOOR[1], "elevation": 0.0, **config.pop("data", {})}
    entity = MagicMock(mesh_name="Door", center_x=DOOR[0], center_y=DOOR[1], mesh_entity_data=data,
                       mesh_behaviours_runtime=[])
    window = MagicMock()
    known = flags if flags is not None else {}
    window.get_flag = lambda name, default=False: known.get(name, default)
    window.hd2d_world = _flat_world() if kind == "hd2d" else None
    window.scene_controller = SimpleNamespace(all_sprites=[player])
    settings = {"target_scene": "other.json", "trigger_on_touch": True, "allow_interact": False,
                "area_width": AREA[0], "area_height": AREA[1], **config}
    return SceneTransition(entity, window, **settings), window


def _hero(y: float = ARRIVAL_Y) -> Picture:
    return Picture(center_x=DOOR[0], center_y=y, mesh_tag="player", mesh_name="Hero",
                   mesh_entity_data={"elevation": 0.0})


def _frames(door: SceneTransition, n: int = 5) -> None:
    for _ in range(n):
        door.update(1 / 60)


@pytest.mark.parametrize("kind", ["2d", "hd2d"])
def test_arriving_in_a_doorway_is_not_a_crossing_until_the_player_steps_out_and_back(kind: str) -> None:
    hero = _hero()
    assert hero.top > DOOR[1] - AREA[1] / 2, "the arrival spot's picture overlaps the door (its feet don't)"
    assert DOOR[1] - AREA[1] / 2 - hero.bottom > 1.0 * M, "the feet are more than a metre clear"
    door, window = _door(kind, hero)
    _frames(door)
    window.request_scene_change.assert_not_called()  # arrived in it: no crossing
    hero.center_y = OUT_Y  # out of the doorway
    _frames(door)
    window.request_scene_change.assert_not_called()
    hero.center_y = ARRIVAL_Y  # and back in: a crossing, asked once however long they stand there (E31)
    _frames(door)
    window.request_scene_change.assert_called_once_with("other.json")
    assert window.emit_signal.call_count == 1  # one scene_transition
    hero.center_y = OUT_Y  # out and in again: another crossing
    _frames(door, 1)
    hero.center_y = ARRIVAL_Y
    _frames(door)
    assert window.request_scene_change.call_count == 2


@pytest.mark.parametrize("kind", ["2d", "hd2d"])
def test_a_player_who_walked_in_is_taken_through_on_the_first_frame_in_the_doorway(kind: str) -> None:
    hero = _hero(OUT_Y)
    door, window = _door(kind, hero)
    _frames(door, 1)
    hero.center_y = ARRIVAL_Y
    door.update(1 / 60)
    window.request_scene_change.assert_called_once_with("other.json")


def test_only_its_own_level_counts_in_an_hd2d_room() -> None:
    """One arrived on another floor over the doorway isn't in it: walking down into it, on the door's level, crosses."""
    hero = _hero()
    hero.mesh_entity_data["elevation"] = 3.0 * M
    door, window = _door("hd2d", hero)
    _frames(door)
    hero.mesh_entity_data["elevation"] = 0.0
    _frames(door)
    window.request_scene_change.assert_called_once_with("other.json")


@pytest.mark.parametrize("how", ["show_when", "require_flags"])
def test_a_door_shown_or_unlocked_over_a_player_who_arrived_in_it_waits_for_a_step_out(how: str) -> None:
    flags = {"open": False}
    hero = _hero()
    if how == "show_when":
        door, window = _door("2d", hero, flags)
        door.entity.mesh_behaviours_runtime = [ConditionalActivator(flags)]
    else:
        door, window = _door("2d", hero, flags, data={"require_flags": ["open"]})
    _frames(door)
    flags["open"] = True  # shown / unlocked while they still stand where they arrived
    _frames(door)
    window.request_scene_change.assert_not_called()
    hero.center_y = OUT_Y
    _frames(door, 1)
    hero.center_y = ARRIVAL_Y
    _frames(door)
    window.request_scene_change.assert_called_once_with("other.json")


@pytest.mark.parametrize("how", ["show_when", "require_flags"])
def test_a_door_shown_or_unlocked_over_a_player_who_walked_into_it_asks(how: str) -> None:
    """As before (E31's flag gate test): one who walked in while it was hidden or locked goes through when it opens."""
    flags = {"open": False}
    hero = _hero(OUT_Y)
    if how == "show_when":
        door, window = _door("2d", hero, flags)
        door.entity.mesh_behaviours_runtime = [ConditionalActivator(flags)]
    else:
        door, window = _door("2d", hero, flags, data={"require_flags": ["open"]})
    _frames(door, 1)
    hero.center_y = ARRIVAL_Y
    _frames(door)
    window.request_scene_change.assert_not_called()  # hidden / locked
    flags["open"] = True
    _frames(door)
    window.request_scene_change.assert_called_once_with("other.json")


def test_touch_turned_on_under_the_player_waits_for_a_step_out() -> None:
    hero = _hero(OUT_Y)
    door, window = _door("2d", hero)
    _frames(door, 1)  # (it looked, with nobody in it)
    door.trigger_on_touch = False
    _frames(door, 1)
    hero.center_y = ARRIVAL_Y  # in it while it isn't a walk-in door
    _frames(door)
    door.trigger_on_touch = True
    _frames(door)
    window.request_scene_change.assert_not_called()
    hero.center_y = OUT_Y
    _frames(door, 1)
    hero.center_y = ARRIVAL_Y
    _frames(door)
    window.request_scene_change.assert_called_once_with("other.json")


def test_the_interact_key_still_uses_a_door_the_player_arrived_in() -> None:
    hero = _hero()
    door, window = _door("2d", hero, allow_interact=True)
    _frames(door)
    window.request_scene_change.assert_not_called()
    assert door.can_interact_with(hero)
    door.on_interact(window, hero)
    window.request_scene_change.assert_called_once_with("other.json")


def test_the_interaction_debugger_knows_a_player_who_arrived_in_the_doorway_isnt_taken_through() -> None:
    from engine.runtime_diagnose import _touch

    hero = _hero()
    door, _window = _door("2d", hero)

    def not_asked_yet() -> bool:
        rules = _touch(door.entity, hero, door, lambda _name: False)["rules"]
        return bool(next(r for r in rules if r["code"] == "not_asked_yet")["ok"])

    assert not_asked_yet() is False, "before its first look: that look latches them, it doesn't take them through"
    _frames(door)
    assert not_asked_yet() is False, "arrived in it"
    hero.center_y = OUT_Y
    _frames(door, 1)
    hero.center_y = ARRIVAL_Y
    assert not_asked_yet() is True, "walked in: the next frame takes them through"


class ConditionalActivator:
    """A "Show when" as the door asks it (by the behaviour's name)."""

    def __init__(self, flags: dict[str, bool]) -> None:
        self.flags = flags

    def _requirements_met(self) -> bool:
        return self.flags["open"]

