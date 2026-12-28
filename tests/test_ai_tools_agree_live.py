"""The interaction debugger resolves a reference as every other AI tool does (see ``tests/test_ai_tools_agree.py``):
the id first, then a name only one object has; a reference that could mean two objects is refused, naming both."""

from __future__ import annotations

from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine import runtime_diagnose
from engine.editor.editor_live_ops_controller import _find_scene_entity
from tests.test_runtime_diagnose import GUIDE, HERO, PICTURE, made  # noqa: F401

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

NAMED_LIKE_THE_GUIDES_ID = {"id": "person_2", "name": "guide", "x": 700, "y": 400, "sprite": PICTURE,
                            "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {
                                "once": False, "dialogue": {"start": "a", "nodes": {"a": {"text": "Hi."}}}}}}


def _twin(entity_id: str, x: int) -> dict[str, Any]:
    return {**NAMED_LIKE_THE_GUIDES_ID, "id": entity_id, "name": "Twin", "x": x}


def test_the_debugger_reaches_the_object_an_id_names_before_one_called_that(made: Any) -> None:  # noqa: F811
    studio = made(HERO, GUIDE, NAMED_LIKE_THE_GUIDES_ID)
    assert runtime_diagnose.diagnose(studio, "guide")["entity"]["name"] == "Guide"  # (not the one only called "guide")
    assert runtime_diagnose.diagnose(studio, "Guide")["entity_id"] == "guide"  # (a name only one has)
    assert runtime_diagnose.diagnose(studio, "person_2")["entity"]["name"] == "guide"


def test_the_debugger_refuses_a_name_two_objects_have_and_names_both(made: Any) -> None:  # noqa: F811
    studio = made(HERO, _twin("twin_a", 600), _twin("twin_b", 700))
    out = runtime_diagnose.diagnose(studio, "Twin")
    assert out["ok"] is False and out["reason"] == "ambiguous_reference"
    assert "twin_a" in out["message"] and "twin_b" in out["message"]
    studio.mode = "edit"  # (the same refusal while only editing)
    out = runtime_diagnose.diagnose(studio, "Twin")
    assert out["ok"] is False and out["reason"] == "ambiguous_reference"


def test_a_live_proposals_staged_room_resolves_a_reference_the_same_way() -> None:
    room = {"entities": [GUIDE, NAMED_LIKE_THE_GUIDES_ID, _twin("twin_a", 1), _twin("twin_b", 2)]}
    assert _find_scene_entity(room, "guide")["name"] == "Guide"
    assert _find_scene_entity(room, "Guide")["id"] == "guide"
    assert _find_scene_entity(room, "Twin") is None  # (two objects: no reference)


# --------------------------------------------------------------------------------------- panels that own the keys


@pytest.mark.parametrize("panel", ["inventory_overlay", "shop_panel", "quest_log", "character_panel"])
def test_an_ai_play_action_is_refused_while_a_panel_owns_the_keys(made: Any, panel: str) -> None:  # noqa: F811
    """From the base: interact was sent to the open bag (which equips the item under its cursor) and reported done."""
    from engine import runtime_debug
    from engine.runtime_play import PlayDriver

    studio = made(HERO, GUIDE)
    driver = PlayDriver(studio)
    menu = getattr(studio.window, "main_menu_overlay", None)
    if menu is not None:
        assert menu.visible and runtime_debug._panels(studio.window)[0]["kind"] == "MainMenuOverlay"  # (open: it has the keys)
        menu.visible = False  # (a play-test has none; the test window starts at the menu)
    assert runtime_debug._panels(studio.window) == []
    element = getattr(studio.window.ui_controller, panel)
    assert element is not None
    (element.set_visible if hasattr(element, "set_visible") else lambda v: setattr(element, "visible", v))(True)
    assert runtime_debug._panels(studio.window) != []
    for action in ({"action": "interact"}, {"action": "move", "direction": "up", "frames": 3}, {"action": "attack"},
                   {"action": "advance"}):
        before = list(studio.window.input_controller.manager.get_keys_down())
        refused = driver.start(action)
        assert refused["ok"] is False and refused["reason"] == "panel_open", (panel, action, refused)
        assert refused["panels"] == runtime_debug._panels(studio.window)
        assert list(studio.window.input_controller.manager.get_keys_down()) == before and driver.running is None
    (element.set_visible if hasattr(element, "set_visible") else lambda v: setattr(element, "visible", v))(False)
    assert runtime_debug._panels(studio.window) == []
    assert driver.start({"action": "interact"})["ok"] is True  # (closed: as before)
    driver.cancel("test over")


# --------------------------------------------------------------------------------------- how far the player reaches


@pytest.mark.parametrize(("radius", "distance"), [(None, 60), (None, 100), (200.0, 150), (200.0, 250), (40.0, 60),
                                                  (40.0, 30)])
def test_the_debugger_the_prompt_and_the_key_agree_on_how_far_the_player_reaches(
        made: Any, radius: float | None, distance: int) -> None:  # noqa: F811
    """A game that sets ``PlayerController.INTERACT_RADIUS`` has its own reach; E used it, the talk prompt and the
    interaction debugger used the engine's 72."""
    from engine import interaction
    from engine.ui_overlays.providers import interact_prompt_provider

    studio = made(HERO, GUIDE)
    window = studio.window
    hero = next(s for s in window.scene_controller.all_sprites if getattr(s, "mesh_id", None) == "hero")
    controller = next(b for b in interaction._behaviour_list(hero) if hasattr(b, "_interact_reach"))
    if radius is not None:
        controller.INTERACT_RADIUS = radius  # (as a game's script does)
    hero.center_x, hero.center_y = 600 - distance, 400
    hero.mesh_entity_data["facing"] = "right"
    window.ui_controller.dialogue_box.close()
    if getattr(window, "main_menu_overlay", None) is not None:
        window.main_menu_overlay.visible = False  # (the test window starts at the menu; a play-test has none)
    debugger = runtime_diagnose.diagnose(studio, "guide")
    prompt = interact_prompt_provider(window)
    controller._perform_interaction()  # (the real key press, as PlayerController makes it)
    pressed = window.ui_controller.dialogue_box.is_active()
    expected = distance <= (radius or 72.0)
    assert (debugger["available"], prompt is not None, pressed) == (expected, expected, expected), (
        radius, distance, debugger["blocking"], prompt, pressed)
    if radius is not None:
        assert next(c for c in debugger["observed"] if c["code"] == "distance")["detail"]["radius"] == radius


def test_an_ai_play_action_during_a_doors_fade_says_wait_not_close_something(made: Any) -> None:  # noqa: F811
    from engine import runtime_debug
    from engine.runtime_play import PlayDriver
    from engine.ui_overlays.transition_fade import TransitionFadeOverlay

    studio = made(HERO, GUIDE)
    menu = getattr(studio.window, "main_menu_overlay", None)
    if menu is not None:
        menu.visible = False
    fade = next((e for e in studio.window.ui_controller.ui_elements if isinstance(e, TransitionFadeOverlay)), None)
    assert fade is not None
    driver = PlayDriver(studio)
    fade._state = "fading_out"
    assert runtime_debug._panels(studio.window) == [] or all(p["kind"] != "TransitionFadeOverlay" for p in runtime_debug._panels(studio.window))
    refused = driver.start({"action": "interact"})
    assert refused["ok"] is False and refused["reason"] == "room_changing" and "wait" in refused["message"], refused
    fade._state = "idle"
    assert driver.start({"action": "interact"})["ok"] is True
    driver.cancel("test over")
