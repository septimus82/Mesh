"""The behaviours' and the renderer's small shared helpers (TD4 X-b): each was two to six copies."""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours import utils
from engine.behaviours.base import param_kind
from engine.behaviours.monster_zone import MonsterZone, zone_rng
from engine.geometry_tools import polygon_signed_area
from engine.hd2d.placement import matmul
from engine.monster import data_load

pytestmark = [pytest.mark.fast]


def test_a_flag_list_is_a_list_or_text() -> None:
    assert utils.flag_names(["a", " b ", "", None, 3]) == ["a", "b", "3"]
    assert utils.flag_names("a; b ,,c") == ["a", "b", "c"]
    assert utils.flag_names(None) == utils.flag_names({"a": True}) == []


def test_a_behaviours_settings_win_over_its_objects_fields() -> None:
    entity = SimpleNamespace(mesh_entity_data={"a": 1, "b": 1})
    assert utils.merge_entity_data(entity, {"b": 2}) == {"a": 1, "b": 2}
    assert entity.mesh_entity_data == {"a": 1, "b": 1}
    assert utils.merge_entity_data(object(), None) == {}


def test_an_event_filter_asks_for_every_value() -> None:
    assert utils.payload_matches({}, {"a": 1})
    assert utils.payload_matches({"a": 1}, {"a": 1, "b": 2})
    assert not utils.payload_matches({"a": 1, "b": 3}, {"a": 1, "b": 2})


@pytest.mark.parametrize(
    ("state", "blocked"),
    [({}, False), ({"paused": True}, True), ({"game_over": True}, True), ({"is_dialogue_active": lambda: True}, True),
     ({"is_input_locked": lambda: True}, True), ({"is_input_locked": lambda: 1}, False), ({"is_dialogue_active": None}, False)],
)
def test_combat_waits_for_a_pause_a_talk_or_a_cutscene(state: dict[str, Any], blocked: bool) -> None:
    window: Any = SimpleNamespace(**{"paused": False, "game_over": False, "is_dialogue_active": lambda: False,
                                     "is_input_locked": lambda: False, **state})
    assert utils.play_blocked(window) is blocked


def test_a_pad_that_fails_or_is_missing_stops_nothing() -> None:
    felt: list[Any] = []
    pads: list[Any] = [None, SimpleNamespace(manager=None), SimpleNamespace(manager=SimpleNamespace(rumble=lambda *a: 1 / 0)),
                       SimpleNamespace(manager=SimpleNamespace(rumble=lambda *a: felt.append(a)))]
    for pad in pads:
        window: Any = SimpleNamespace(input_controller=pad)
        utils.try_rumble(window, 1, 2)
    assert felt == [(1.0, 2.0, 0)]


def test_a_targets_id_is_its_authored_one_else_its_name() -> None:
    assert utils.chased_id(SimpleNamespace(mesh_entity_data={"entity_id": " e "}, mesh_name="n")) == "e"
    assert utils.chased_id(SimpleNamespace(mesh_entity_data={"id": 5}, mesh_name=" n ")) == "n"
    assert utils.chased_id(object()) == ""


def test_the_rooms_objects_and_grid() -> None:
    grid = SimpleNamespace(world_to_tile=len, tile_center_world=len)
    window: Any = SimpleNamespace(scene_controller=SimpleNamespace(
        get_all_entities=lambda: (1, 2), all_sprites=[3], get_nav_grid=lambda: grid))
    assert (utils.scene_sprites(window), utils.path_grid(window)) == ([1, 2], grid)
    window.scene_controller = SimpleNamespace(all_sprites=(3,), get_nav_grid=lambda: SimpleNamespace(world_to_tile=len))
    assert (utils.scene_sprites(window), utils.path_grid(window)) == ([3], None)
    window.scene_controller = None
    assert (utils.scene_sprites(window), utils.path_grid(window)) == ([], None)


def test_a_parameters_kind() -> None:
    assert [param_kind(t) for t in (int, "float", bool, tuple, "object", str, None)] == [
        "int", "float", "bool", "array", "object", "string", "string"]


def _zone(**window: Any) -> Any:
    zone: Any = object.__new__(MonsterZone)
    zone.enabled, zone.enabled_flag, zone.radius = True, "open", 5.0
    zone.entity = SimpleNamespace(center_x=0.0, center_y=0.0)
    zone.window = SimpleNamespace(**{"get_flag": lambda name, _default: name == "open", "game_state_controller": None, **window})
    return zone


def test_a_monster_zone_is_open_with_its_flag_and_no_battle() -> None:
    assert _zone()._eligible() is True
    assert _zone(get_flag=lambda _n, _d: False)._eligible() is False
    assert _zone(monster_battle_mode=SimpleNamespace(active=True))._eligible() is False
    assert _zone(get_flag=None, game_state_controller=SimpleNamespace(get_flag=lambda _n, _d: True))._eligible() is True
    assert _zone(get_flag=None)._eligible() is False
    assert _zone()._contains(SimpleNamespace(center_x=3, center_y=4)) and not _zone()._contains(SimpleNamespace(center_x=3, center_y=4.1))


def test_a_zones_dice() -> None:
    dice = random.Random(1)
    assert zone_rng({"rng": dice, "seed": 3}, "old_seed") is dice
    first = random.Random(4).random()
    assert zone_rng({"old_seed": "4"}, "old_seed").random() == zone_rng({"seed": 4, "old_seed": 9}, "old_seed").random() == first


def test_the_battle_labels_are_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    read: list[Any] = []
    monkeypatch.setattr(data_load, "load_battle_terms", lambda folder: (read.append(folder) or f"labels of {folder}", None))
    window: Any = SimpleNamespace()
    assert [data_load.battle_terms_of(window, "here"), data_load.battle_terms_of(window, "there")] == ["labels of here"] * 2
    assert (read, window.battle_terms) == (["here"], "labels of here")


def test_the_maths() -> None:
    square = [(0.0, 0.0), (2.0, 0.0), (2.0, 2.0), (0.0, 2.0)]
    assert (polygon_signed_area(square), polygon_signed_area(square[::-1]), polygon_signed_area([])) == (4.0, -4.0, 0.0)
    move = [[1.0, 0.0, 0.0, 5.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
    double = [[2.0, 0.0, 0.0, 0.0], [0.0, 2.0, 0.0, 0.0], [0.0, 0.0, 2.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
    assert matmul(move, double)[0] == [2.0, 0.0, 0.0, 5.0] and matmul(double, move)[0] == [2.0, 0.0, 0.0, 10.0]
