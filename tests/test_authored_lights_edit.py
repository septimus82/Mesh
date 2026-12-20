"""#947: light and occluder edits replayed on the authored copy, and the injected-light rule they rely on.

Default lane (no window): the rule the index mapping rests on is pinned against the real ``_apply_theme_runtime``."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.scene_controller_core import SceneController
from engine.scene_controller_parts.authored_lights_edit import (
    injected_light_count,
    route_light_command,
    route_occluder_command,
)
from engine.scene_controller_parts.encounter_resolution import _apply_theme_runtime

pytestmark = [pytest.mark.fast]

THEMED = {"region_theme": "void", "encounter_set_id": "void_encounters"}


def _sc(runtime: dict[str, Any], authored: dict[str, Any]) -> Any:
    sc = SimpleNamespace(loaded_scene_data=runtime, _loaded_scene_source_data=authored)
    sc.apply_authored_edit = lambda key, mutate, *, default=None, only=None: SceneController.apply_authored_edit(
        sc, key, mutate, default=default, only=only)
    return sc


def _theme(scene: dict[str, Any]) -> dict[str, Any]:
    _apply_theme_runtime(SimpleNamespace(current_scene_path=None), scene)
    return scene


# ------------------------------------------------------------------------- the injection rule and its order

def test_the_theme_injects_lights_only_when_the_scene_has_no_lights_key() -> None:
    bare = _theme({"settings": dict(THEMED), "entities": []})
    assert [light["type"] for light in bare["lights"]] == ["ambient"], "no theme light injected: the rule has no proof"
    own = _theme({"settings": dict(THEMED), "entities": [], "lights": [{"x": 1.0, "y": 2.0}]})
    assert own["lights"] == [{"x": 1.0, "y": 2.0}], "the theme touched a scene that has its own lights"
    empty = _theme({"settings": dict(THEMED), "entities": [], "lights": []})
    assert empty["lights"] == [], "an explicit empty list is the room's own: the theme must not fill it"


def test_the_injected_entries_are_the_front_of_the_runtime_list_and_the_authored_copy_has_none() -> None:
    authored: dict[str, Any] = {"settings": dict(THEMED), "entities": []}
    import copy

    runtime = _theme(copy.deepcopy(authored))
    sc = _sc(runtime, authored)
    assert "lights" not in authored and injected_light_count(sc) == len(runtime["lights"]) == 1
    runtime["lights"].append({"x": 5.0, "y": 5.0})  # the editor appends a new light after the injected one
    route_light_command(sc, {"type": "AddLight", "index": 1, "light": {"x": 5.0, "y": 5.0}}, undo=False, n=1)
    assert authored["lights"] == [{"x": 5.0, "y": 5.0}] and injected_light_count(sc) == 1
    assert runtime["lights"][0]["type"] == "ambient" and runtime["lights"][1] == {"x": 5.0, "y": 5.0}


# ------------------------------------------------------------------------- routing

def test_add_delete_edit_move_map_runtime_index_to_authored_index_minus_n() -> None:
    a, b = {"x": 1.0, "y": 1.0, "radius": 50.0}, {"x": 9.0, "y": 9.0, "radius": 60.0}
    inj = {"type": "ambient"}
    sc = _sc({"lights": [inj, dict(a), dict(b)]}, {"lights": [dict(a), dict(b)]})
    n = injected_light_count(sc)
    assert n == 1
    route_light_command(sc, {"type": "EditLight", "index": 2, "field": "radius", "before": 60.0, "after": 70.0},
                        undo=False, n=n)
    route_light_command(sc, {"type": "MoveLight", "index": 1, "from": (1.0, 1.0), "to": (4.0, 4.0)}, undo=False, n=n)
    assert sc._loaded_scene_source_data["lights"] == [
        {"x": 4.0, "y": 4.0, "radius": 50.0}, {"x": 9.0, "y": 9.0, "radius": 70.0}]
    route_light_command(sc, {"type": "DeleteLight", "index": 1, "light": a}, undo=False, n=n)
    assert sc._loaded_scene_source_data["lights"] == [{"x": 9.0, "y": 9.0, "radius": 70.0}]
    route_light_command(sc, {"type": "DeleteLight", "index": 1, "light": a}, undo=True, n=n)
    assert len(sc._loaded_scene_source_data["lights"]) == 2


def test_an_injected_entry_is_never_an_authored_edit() -> None:
    sc = _sc({"lights": [{"type": "ambient"}]}, {})
    for cmd in ({"type": "EditLight", "index": 0, "field": "radius", "before": 1.0, "after": 2.0},
                {"type": "DeleteLight", "index": 0, "light": {"type": "ambient"}},
                {"type": "MoveLight", "index": 0, "from": (0.0, 0.0), "to": (1.0, 1.0)}):
        route_light_command(sc, cmd, undo=False, n=1)
        route_light_command(sc, cmd, undo=True, n=1)
    assert sc._loaded_scene_source_data == {}, "an edit of the injected light created or changed authored data"


def test_a_recorded_offset_beats_the_lengths_after_an_injected_light_was_deleted() -> None:
    """Runtime [] and authored {} look like n == 0, but the command was made with n == 1: undoing the delete of the
    injected light must not insert it into the authored list."""
    sc = _sc({"lights": []}, {})
    cmd = {"type": "DeleteLight", "index": 0, "light": {"type": "ambient"}, "authored_light_offset": 1}
    route_light_command(sc, cmd, undo=True, n=injected_light_count(sc))
    assert sc._loaded_scene_source_data == {}


def test_undoing_the_first_add_in_a_room_without_a_lights_key_removes_the_key_again() -> None:
    sc = _sc({"lights": [{"x": 1.0}]}, {})
    add = {"type": "AddLight", "index": 0, "light": {"x": 1.0}, "authored_lights_absent": True}
    route_light_command(sc, add, undo=False, n=0)
    assert sc._loaded_scene_source_data == {"lights": [{"x": 1.0}]}
    route_light_command(sc, add, undo=True, n=0)
    assert sc._loaded_scene_source_data == {}, "a leftover empty lights key stops the theme light being injected on reload"


def test_occluder_commands_and_their_inverses_replay_on_the_authored_copy() -> None:
    from engine.editor_light_occluder_ops import (
        apply_occluder_command,
        build_finish_polygon_cmd,
        invert_occluder_command,
    )

    occ = {"id": "occ_1", "type": "poly", "points": [[0.0, 0.0], [5.0, 0.0], [5.0, 5.0]]}
    cmd = build_finish_polygon_cmd(index=0, occluder=occ)
    raw = {"kind": cmd.kind, "payload": cmd.payload}
    sc = _sc({"occluders": [dict(occ)]}, {})
    route_occluder_command(sc, raw, apply=apply_occluder_command)
    assert sc._loaded_scene_source_data == {"occluders": [occ]}
    inverse = invert_occluder_command(raw)
    route_occluder_command(sc, {"kind": inverse.kind, "payload": inverse.payload}, apply=apply_occluder_command,
                           drop_if_empty=True)
    assert sc._loaded_scene_source_data == {}


def test_a_scene_controller_without_an_authored_copy_is_left_alone() -> None:
    """Older test stubs: nothing to bring along, and no error."""
    sc = SimpleNamespace(loaded_scene_data={"lights": []})
    route_light_command(sc, {"type": "AddLight", "index": 0, "light": {}}, undo=False, n=0)
    route_occluder_command(sc, {"kind": "delete_polygon", "payload": {}}, apply=lambda scene, cmd: None)
    assert injected_light_count(sc) == 0


def test_undo_of_an_edit_drops_a_field_the_authored_light_never_had_and_redo_writes_it() -> None:
    sc = _sc({"lights": [{"x": 1.0, "flicker_speed": 1.0}]}, {"lights": [{"x": 1.0}]})
    cmd = {"type": "EditLight", "index": 0, "field": "flicker_speed", "before": 1.0, "after": 2.0, "before_absent": True}
    route_light_command(sc, cmd, undo=False, n=0)
    assert sc._loaded_scene_source_data["lights"] == [{"x": 1.0, "flicker_speed": 2.0}]
    route_light_command(sc, cmd, undo=True, n=0)
    assert sc._loaded_scene_source_data["lights"] == [{"x": 1.0}]


def test_undo_of_a_delete_restores_the_recorded_authored_light() -> None:
    sc = _sc({"lights": []}, {"lights": []})
    cmd = {"type": "DeleteLight", "index": 0, "light": {"x": 1.0, "enabled": False}, "authored_light": {"x": 1.0}}
    route_light_command(sc, cmd, undo=True, n=0)
    assert sc._loaded_scene_source_data["lights"] == [{"x": 1.0}]
    route_light_command(sc, cmd, undo=False, n=0)
    assert sc._loaded_scene_source_data["lights"] == []
