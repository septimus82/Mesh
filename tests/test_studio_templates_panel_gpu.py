"""Mesh Studio's templates (engine.studio_templates) in a real hidden window: a villager made into a wolf, a template made of it, more
placed, one changed and used for all with Studio's own clicks (tests/_studio_forms.py), then played. GL-gated (MESH_GL_SMOKE=1, the
gpu lane)."""

from __future__ import annotations

import copy
import os
from typing import Any

import pytest

from engine import optional_arcade
from engine import project_ops as ops
from engine.project_data import PREFABS
from tests import _studio_forms as forms
from tests import test_studio_items_gpu as items_gpu
from tests._studio_forms import Game, made, panel

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

opened = items_gpu.opened  # (Studio on a new project)


def _hp(d: Any, value: str) -> None:
    d.button("Behaviours")
    if not d.has_button("v Has health"):
        d.button("> Has health")
    d.type_into("param_Health_max_hp", value)


def _health(entity: dict[str, Any]) -> Any:
    return entity["behaviour_config"]["Health"]["max_hp"]


def test_a_villager_made_into_a_wolf_is_a_template_and_one_changed_changes_them_all(opened: Any) -> None:
    d = opened([])
    s, k = d.studio, d.arcade.key
    home = s.project.current
    forms.place(d, "Person", (400, 120), "Wolf")
    forms.place(d, "Person", (480, 120), "Miller")
    s.select(None)
    d.click(*forms.spot(d, 400, 120))
    forms.give_behaviour(d, "Has health")
    d.type_into("param_Health_max_hp", "10")
    d.button("Made from Person", prefix=True)
    assert "Every Person will look and act like this one." in panel(d)
    d.button("Make a template of its own from this one...")
    assert s._focusable["template_new"].text == "Wolf"
    d.button("Make it")
    assert s.message == "New template: Wolf. This one is made from it now, and Wolf is among the objects to place."
    assert made(d, "Miller")["placed_from"] == "person" and "Health" not in ops.entity_behaviours(made(d, "Miller"))

    s.select(None)
    forms.place(d, "Wolf", (200, 200), "Grey")
    s.switch_room(s.project.add_room("Forest"))
    forms.place(d, "Wolf", (200, 120), "Old")
    _hp(d, "30")
    forms.place(d, "Wolf", (300, 120), "Young")
    s.switch_room(home)
    d.click(*forms.spot(d, 400, 120))
    _hp(d, "2")
    before = copy.deepcopy(s.project.all_documents())
    d.button("Made from Wolf (4 in 2 rooms)")
    d.button("Use this one's settings for every Wolf...")
    assert {"10 -> 2 (2 change, 1 keeps its own)", "Keep their own", "Forest: Old, Health: 30"} <= set(panel(d))
    d.button("Change them")
    assert s.message == "Wolf: Health. 2 changed in 2 rooms, 1 keeps its own." and "This one is just like the template." in panel(d)
    changed = copy.deepcopy(s.project.all_documents())
    d.key(k.Z, k.MOD_CTRL)
    assert s.project.all_documents() == before, "both rooms and the template: one undo step"
    d.key(k.Y, k.MOD_CTRL)
    assert s.project.all_documents() == changed
    wolves = {e["name"]: _health(e) for key, _l, _p in s.project.rooms() for e in s.project.scene(key)["entities"] if e.get("placed_from") == "wolf"}
    assert wolves == {"Wolf": 2, "Grey": 2, "Old": 30, "Young": 2}

    d.button("> In use", prefix=True)
    d.button("Forest: Young")
    assert (s.project.label(s.project.current), s.selected) == ("Forest", made(d, "Young")["id"])
    with Game(d) as game:
        for name, left in (("Young", False), ("Old", True)):
            next(b for b in game.named(name).mesh_behaviours_runtime if type(b).__name__ == "Health").apply_damage(2)
            game.step(10)
            assert (game.named(name) is not None) is left, name
    assert s.save()
    d.button("Made from Wolf", prefix=True)
    while s.project.can_undo():  # (the room it was opened from goes too, the page open)
        d.key(k.Z, k.MOD_CTRL)
    assert s.project.label(s.project.current) != "Forest" and "This template isn't there (it was undone, or deleted)." in panel(d)


def test_what_is_placed_follows_the_templates_made_and_undone_a_moment_ago(opened: Any) -> None:
    d = opened([])
    s, k = d.studio, d.arcade.key
    forms.place(d, "Sign", (400, 120), "Warning")
    d.button("Made from Sign", prefix=True)
    s.project.edit_scene(lambda scene: ops.set_look(scene, s.selected, scale=2))
    s._after_change()
    d.button("Make a template of its own from this one...")
    d.type_into("template_new", "Warning")
    d.button("Make it")
    d.button("Put one in this room")
    assert s.place_prefab is not None and s.place_prefab["id"] == "warning"
    d.click(*forms.spot(d, 200, 200))
    assert len([e for e in s.project.scene()["entities"] if e.get("placed_from") == "warning"]) == 2
    d.button("Objects")
    d.button("Warning")
    assert s.place_prefab is not None
    d.key(k.Z, k.MOD_CTRL)
    d.key(k.Z, k.MOD_CTRL)
    assert s.place_prefab is None and not d.has_button("Warning"), "undone: nothing to place"
    count = len(s.project.scene()["entities"])
    d.click(*forms.spot(d, 300, 300))
    assert len(s.project.scene()["entities"]) == count


def test_twenty_templates_and_the_smallest_window(opened: Any) -> None:
    d = opened([])
    s, k = d.studio, d.arcade.key
    entry = next(e for i, e in ops.templates_of(s.project.data_document(PREFABS)) if i == "person")
    more = [{**copy.deepcopy(entry), "id": f"kind_{n}", "display_name": f"Kind {n}"} for n in range(20)]
    s.project._edit_data(PREFABS, lambda doc: ({"prefabs": [*doc["prefabs"], *more]}, None))
    s._after_change()
    forms.resize(d, 480, 270)
    d.button("Objects")
    d.button("Templates...")
    d.type_into("template_search", "kind 19")
    assert s.panel == "template" and s._focusable["template_name"].text == "Kind 19"
    d.type_into("template_name", "Kind 3")
    assert "There is a template called 'Kind 3' already: give this one another name." in panel(d) or not s.message_ok
    d.key(k.ESCAPE)
    d.type_into("template_name", "Baker")
    assert s.message == "Renamed. What is placed from it is still called Person: its name there is each one's own."
    d.button("Put one in this room")
    left, right, bottom, top = s._map_rect()
    d.click((left + right) / 2, (bottom + top) / 2)
    assert made(d, "Person")["placed_from"] == "kind_19" and s.panel == "inspect"
    d.button("Look")
    d.type_into("look_scale", "2")
    d.button("Made from Baker", prefix=True)
    d.button("Use this one's settings for every Baker...")
    assert "Change them" in forms.scrolled(d)
    d.button("[x] Size")
    d.button("Change them")
    assert "Tick what they should all have." in panel(d), "in view"
    for back in ("template", "inspect"):
        d.key(k.ESCAPE)
        assert s.panel == back, "a step at a time"
