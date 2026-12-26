"""`mesh validate` warns about settings that do nothing in the game, without a word: flags written in one piece or on the
object itself, and a target nothing in the room is called. Warnings only: what was valid stays valid."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engine.scene_loader import SceneLoader

pytestmark = pytest.mark.fast

HERO = {"mesh_name": "Player", "name": "Player", "x": 0, "y": 0, "tag": "player"}


def _thing(behaviour: str, settings: dict[str, Any], **own: Any) -> dict[str, Any]:
    return {"name": "Lever", "x": 0, "y": 0, "behaviours": [behaviour], "behaviour_config": {behaviour: settings}, **own}


def _said(tmp_path: Path, *entities: dict[str, Any], errors: int = 0) -> list[str]:
    room = tmp_path / "room.json"
    room.write_text(json.dumps({"entities": list(entities)}), encoding="utf-8")
    report = SceneLoader().validate_scene_file(str(room))
    assert len(report.errors) == errors, report.errors
    return report.warnings


ON_EVENT = {"event_type": "died"}


@pytest.mark.parametrize("settings", [{**ON_EVENT, "clear_flags": ["a,b"]}, {**ON_EVENT, "require_flags": ["a", "a,b"]},
                                      {**ON_EVENT, "set_flags": {"a,b": True}}])
def test_flags_written_in_one_piece(tmp_path: Path, settings: dict[str, Any]) -> None:
    key = list(settings)[-1]
    assert _said(tmp_path, _thing("SetGameStateOnEvent", settings)) == [
        f"Entity[0] 'Lever': {key} has a flag called 'a,b'; give each flag its own entry"]


def test_flags_in_a_choice(tmp_path: Path) -> None:
    """There text is taken: ``set_flags`` as one flag, the others split on "," only."""
    def talk(**choice: str) -> dict[str, Any]:
        return _thing("Dialogue", {"dialogue": {"start": "a", "nodes": {"a": {"text": "?", "choices": [{"text": "!", **choice}]}}}})

    assert _said(tmp_path, talk(set_flags="a,b")) == ["Entity[0] 'Lever': set_flags has a flag called 'a,b'; give each flag its own entry"]
    assert _said(tmp_path, talk(clear_flags="a;b")) == ["Entity[0] 'Lever': clear_flags has a flag called 'a;b'; give each flag its own entry"]
    assert _said(tmp_path, talk(set_flags="a", clear_flags="b,c", require_flags="d, e")) == []


def test_set_flags_on_the_object_itself(tmp_path: Path) -> None:
    """The game refused the whole room, which `mesh validate` had called OK."""
    from engine.schema_validation import SchemaValidationError

    warnings = _said(tmp_path, _thing("SetGameStateOnEvent", ON_EVENT, set_flags={"a": True}))
    assert warnings == ["the game refuses this room: set_flags (in entities)"]
    with pytest.raises(SchemaValidationError):
        SceneLoader().load_scene(str(tmp_path / "room.json"))


def test_a_save_slot_isnt_called_a_room_the_game_refuses(tmp_path: Path) -> None:
    """It loads: the game takes the room's part of it."""
    slot = tmp_path / "slot.json"
    slot.write_text(json.dumps({"save_format_version": 3, "meta": {}, "game_state": {}, "entities": [HERO]}), encoding="utf-8")
    assert not [w for w in SceneLoader().validate_scene_file(str(slot)).warnings if "refuses" in w]
    slot.write_text(json.dumps({"save_format_version": 3, "entities": [{**HERO, "no_such": 1}]}), encoding="utf-8")
    assert "the game refuses this save: no_such (in entities)" in SceneLoader().validate_scene_file(str(slot)).warnings


def test_settings_left_from_a_removed_behaviour_give_no_warning(tmp_path: Path) -> None:
    left = _thing("DamageOnTouch", {"target_name": "Nobody"}, behaviours=[])
    assert _said(tmp_path, left) == []


def test_flags_the_wrong_way_in_a_prefab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prefab = {k: v for k, v in _thing("SetGameStateOnEvent", {**ON_EVENT, "set_flags": "a,b"}).items() if k not in ("x", "y")}

    class _Prefabs:
        def resolve(self, entity: dict[str, Any]) -> dict[str, Any]:
            return {**prefab, **entity}

    monkeypatch.setattr("engine.scene_loader.get_prefab_manager", _Prefabs)
    assert _said(tmp_path, {"prefab_id": "lever", "x": 1, "y": 1}) == [
        "Entity[0] '<unnamed>' behaviour_config[SetGameStateOnEvent]: field 'set_flags' must be of type object, got str "
        "(from its prefab 'lever')"]


@pytest.mark.parametrize(("behaviour", "key", "name", "said"), [
    ("DamageOnTouch", "target_name", "Plaeyr", " (did you mean 'Player'?)"),
    ("Collectible", "collect_by_name", "Nobody", ""),
    ("FollowPath", "target_name", "player", " (did you mean 'Player'?)"),  # (by the exact name only)
    ("DamageOnTouch", "target_name", "player", None),  # (whoever is the player)
    ("Collectible", "collect_by_name", "PLAYER", None),
    ("TriggerVolume", "target_name", "Player", None),
])
def test_a_target_nothing_in_the_room_is_called(tmp_path: Path, behaviour: str, key: str, name: str, said: str | None) -> None:
    settings = {key: name, **({"goal_x": 1.0, "goal_y": 1.0} if behaviour == "FollowPath" else {})}
    expected = [] if said is None else [
        f"Entity[1] 'Lever': {behaviour}'s {key} is '{name}', and nothing in this room has that name{said}"]
    assert _said(tmp_path, HERO, _thing(behaviour, settings)) == expected


def test_loading_a_room_says_none_of_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    room = tmp_path / "room.json"
    room.write_text(json.dumps({"entities": [HERO, _thing("DamageOnTouch", {"target_name": "Plaeyr"})]}), encoding="utf-8")
    assert len(SceneLoader().load_scene(str(room))["entities"]) == 2
    assert "Plaeyr" not in capsys.readouterr().out


def test_settings_in_behaviour_config_or_on_the_object_count_as_given() -> None:
    """`mesh validate` said "no params provided", and that a required one was missing, for settings given there (as
    Studio and `mesh new` write them)."""
    entity = {"name": "Goblin", "x": 0, "y": 0, "patrol_speed": 40.0,
              "behaviours": ["FollowPath", "Health", "Wander", {"type": "Combat", "params": {"damage": 2}}],
              "behaviour_config": {"FollowPath": {"goal_x": 5.0, "goal_y": 6.0}, "Health": {"max_hp": 12},
                                   "Combat": {"target_tag": "enemy"}}}
    report = SceneLoader().validate_scene({"entities": [entity]})
    details = next(iter(report.behaviour_details.values()))
    assert (report.errors, report.warnings) == ([], [])
    assert details["FollowPath"] == ["param goal_x = 5.0 (OK)", "param goal_y = 6.0 (OK)"]
    assert details["Health"] == ["param max_hp = 12 (OK)"]
    assert details["Combat"] == ["param damage = 2 (OK)", 'param target_tag = "enemy" (OK)']
    assert details["Wander"] == ["no params provided"]
