"""F5, in a real (hidden) game window with the game's own keys: a quest linked to an answer by ``link_answer`` plays from
start to finish. The answer starts it; the quest sets its own flags (``start_flags`` as it starts, ``reward.set_flags`` as it
ends); the next conversation's opening and an object's "Show when" see the flag; a save in the middle loads and goes on; and
the one limit, kept here so that whoever changes the order of events knows it: the answers of the line that follows directly
on the linking answer still see the flags as they were (the quest hears the answer one frame later). Silent.
GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import pytest

from engine import authoring_session, optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
HUNTER, ELDER, SIGN = (8.0, 9.0), (11.0, 9.0), (5.0, 9.0)  # m: open ground in the clearing


@pytest.fixture(autouse=True)
def _settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(tmp_path / "user_settings.json"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")


def _build(tmp_path: Path) -> Path:
    import m23b_fire_study as study

    project = study.make_project(tmp_path, "f5_quest", fires=[])
    px, room = study.PX, "hills"
    changes: list[dict[str, Any]] = []
    at: dict[str, int] = {}

    def add(op: dict[str, Any], name: str | None = None) -> str:
        if name is not None:
            at[name] = len(changes)
        changes.append({"room": room, **op} if op["op"] not in ("add_quest",) else op)
        return f"@{len(changes) - 1}"

    for who, (x, y) in (("Hunter", HUNTER), ("Keeper", ELDER)):  # (people, placed as Studio places them)
        me = add({"op": "place_prefab", "prefab": "person", "x": x * px, "y": y * px}, who)
        add({"op": "rename_entity", "entity_id": me, "name": who})
    sign = add({"op": "place_blank", "name": "Sign", "x": SIGN[0] * px, "y": SIGN[1] * px})
    hunter, keeper = f"@{at['Hunter']}", f"@{at['Keeper']}"
    add({"op": "set_dialogue_text", "entity_id": hunter, "text": "Will you help?"})
    add({"op": "add_choice", "entity_id": hunter, "node_id": "root", "text": "I'll help"})
    good = add({"op": "add_line", "entity_id": hunter, "text": "Good.", "link": False})
    add({"op": "set_choice", "entity_id": hunter, "node_id": "root", "index": 0, "next_line": good})
    add({"op": "add_choice", "entity_id": hunter, "node_id": good, "text": "Tell me more"})
    add({"op": "set_choice", "entity_id": hunter, "node_id": good, "index": 0, "require_flags": ["wolf_pelts_started"],
         "hide_when_unmet": True})
    add({"op": "add_choice", "entity_id": hunter, "node_id": good, "text": "Bye"})
    add({"op": "set_dialogue_text", "entity_id": keeper, "text": "Hello, stranger."})
    hunt = add({"op": "add_line", "entity_id": keeper, "text": "You took up the hunt.", "link": False})
    add({"op": "add_choice", "entity_id": keeper, "node_id": hunt, "text": "Here are the pelts"})
    add({"op": "add_choice", "entity_id": keeper, "node_id": hunt, "text": "Not yet"})
    add({"op": "set_start_rules", "entity_id": keeper, "rules": [{"node": hunt, "require_flags": ["wolf_pelts_started"]}]})
    add({"op": "set_show_when", "entity_id": sign, "require": ["wolf_pelts_started"], "forbid": []})
    quest = add({"op": "add_quest", "title": "Wolf Pelts", "steps": ["Bring the pelts"], "gold": 7})
    add({"op": "link_answer", "entity_id": hunter, "node_id": "root", "index": 0, "quest": quest})
    add({"op": "link_answer", "entity_id": keeper, "node_id": hunt, "index": 0, "quest": "wolf_pelts", "step": "bring_the_pelts"})
    done = authoring_session.apply(project, changes)
    assert done["ok"], done
    return project


def _said(game: Any) -> dict[str, Any] | None:
    box = game.window.ui_controller.dialogue_box
    if not box.is_active():
        return None
    return {"text": (box._current_entry or {}).get("text"), "choices": [c.get("text") for c in box._choices],
            "cursor": box._choice_index}


def _talk(game: Any, at: tuple[float, float], pick: list[str]) -> list[dict[str, Any]]:
    """Walk up to the person and press E; read each line, taking the answers in ``pick`` in turn. What was shown."""
    import m23b_fire_study as study

    keys, player = game.arcade.key, game.player()
    player.center_x, player.center_y = at[0] * study.PX, at[1] * study.PX - 64.0
    game.step(2)
    for _ in range(120):
        if at[1] * study.PX - player.center_y <= 36.0:
            break
        game.hold(keys.UP, 1)
    game.hold(keys.E, 2)
    game.step(5)
    shown: list[dict[str, Any]] = []
    for _ in range(12):
        now = _said(game)
        if now is None:
            break
        shown.append(now)
        if now["choices"]:
            want = pick.pop(0) if pick else now["choices"][-1]
            while (_said(game) or {}).get("cursor", 0) != now["choices"].index(want):
                game.hold(keys.DOWN, 2)
        game.hold(keys.E, 2)
        game.step(5)
    return shown


def _state(game: Any) -> tuple[str, dict[str, bool], float]:
    window = game.window
    quest = window.quest_manager._ensure_state("wolf_pelts")
    return str(quest["status"]), dict(window.game_state_controller.state.flags), float(window.get_counter("gold"))


def _sign_there(game: Any) -> bool:
    return any(getattr(s, "mesh_name", None) == "Sign" for s in game.window.scene_controller.all_sprites)


def test_a_linked_quest_plays_from_start_to_finish_with_a_save_in_between(tmp_path: Path) -> None:
    import m23b_fire_study as study
    from hd2d_demo import HiddenGame

    game = HiddenGame(_build(tmp_path), size=(1280, 720))
    try:
        game.window.audio.set_muted(True)
        game.load(study.ROOM)
        game.step(30)
        assert _state(game)[0] == "inactive" and not _sign_there(game)  # ("Show when": not there before)

        first = _talk(game, HUNTER, ["I'll help", "Bye"])
        assert [s["text"] for s in first] == ["Will you help?", "Good."]
        assert first[1]["choices"] == ["Bye"], "the limit: the line right after the linking answer still sees the flags as they were"
        game.step(10)
        status, flags, _gold = _state(game)
        assert status == "active" and flags.get("wolf_pelts_started") is True and "wolf_pelts_done" not in flags

        second = _talk(game, HUNTER, ["I'll help", "Bye"])  # (a later conversation: the answer is there)
        assert second[1]["choices"] == ["Tell me more", "Bye"]
        assert _state(game)[0] == "active", "the answer again starts nothing twice"
        assert _sign_there(game), "Show when: the object is there once the flag is"
        opening = _talk(game, ELDER, ["Not yet"])
        assert opening[0]["text"] == "You took up the hunt.", "the next conversation's opening asks for the flag"

        assert game.window.save_manager.save_game("f5_mid")
        game.step(5)
        _talk(game, ELDER, ["Here are the pelts"])  # (the linked answer finishes the quest)
        game.step(10)
        status, flags, gold = _state(game)
        assert status == "completed" and flags.get("wolf_pelts_done") is True and gold == 7.0

        assert game.window.save_manager.load_game("f5_mid")  # (back to the middle)
        game.step(10)
        status, flags, gold = _state(game)
        assert status == "active" and flags.get("wolf_pelts_started") is True and not flags.get("wolf_pelts_done") and gold == 0.0
        _talk(game, ELDER, ["Here are the pelts"])
        game.step(10)
        status, flags, gold = _state(game)
        assert status == "completed" and flags.get("wolf_pelts_done") is True and gold == 7.0, "paid once after loading"
    finally:
        game.close()
