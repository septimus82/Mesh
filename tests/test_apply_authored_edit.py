"""``SceneController.apply_authored_edit``: the one way an editor edit reaches both the runtime scene and the authored
copy a save writes (T3a). Default lane: it needs no window."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.scene_controller_core import SceneController
from engine.scene_controller_parts.authored_settings_edit import move_settings, same_value, set_background_planes

pytestmark = [pytest.mark.fast]


def _sc(runtime: dict[str, Any], authored: dict[str, Any]) -> Any:
    sc = SimpleNamespace(loaded_scene_data=runtime, _loaded_scene_source_data=authored)
    sc.apply_authored_edit = lambda key, mutate, *, default=None, only=None: SceneController.apply_authored_edit(
        sc, key, mutate, default=default, only=only)
    return sc


def test_the_edit_is_made_on_each_dict_and_the_runtime_only_values_stay_out_of_the_authored_one() -> None:
    runtime_settings = {"a": 1, "encounter_budget": 99}
    sc = _sc({"settings": runtime_settings, "lights": [{"injected": True}]}, {"settings": {"a": 1}})
    sc.apply_authored_edit("settings", lambda s: s.update(b=2))
    assert sc.loaded_scene_data["settings"] is runtime_settings, "settings is updated in place (scene_settings aliases it)"
    assert runtime_settings == {"a": 1, "encounter_budget": 99, "b": 2}
    assert sc._loaded_scene_source_data == {"settings": {"a": 1, "b": 2}}


def test_an_edit_may_return_a_replacement_and_a_missing_key_starts_from_the_default() -> None:
    sc = _sc({}, {})
    sc.apply_authored_edit("background_planes", lambda p: [*p, {"id": "x"}], default=[])
    assert sc.loaded_scene_data == {"background_planes": [{"id": "x"}]} == sc._loaded_scene_source_data


def test_the_two_dicts_are_independent_copies() -> None:
    sc = _sc({"settings": {"a": {"n": 1}}}, {"settings": {"a": {"n": 1}}})
    sc.apply_authored_edit("settings", lambda s: s["a"].update(n=2))
    sc.loaded_scene_data["settings"]["a"]["n"] = 7
    assert sc._loaded_scene_source_data["settings"]["a"]["n"] == 2


def test_move_settings_moves_only_the_keys_that_differ_and_removes_the_ones_that_went() -> None:
    sc = _sc({"settings": {"keep": 1, "encounter_budget": 5, "x": 2}}, {"settings": {"keep": 1, "x": 2}})
    move_settings(sc, {"keep": 1, "x": 2}, {"keep": 1})  # undo of an edit that added x
    assert sc.loaded_scene_data["settings"] == {"keep": 1, "encounter_budget": 5}
    assert sc._loaded_scene_source_data["settings"] == {"keep": 1}


def test_values_are_compared_by_type_one_one_point_zero_and_true_are_three_values() -> None:
    assert not same_value(1, 1.0) and not same_value(1, True) and not same_value(1.0, True)
    sc = _sc({"settings": {"k": 1}}, {"settings": {"k": 1}})
    move_settings(sc, {"k": 1}, {"k": True})  # 1 == True in Python, but the file would change from 1 to true
    assert sc._loaded_scene_source_data["settings"]["k"] is True


def test_no_planes_is_no_key() -> None:
    sc = _sc({"background_planes": [{"id": "p"}]}, {"background_planes": [{"id": "p"}]})
    set_background_planes(sc, [])
    assert "background_planes" not in sc.loaded_scene_data and "background_planes" not in sc._loaded_scene_source_data


def test_undo_moves_the_authored_copy_by_its_own_snapshot_not_the_runtime_one() -> None:
    """The runtime has a workspace default ("d") the authored copy never had; the edit set "k"; undo must not give the
    authored copy "d"."""
    sc = _sc({"settings": {"d": 1, "k": 2}}, {"settings": {"k": 2}})
    move_settings(sc, {"d": 1, "k": 2}, {"d": 5, "k": 9}, {"k": 2}, {"k": 9})  # redo of an edit that changed d and k
    assert sc._loaded_scene_source_data["settings"] == {"k": 9}
    assert sc.loaded_scene_data["settings"] == {"d": 5, "k": 9}


def test_only_runtime_or_only_authored_edits_just_that_dict() -> None:
    sc = _sc({"entities": [1]}, {"entities": [1]})
    sc.apply_authored_edit("entities", lambda e: e.append(2), only="authored")
    assert sc.loaded_scene_data["entities"] == [1] and sc._loaded_scene_source_data["entities"] == [1, 2]
    sc.apply_authored_edit("entities", lambda e: e.append(3), only="runtime")
    assert sc.loaded_scene_data["entities"] == [1, 3] and sc._loaded_scene_source_data["entities"] == [1, 2]
