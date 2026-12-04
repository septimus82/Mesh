"""E22 (#806): a real hidden game window plays a conversation whose choices give and take items; the scene validator names
a malformed ``give_item`` / ``take_item`` / ``require_items``; Studio's conversation tester honours them."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine.inventory import get_or_create_inventory
from tests.test_dialogue_once_persists import PICTURE, _edit, _Player
from tests.test_project_scaffolding_data import _new, _play

pytestmark = [pytest.mark.integration]

TRADER = "Trader"


def _author(root: Path) -> None:
    from engine import project_ops as ops

    def trader(scene: dict[str, Any]) -> dict[str, Any]:
        scene, ident = ops.place_blank(scene, "start", TRADER, 160.0, 240.0)
        scene = ops.set_picture(scene, ident, PICTURE)
        scene = ops.set_dialogue_text(scene, ident, "Well?")
        scene = ops.set_conversation(scene, ident, once=False)
        scene = ops.add_choice(scene, ident, "root", "Take a potion")
        scene = ops.add_choice(scene, ident, "root", "Hand it back")
        scene = ops.add_choice(scene, ident, "root", "Goodbye")
        entity = next(e for e in scene["entities"] if e.get("id") == ident or e.get("name") == TRADER)
        graph = entity["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"]
        graph[0].update({"give_item": "healing_potion", "next": "root"})
        graph[1].update({"require_items": "healing_potion", "take_item": "healing_potion", "next": "root"})
        return scene

    _edit(root, trader)


@pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")
def test_a_choice_gives_an_item_with_a_toast_unlocks_a_require_items_choice_then_takes_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _new(tmp_path, "adventure")
    _author(root)
    seen: dict[str, Any] = {}

    def drive(play: _Player) -> None:
        window = play.game.window
        mine = lambda: [t for t in window.player_hud.active_toasts() if t.startswith(("Received", "Handed"))]  # noqa: E731
        potions = lambda: get_or_create_inventory(window.game_state.values).get_count("healing_potion")  # noqa: E731
        assert play.talk(TRADER)
        seen["before"] = (potions(), play.choices()["Hand it back"])
        play.choose("Take a potion")
        seen["given"] = (potions(), play.choices()["Hand it back"], mine())
        play.choose("Hand it back")
        seen["taken"] = (potions(), play.choices()["Hand it back"], mine())

    _play(root, monkeypatch, lambda game: drive(_Player(game, root)))
    assert seen["before"] == (0, False)
    assert seen["given"] == (1, True, ["Received: Healing Potion"])
    assert seen["taken"] == (0, False, ["Received: Healing Potion", "Handed over: Healing Potion"])


def _scene_with(root: Path, choice: dict[str, Any]) -> dict[str, Any]:
    from engine import project_ops as ops

    world = json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]
    scenes = json.loads((root / world).read_text(encoding="utf-8"))["scenes"]
    scene = json.loads((root / scenes["start"]["path"]).read_text(encoding="utf-8"))
    scene, ident = ops.place_blank(scene, "start", "Clerk", 160.0, 240.0)
    entity = next(e for e in scene["entities"] if e.get("id") == ident or e.get("name") == "Clerk")
    entity.setdefault("behaviours", []).append("Dialogue")
    entity.setdefault("behaviour_config", {})["Dialogue"] = {
        "dialogue": {"start": "root", "nodes": {"root": {"text": "Hi", "choices": [{"text": "Ok", "end": True, **choice}]}}}}
    return scene


@pytest.mark.parametrize("key,value", [("give_item", 3), ("take_item", {"id": "rope", "count": 0}),
                                       ("require_items", [{"count": 2}])])
def test_the_scene_validator_reports_a_malformed_item_key(tmp_path: Path, key: str, value: Any) -> None:
    from engine.project_ops import scene_errors

    errors = scene_errors(_scene_with(_new(tmp_path, "adventure"), {key: value}))
    assert any(key in e and "Clerk" in e for e in errors), errors


def test_the_scene_validator_accepts_good_item_keys(tmp_path: Path) -> None:
    from engine.project_ops import scene_errors

    good = {"give_item": "rope", "take_item": {"id": "rope", "count": 2}, "require_items": ["rope", {"id": "coin"}]}
    assert scene_errors(_scene_with(_new(tmp_path, "adventure"), good)) == []


def test_studios_conversation_tester_greys_choices_by_pretend_items() -> None:
    from types import SimpleNamespace

    from engine import studio_inspector as si

    cls = next(c for c in vars(si).values() if isinstance(c, type) and hasattr(c, "_preview_items_missing"))
    tester = SimpleNamespace(_preview_items=cls._preview_items)
    state: dict[str, Any] = {"items": {}}
    choice = {"text": "Swap", "require_items": "rope", "take_item": {"id": "coin", "count": 2}}
    missing = cls._preview_items_missing(tester, choice, state)
    assert missing == [("rope", 1), ("coin", 2)]
    state["items"] = {"rope": 1, "coin": 2}
    assert cls._preview_items_missing(tester, choice, state) == []
