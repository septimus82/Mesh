"""Replacing ``loaded_scene_data`` carries the keys the edit changed into the authored copy a save writes."""

from __future__ import annotations

import copy

import pytest

from engine.scene_controller_core import SceneController

pytestmark = [pytest.mark.fast]


def _controller(authored: dict, runtime: dict) -> SceneController:
    controller = SceneController.__new__(SceneController)
    controller.loaded_scene_data = runtime
    controller._loaded_scene_source_data = authored
    return controller


def test_a_changed_key_reaches_the_authored_copy_and_a_removed_one_leaves_it() -> None:
    authored = {"settings": {}, "lights": [1], "title": "t"}
    runtime = {"settings": {}, "lights": [1], "title": "t", "resolved": "runtime-only"}
    controller = _controller(authored, runtime)
    edited = copy.deepcopy(runtime)
    edited["settings"] = {"outline_enabled": True}
    del edited["lights"]
    controller.loaded_scene_data = edited
    assert authored == {"settings": {"outline_enabled": True}, "title": "t"}
    assert authored["settings"] is not edited["settings"]  # (a copy: later edits of one do not leak into the other)


def test_runtime_only_values_the_edit_did_not_touch_stay_out_of_the_authored_copy() -> None:
    authored = {"settings": {"a": 1}}
    runtime = {"settings": {"a": 1}, "resolved_spawns": [{"x": 1}]}
    controller = _controller(authored, runtime)
    edited = copy.deepcopy(runtime)
    edited["settings"]["a"] = 2
    controller.loaded_scene_data = edited
    assert authored == {"settings": {"a": 2}}


def test_entities_are_left_to_the_save_which_rebuilds_them_from_the_sprites() -> None:
    authored = {"entities": [{"id": "a"}]}
    controller = _controller(authored, {"entities": [{"id": "a"}]})
    controller.loaded_scene_data = {"entities": [{"id": "a"}, {"id": "b"}]}
    assert authored == {"entities": [{"id": "a"}]}


def test_assigning_the_same_object_or_having_no_authored_copy_changes_nothing() -> None:
    runtime = {"settings": {"a": 1}}
    controller = _controller({"settings": {"a": 1}}, runtime)
    controller.loaded_scene_data = runtime
    assert controller._loaded_scene_source_data == {"settings": {"a": 1}}
    bare = SceneController.__new__(SceneController)
    bare.loaded_scene_data = {"x": 1}  # (no _loaded_scene_source_data yet: construction)
    bare.loaded_scene_data = {"x": 2}
    assert bare.loaded_scene_data == {"x": 2}
