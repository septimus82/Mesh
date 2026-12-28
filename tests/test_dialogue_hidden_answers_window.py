"""E47 in a real hidden game window, with the game's own keys: a choice with ``"when_unmet": "hide"`` is not in the box (the
cursor never lands on it and it takes no room), a greyed one is still listed; it appears once its flag is set; a line whose
only choice is hidden goes on to its ``next`` on the interact key. Silent, hidden."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests.test_dialogue_once_persists import PICTURE, _edit, _key, _Player
from tests.test_project_scaffolding_data import _new, _play
from tests.test_runtime_diagnose import GUIDE, HERO, _diag, made  # noqa: F401  (made: the fixture)

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]


def _author(root: Path) -> None:
    from engine import project_ops as ops

    def clerk(scene: dict[str, Any]) -> dict[str, Any]:
        scene, ident = ops.place_blank(scene, "start", "Clerk", 160.0, 240.0)
        scene = ops.set_picture(scene, ident, PICTURE)
        scene = ops.set_dialogue_text(scene, ident, "Well?")
        scene = ops.set_conversation(scene, ident, once=False)
        for text in ("Ask about the secret", "Ask about the key", "Goodbye"):
            scene = ops.add_choice(scene, ident, "root", text)
        entity = next(e for e in scene["entities"] if e.get("id") == ident or e.get("name") == "Clerk")
        nodes = entity["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]
        choices = nodes["root"]["choices"]
        choices[0].update({"require_flags": ["trusted"], "when_unmet": "hide", "end": True})
        choices[1].update({"require_flags": ["trusted"], "end": True})
        choices[2].update({"next": "quiet"})
        nodes["quiet"] = {"text": "Nothing more to ask.", "choices": [
            {"text": "The secret", "require_flags": ["trusted"], "when_unmet": "hide", "end": True}], "next": "last"}
        nodes["last"] = {"text": "Then that is all."}
        return scene

    _edit(root, clerk)


def test_a_hidden_choice_is_absent_for_the_cursor_and_the_box_and_shows_when_met(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _new(tmp_path, "adventure")
    _author(root)
    seen: dict[str, Any] = {}

    def drive(play: _Player) -> None:
        window = play.game.window
        box = window.ui_controller.dialogue_box
        assert play.talk("Clerk")
        seen["unmet"] = (list(play.choices()), box.get_choice_cursor())
        play.game.press(_key("DOWN"))  # (past the greyed one, round the list: never onto a hidden one)
        seen["cursor"] = (box.get_choice_cursor(), [c["text"] for c in box.get_choices()][box.get_choice_cursor()])
        play.choose("Goodbye")  # (-> "quiet": its only choice is hidden, so E goes on to "last")
        seen["quiet"] = (box.get_current_entry()["text"], box.has_choices(), window.ui_controller.dialogue_box.is_active())
        play.finish()
        seen["then"] = box.get_current_entry()["text"] if box.is_active() else None
        play.finish()
        seen["over"] = box.is_active()
        window.set_flag("trusted", True)
        assert play.talk("Clerk")
        seen["met"] = play.choices()

    _play(root, monkeypatch, lambda game: drive(_Player(game, root)))
    assert seen["unmet"] == (["Ask about the key", "Goodbye"], 1)  # (the greyed one is listed, and the cursor is past it)
    assert seen["cursor"][1] == "Goodbye"
    assert seen["quiet"] == ("Nothing more to ask.", False, True)
    assert seen["then"] == "Then that is all." and seen["over"] is False
    assert seen["met"] == {"Ask about the secret": True, "Ask about the key": True, "Goodbye": True}



def test_the_debugger_still_explains_a_hidden_choice_and_the_play_view_lists_only_what_is_in_the_box(made: Any) -> None:  # noqa: F811
    import copy

    from engine import interaction, runtime_play

    dialogue = copy.deepcopy(GUIDE["behaviour_config"]["Dialogue"])
    dialogue["dialogue"]["nodes"]["root"]["choices"][1]["when_unmet"] = "hide"  # ("Tell me a secret", needs "trusted")
    studio = made(HERO, dict(GUIDE, x=150, y=100, behaviour_config={"Dialogue": dialogue}))
    hero = next(s for s in studio.window.scene_controller.all_sprites if (s.mesh_entity_data or {}).get("id") == "hero")
    guide = next(s for s in studio.window.scene_controller.all_sprites if (s.mesh_entity_data or {}).get("id") == "guide")
    next(iter(interaction._eligible_behaviours(guide, hero))).on_interact(studio.window, hero)
    explained = {c["id"]: c for c in _diag(studio, "guide")["dialogue"]["choices"]}
    assert explained["secret"]["conditions_met"] is False and explained["secret"]["selectable_now"] is False
    assert explained["secret"]["hidden_while_unmet"] is True and "hidden_while_unmet" not in explained["key"]
    assert [c["text"] for c in runtime_play.dialogue_view(studio.window)["choices"]] == ["Give me the key."]
