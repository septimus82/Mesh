"""Renaming in Mesh Studio in a real hidden window: somebody a quest waits for, called something else and defeated in the game; a room,
with the doors that lead to it. Studio's own clicks (tests/_studio_forms.py). GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import os
from typing import Any

import pytest

from engine import optional_arcade
from tests import _studio_forms as forms
from tests import test_studio_items_gpu as items_gpu
from tests._studio_forms import Game, made, panel
from tests.test_studio_quests_panel_gpu import WOLF

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

opened = items_gpu.opened  # (Studio on a new project)


def _left(d: Any) -> list[str]:
    """What the tools on the left show (without the line at the bottom that says what was done)."""
    return [w.mesh_text if getattr(w, "mesh_text", None) else w.text for w in d.studio.ui.walk_widgets()
            if isinstance(getattr(w, "text", None), str) and w.rect.left < 200 and w.rect.bottom > 30]


def test_somebody_a_quest_waits_for_is_called_something_else_and_the_quest_goes_on(opened: Any) -> None:
    d = opened([], [WOLF])
    s = d.studio
    quest = s.project.add_quest("Wolf Hunt", steps=["Beat it"], start="game")
    s.project.set_step_done(quest, "Beat it", defeated="Wolf")
    s._after_change()
    d.click(*forms.spot(d, WOLF["x"], WOLF["y"]))
    assert not any("finds it" in text or "finding it" in text for text in panel(d))
    d.type_into("name", "Beast")
    told = "Your quest 'Wolf Hunt' goes on finding it as 'Wolf', so nothing breaks."
    assert s.message == f"Renamed. Players see 'Beast'. {told}"
    assert told in panel(d), "under its name, as long as it is so"
    d.button("Objects")
    d.button("Quests...")
    d.button("Wolf Hunt")
    d.button("1. Beat it", prefix=True)
    assert "Beast (found as Wolf)" in panel(d)
    d.button("Beast (found as Wolf)")
    d.button("Beast (found as Wolf)")
    assert s.message == "The step is done when Beast (found as Wolf) is defeated."
    with Game(d) as game:
        assert d.window.quest_manager._ensure_state(quest)["status"] == "active"
        next(b for b in game.named("Wolf").mesh_behaviours_runtime if type(b).__name__ == "Health").apply_damage(99)
        game.step(10)
        assert d.window.quest_manager._ensure_state(quest)["status"] == "completed"


def test_a_rooms_name_is_changed_where_the_rooms_are_listed_with_or_without_its_doors(opened: Any) -> None:
    d = opened([])
    s, k = d.studio, d.arcade.key
    home, name = s.project.current, s.project.label(s.project.current)
    forest = s.project.add_room("Forest")
    s.project.link_rooms(home, (96, 96), forest)
    s._after_change()
    d.button("Rooms")
    d.button("Forest")
    d.type_into("room_label", name)
    refused = f"Another room is already called '{name}'. Choose another name."
    assert refused in _left(d) and s._focusable["room_label"].text == name and s.project.label(forest) == "Forest", "said beside the box"
    d.type_into("room_label", "Dark Wood")
    assert s.message == "The room is now called 'Dark Wood'. 1 door and 1 arrival spot were renamed with it." and refused not in _left(d)
    assert d.has_button("Dark Wood") and not d.has_button("Forest")
    s.switch_room(home)
    assert made(d, "Door to Dark Wood")
    d.key(k.Z, k.MOD_CTRL)
    s.switch_room(home)
    assert s.project.label(forest) == "Forest" and made(d, "Door to Forest"), "the room and its doors: one undo step"

    d.button("Forest")
    field = s._focusable["room_label"]
    d.click(*field.rect.center)
    forms.types(d, "Glade", over=True)
    d.button("[x] Rename doors that lead here")
    assert s._focusable["room_label"].text == "Glade" and s.project.label(forest) == "Forest", "the tick is about a name still being typed"
    d.key(k.ENTER)
    assert s.project.label(forest) == "Glade" and d.has_button("[x] Rename doors that lead here")
    s.switch_room(home)
    assert made(d, "Door to Forest")
    forms.resize(d, 480, 270)
    d.type_into("room_label", "Village")
    assert s.project.label(home) == "Village"
