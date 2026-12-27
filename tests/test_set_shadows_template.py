"""G1-3: a placed copy of a template (``prefab_id``) whose shadows are off could not be given one: "on" is the default,
so it was not stored, and the template's "off" won. An edit now compares with what the object has without its own value
(its template's): the lamp/sun shadow and the soft spot under the feet."""

from __future__ import annotations

from typing import Any, Iterator

import pytest

from engine import prefabs
from engine import project_ops as ops

pytestmark = pytest.mark.fast

HD2D = {"settings": {"hd2d": {}}}


@pytest.fixture(autouse=True)
def _template() -> Iterator[None]:
    manager = prefabs.PrefabManager()
    manager._prefabs = {"lantern": {"id": "lantern", "entity": {"name": "Lantern", "tag": "prop", "shadow_enabled": False,
                                                              "cast_shadow": {"enabled": False}}},
                        "plain": {"id": "plain", "entity": {"name": "Plain", "tag": "prop"}}}
    manager._loaded = True
    saved, prefabs._instance = prefabs._instance, manager
    yield
    prefabs._instance = saved


def _scene(prefab_id: str, **own: Any) -> dict[str, Any]:
    return {**HD2D, "entities": [{"id": "e", "name": "Copy", "x": 0, "y": 0, "prefab_id": prefab_id, **own}]}


def _seen(scene: dict[str, Any]) -> dict[str, Any]:
    seen: dict[str, Any] = prefabs.with_prefab(ops.find_entity(scene, "e"))
    return seen


def test_a_copy_of_a_template_with_its_shadow_off_can_be_given_one() -> None:
    scene = _scene("lantern")
    assert ops.casts_shadow(_seen(scene), scene) is False and ops.has_ground_shadow(_seen(scene)) is False
    both = ops.set_shadows(scene, "e", cast=True, ground=True)
    assert ops.casts_shadow(_seen(both), both) is True, "the lamp/sun shadow"
    assert ops.has_ground_shadow(_seen(both)) is True, "the soft spot under the feet"


def test_putting_it_back_to_the_templates_own_stores_nothing() -> None:
    both = ops.set_shadows(_scene("lantern"), "e", cast=True, ground=True)
    back = ops.set_shadows(both, "e", cast=False, ground=False)
    own = ops.find_entity(back, "e")
    assert "cast_shadow" not in own and "shadow_enabled" not in own, own


def test_a_copy_of_a_template_with_shadows_on_can_still_turn_them_off() -> None:
    scene = _scene("plain")
    off = ops.set_shadows(scene, "e", cast=False, ground=False)
    assert ops.casts_shadow(_seen(off), off) is False and ops.has_ground_shadow(_seen(off)) is False


def test_a_ground_edit_does_not_copy_the_templates_lamp_settings_into_the_room() -> None:
    manager = prefabs.get_prefab_manager()
    manager._prefabs["lantern"]["entity"]["cast_shadow"] = {"enabled": False, "height": 40.0}
    manager._resolved_cache.clear()
    out = ops.find_entity(ops.set_shadows(_scene("lantern"), "e", ground=True), "e")
    assert out["shadow_enabled"] is True and "cast_shadow" not in out, out


# ------------------------------------------------------------------- what the game reads back, for every combination
TEMPLATE_CAST = [None, {"enabled": False}, {"enabled": True}, {"enabled": False, "height": 40.0}, {"enabled": True, "height": 40.0},
                 {"height": 40.0}]
OWN_CAST = [None, {"enabled": False}, {"enabled": True}, {"height": 60.0}, {"enabled": False, "height": 60.0},
            {"enabled": True, "strength": 0.5}]
EDITS = [{"cast": True}, {"cast": False}, {"cast": True, "height": 60}, {"cast": False, "strength": 0.5},
         {"height": 70}, {"ground": True}, {"ground": False}]


@pytest.mark.parametrize("tag", ["npc", "prop"])
@pytest.mark.parametrize("hd2d", [True, False])
def test_the_game_reads_back_what_was_asked_whatever_else_is_stored(hd2d: bool, tag: str) -> None:
    manager = prefabs.get_prefab_manager()
    for template in TEMPLATE_CAST:
        manager._prefabs["t"] = {"id": "t", "entity": {"name": "T", "tag": tag, **({} if template is None else {"cast_shadow": template})}}
        manager._resolved_cache.clear()
        for own in OWN_CAST:
            scene = {**(HD2D if hd2d else {"settings": {}}), "entities": [
                {"id": "e", "name": "Copy", "x": 0, "y": 0, "prefab_id": "t", **({} if own is None else {"cast_shadow": own})}]}
            before = ops.casts_shadow(_seen(scene), scene)
            for edit in EDITS:
                out = ops.set_shadows(scene, "e", **edit)
                want = edit["cast"] if "cast" in edit else before
                assert ops.casts_shadow(_seen(out), out) is want, (hd2d, tag, template, own, edit)
                if "ground" in edit:
                    assert ops.has_ground_shadow(_seen(out)) is edit["ground"], (template, own, edit)
