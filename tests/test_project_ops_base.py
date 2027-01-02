"""The op contract every project op shares (T3c S1): what an edit may refuse, entity lookup, id allocation and
#462 R3 id scoping, and room-key slugs. Tested where they are defined, ``engine.project_ops_base``
(``engine.project_ops`` re-exports them as the same objects)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from engine import ai_ops, entity_paint_mode, project_ops, project_ops_base
from engine import project_ops_base as ops

pytestmark = pytest.mark.fast

PLAYER = {
    "id": "start_player", "name": "Player", "tag": "player", "x": 128.0, "y": 128.0,
    "sprite": "assets/sprites/animated_player.png", "behaviours": ["PlayerController"],
}


def _scene(*entities: dict) -> dict:
    return {"name": "Start", "schema_version": 1, "version": 1, "entities": [dict(e) for e in entities]}


def _npc(entity_id: str, name: str = "Guard", **fields: object) -> dict:
    return {**PLAYER, "id": entity_id, "name": name, "tag": "npc", "behaviours": [], **fields}


def test_checked_refuses_an_edit_that_adds_a_loader_error() -> None:
    before = _scene(PLAYER)
    after = _scene(PLAYER, _npc("ghost", behaviours=["NoSuchBehaviour"]))
    with pytest.raises(ops.OpError, match="'NoSuchBehaviour' is not registered"):
        ops._checked(before, after)


def test_checked_keeps_the_rooms_old_loader_errors() -> None:
    broken = dict(PLAYER, behaviours=["NoSuchBehaviour"])
    before, after = _scene(broken), _scene(broken, _npc("guard"))
    assert ops.scene_errors(before)
    assert ops._checked(before, after) is after


def test_checked_refuses_an_edit_that_breaks_the_strict_schema() -> None:
    before = _scene(PLAYER)
    after = _scene(dict(PLAYER, wobble=1))
    assert not ops.scene_errors(after)  # only the strict schema refuses it
    with pytest.raises(ops.OpError, match="That would make the room unloadable: .*'wobble' was unexpected"):
        ops._checked(before, after)


def test_checked_keeps_a_room_the_strict_schema_already_refused() -> None:
    before = _scene(dict(PLAYER, wobble=1))
    after = _scene(dict(PLAYER, wobble=1), _npc("guard"))
    assert ops._checked(before, after) is after


def test_entity_ref_takes_an_id_or_a_unique_name() -> None:
    scene = _scene(PLAYER, _npc("guard_1", "Guard"), _npc("guard_2", "Guard"), _npc("smith", "Smith"))
    assert ops.entity_ref(scene, "guard_1") == "guard_1"
    assert ops.entity_ref(scene, " Smith ") == "smith"
    with pytest.raises(ops.OpError, match="2 objects are called 'Guard'; use an id."):
        ops.entity_ref(scene, "Guard")
    with pytest.raises(ops.OpError, match="There is no object 'Baker' in this room."):
        ops.entity_ref(scene, "Baker")


def test_unique_entity_id_avoids_the_rooms_ids_and_retired_ids() -> None:
    scene = _scene(PLAYER, _npc("guard"))
    assert ops.unique_entity_id(scene, "smith") == "smith"
    assert ops.unique_entity_id(scene, "guard") == "guard_2"
    with ops.retired_ids({"guard_2", "smith"}):
        assert ops.unique_entity_id(scene, "guard") == "guard_3"
        assert ops.unique_entity_id(scene, "smith") == "smith_2"
    assert ops.unique_entity_id(scene, "guard") == "guard_2"


def test_scoped_id_joins_kind_room_and_parts() -> None:
    assert ops.scoped_id("structure", "start", "hut") == "structure\x1fstart\x1fhut"
    assert ops.scoped_id("line", "start", "guard", "line_2") == "line\x1fstart\x1fguard\x1fline_2"


def test_in_room_scopes_the_ids_retired_here() -> None:
    retired = {ops.scoped_id("structure", "start", "hut"), ops.scoped_id("structure", "cellar", "barrel"),
               ops.scoped_id("line", "start", "guard", "line_2"), "guard"}
    with ops.retired_ids(retired):
        assert ops._retired_here("structure") == set()  # no room is being edited
        with ops.in_room("start"):
            assert ops._retired_here("structure") == {"hut"}
            assert ops._retired_here("line", "guard") == {"line_2"}
            assert ops._retired_here("river") == set()
        with ops.in_room("cellar"):
            assert ops._retired_here("structure") == {"barrel"}
        assert ops._retired_here("structure") == set()


def test_an_objects_id_never_changes_for_the_same_room_type_and_spot() -> None:
    """Ids are data (saves, proposals and door links name them), so the exact text is pinned (TD4-L-a)."""
    assert ops.make_entity_id("packs/core/scenes/My Room-1.json", "slime.blob", 10, 20.0) == "My_Room_1_slime_blob_10_20_0_0"
    assert ops.make_entity_id("start", "Old  Sign", 64.5, -96.25) == "start_Old_Sign_64p5_m96p25_0_0"
    assert ops.make_entity_id("", "!!", -3, 123456.789) == "x_x_-3_123457_0_0"


def test_the_legacy_paths_are_the_same_objects() -> None:
    """The id maker and the prefab builder moved here (TD4-L-a); the legacy editor and the scene macros still import them
    from where they were."""
    for name in ("make_entity_id", "_sanitize_entity_id_token", "_format_id_number"):
        assert getattr(entity_paint_mode, name) is getattr(ops, name)
    assert ai_ops.build_prefab_entity_definition is ops.build_prefab_entity_definition


def test_slug_makes_a_room_key() -> None:
    assert ops.slug("The Old Mill!") == "the_old_mill"
    assert ops.slug("  Cellar 2 ") == "cellar_2"
    assert ops.slug("!!!") == "room"


def test_project_ops_re_exports_every_name_the_base_defines_as_the_same_object() -> None:
    """Classes, constants, the sentinel and the ContextVars too, not only functions: a name redefined in
    engine.project_ops would be a second OpError, ``_UNSET`` or id scope."""
    tree = ast.parse(Path(str(project_ops_base.__file__)).read_text(encoding="utf-8"))
    defined = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
    defined |= {target.id for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
                for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
                if isinstance(target, ast.Name)}
    assert len(defined) == 45  # (+ world_rooms, start_room, thin_player, their two constants and room_player; find_by_ref; way_out_of_a_shared_id;
    # + _merge_objects, _null_inside and _put_move, E38: a structure's move= merges as a behaviour's settings do;
    # + both and both_names: how the lists of every op module, of Studio and of the debugger name a renamed object)
    assert [name for name in sorted(defined)
            if getattr(project_ops, name, None) is not getattr(project_ops_base, name)] == []
