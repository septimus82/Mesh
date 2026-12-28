"""Show when is a condition (2026-12-28): the one reader of "which flags keep this object out of the room", and the
cheap checks around it: `mesh validate` says when a room points at an object only flags bring in, and a follower of an
object that isn't there yet keeps looking for it."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours import utils
from engine.behaviours.follow import FollowBehaviour
from engine.scene_entity_gating import activator_flags, entity_passes_flag_gates, flag_names, gate_flags
from engine.scene_loader import SceneLoader

pytestmark = pytest.mark.fast

SHOWN = {"ConditionalActivator": {"require_flags": ["on"], "forbid_flags": ["off"]}}


def _gated(**fields: Any) -> dict[str, Any]:
    return {"id": "x", "behaviours": ["ConditionalActivator"], "behaviour_config": SHOWN, **fields}


def test_one_reader_for_its_own_flags_and_its_show_when() -> None:
    assert gate_flags(_gated()) == (["on"], ["off"])
    assert gate_flags(_gated(require_flags=["own"], forbid_flags=["on2"])) == (["own", "on"], ["on2", "off"])
    assert gate_flags({"id": "x", "require_flags": ["own"]}) == (["own"], [])  # (no Show when: as before)
    assert gate_flags({"id": "x", "behaviour_config": SHOWN}) == ([], [])  # (settings of a behaviour it doesn't have)


def test_it_reads_what_the_behaviour_reads() -> None:
    by_params = {"id": "x", "behaviours": [{"type": "ConditionalActivator", "params": {"require_flags": ["p"]}}]}
    assert activator_flags(by_params) == (["p"], [])
    alias = _gated(behaviour_config={"ConditionalActivator": {"flags": "a, b;c", "forbidden_flags": ["z"]}})
    assert activator_flags(alias) == (["a", "b", "c"], ["z"])
    assert activator_flags(_gated(behaviour_config={})) == ([], [])
    assert activator_flags(_gated(behaviours="ConditionalActivator")) == ([], [])  # (not a list: nothing)


def test_the_gate_asks_both_and_never_the_player() -> None:
    flags: dict[str, bool] = {}
    ask = lambda name, _default: flags.get(name, False)  # noqa: E731
    assert entity_passes_flag_gates(_gated(), get_flag=ask) is False
    flags["on"] = True
    assert entity_passes_flag_gates(_gated(), get_flag=ask) is True
    flags["off"] = True
    assert entity_passes_flag_gates(_gated(), get_flag=ask) is False
    assert entity_passes_flag_gates(_gated(tag="player"), get_flag=ask) is True


def test_the_behaviours_helper_is_the_same_function() -> None:
    assert utils.flag_names is flag_names and flag_names("a, b;c,") == ["a", "b", "c"]


def _said(tmp_path: Path, *entities: dict[str, Any]) -> list[str]:
    room = tmp_path / "room.json"
    room.write_text(json.dumps({"entities": list(entities)}), encoding="utf-8")
    return SceneLoader().validate_scene_file(str(room)).warnings


HERO = {"mesh_name": "Player", "name": "Player", "x": 0, "y": 0, "tag": "player"}


def _watcher(target: str) -> dict[str, Any]:
    return {"name": "Watcher", "x": 0, "y": 0, "behaviours": ["DamageOnTouch"],
            "behaviour_config": {"DamageOnTouch": {"target_name": target}}}


def _ghost(**fields: Any) -> dict[str, Any]:
    return {"name": "Ghost", "x": 5, "y": 5, **fields}


def test_validate_says_a_target_is_only_in_the_room_once_flags_are_set(tmp_path: Path) -> None:
    for gate in ({"require_flags": ["seen"]}, {"behaviours": ["ConditionalActivator"],
                                                "behaviour_config": {"ConditionalActivator": {"require_flags": ["seen"]}}}):
        said = _said(tmp_path, HERO, _watcher("Ghost"), _ghost(**gate))
        assert any("'Ghost', which is only in the room once flags are set: it finds nothing until then" in line
                   for line in said), said


def test_validate_stays_quiet_when_it_can_be_there_from_the_start(tmp_path: Path) -> None:
    assert _said(tmp_path, HERO, _watcher("Ghost"), _ghost()) == []
    assert _said(tmp_path, HERO, _watcher("Ghost"), _ghost(forbid_flags=["gone"])) == []  # (there at the start)
    two = _said(tmp_path, HERO, _watcher("Ghost"), _ghost(require_flags=["seen"]), _ghost(x=9))  # (another one is)
    assert two == []


def test_validate_stays_quiet_when_the_finder_waits_for_the_same_flags_as_its_target(tmp_path: Path) -> None:
    watcher = {**_watcher("Ghost"), "require_flags": ["seen", "late"]}
    assert _said(tmp_path, HERO, watcher, _ghost(require_flags=["seen"])) == []  # (there whenever the finder is)
    other = {**_watcher("Ghost"), "require_flags": ["late"]}
    assert any("only in the room once flags are set" in line
               for line in _said(tmp_path, HERO, other, _ghost(require_flags=["seen"])))  # (not necessarily)


def test_a_follower_of_one_that_isnt_there_yet_keeps_looking_and_says_so_once(capsys: pytest.CaptureFixture[str]) -> None:
    there: list[Any] = []
    me = SimpleNamespace(center_x=0.0, center_y=0.0)
    window = SimpleNamespace(find_sprite_by_name=lambda name: there[0] if there else None,
                             move_entity_with_collision=None, scene_controller=None)
    follower = FollowBehaviour(me, window, follow_target="ghost", follow_speed=10.0)
    follower.update(0.1)
    follower.update(0.1)
    assert capsys.readouterr().out.count("not found") == 1
    there.append(SimpleNamespace(center_x=100.0, center_y=0.0))
    follower.update(0.1)
    assert me.center_x > 0.0  # (it follows the one that came)


def test_a_sequence_says_which_events_start_it_and_which_it_waits_for() -> None:
    from engine.behaviours.sequence_player import SequencePlayer

    def types(**config: Any) -> Any:
        return SequencePlayer(types_entity(), types_window(), **config).subscribed_event_types()

    def types_entity() -> Any:
        return SimpleNamespace(mesh_name="s", mesh_entity_data={})

    def types_window() -> Any:
        return SimpleNamespace()

    assert types(start_event="go", steps=[{"type": "wait", "duration": 1}]) == frozenset({"go"})
    assert types(start_event="go", steps=[{"type": "wait_for_event", "event": "ok"}]) == frozenset({"go", "ok"})
    assert types(start_event="go", steps=[{"type": "wait_for_event"}]) is None  # (waits for any: hears everything)
    assert types(steps=[]) == frozenset()
