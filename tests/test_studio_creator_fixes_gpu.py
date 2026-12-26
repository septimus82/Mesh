"""Bugs a creator met on the normal path in Mesh Studio, played with Studio's own keys and buttons in a real hidden
window: a box keeps a refused value after a good one was taken; an enemy made from a Person can't be hurt.
GL-gated (MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine import project_ops as ops
from engine.studio_inspector import can_be_enemy

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

START = "packs/core_regions/scenes/start.json"


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from engine.config import load_config
    from engine.game import GameWindow
    from engine.project_scaffold import create_project
    from engine.repo_root import clear_launched_project_root
    from engine.studio import open_studio
    from tests._game_window_live import dispose_game_window

    root = tmp_path / "game"
    create_project(root, "Game", template_id="starter")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    window = GameWindow(width=1280, height=720, title=config.title, vsync=False, config=config)
    window._allow_dispatch_event = True  # (pyglet queues a hidden window's events outside its own loop otherwise)
    opened = None
    try:
        window.audio.set_muted(True)
        window.scene_controller.load_scene(START, strict=False)
        world = json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"]
        opened = open_studio(window, root, world, START)
        assert opened is not None
        yield opened
    finally:
        if opened is not None:
            opened.release_project()
        dispose_game_window(window)
        clear_launched_project_root()


def _guide(studio: Any) -> dict[str, Any]:
    found: dict[str, Any] = next(e for e in ops.entities(studio.project.scene()) if e["name"] == "Guide")
    return found


def _type(studio: Any, key: str, text: str) -> None:
    """Click in the box, type ``text`` and press Enter."""
    field = studio._focusable[key]
    if not field.active:
        field.activate()
    field.text = text
    studio.on_key_press(optional_arcade.arcade.key.ENTER, 0)


def test_a_box_shows_the_value_it_took_after_a_refused_one(studio: Any) -> None:
    studio.select(_guide(studio)["id"])
    studio._open_tab("look")
    _type(studio, "look_scale", "41")
    assert "between 0.1 and 10" in studio.message and studio._focusable["look_scale"].text == "41", "refused: kept to correct"
    assert not studio.save() and studio.message.startswith("Not saved.")
    _type(studio, "look_scale", "4")
    assert _guide(studio)["scale"] == 4.0
    assert studio._focusable["look_scale"].text == "4", "the box shows what it took, not the refused text"
    assert studio.save(), studio.message
    assert _guide(studio)["scale"] == 4.0


def _add(studio: Any, name: str) -> None:
    studio._open_picker()
    studio.add_behaviour(name)


def _config(studio: Any, name: str) -> dict[str, Any]:
    config: dict[str, Any] = _guide(studio)["behaviour_config"][name]
    return config


def _swing_at_the_guide(studio: Any) -> tuple[float, float]:
    """F4, the player beside the Guide, facing it, one attack: the Guide's health before and after."""
    studio.play()
    window = studio.window
    try:
        sprites = {s.mesh_name: s for s in window.scene_controller.all_sprites}
        player, guide = sprites["Player"], sprites["Guide"]
        health = next(b for b in guide.mesh_behaviours_runtime if type(b).__name__ == "Health")
        before = health.hp
        player.center_x, player.center_y = guide.center_x - 30, guide.center_y
        next(b for b in player.mesh_behaviours_runtime if type(b).__name__ == "Combat").attack(toward=(1.0, 0.0))
        for _ in range(5):
            window.dispatch_event("on_update", 1 / 60)
        return before, health.hp
    finally:
        studio.stop()


def test_a_person_made_an_enemy_in_studio_can_be_hurt(studio: Any) -> None:
    player = next(e for e in ops.entities(studio.project.scene()) if e["name"] == "Player")
    studio.select(player["id"])
    _add(studio, "Combat")
    studio.select(_guide(studio)["id"])
    _add(studio, "Health")
    _type(studio, "param_Health_max_hp", "20")
    before, after = _swing_at_the_guide(studio)
    assert before == after == 20, "a person is safe from the player's attacks, as before"
    _add(studio, "Combat")
    assert _guide(studio)["tag"] == "npc" and _config(studio, "Combat")["target_tag"] == "enemy"

    _add(studio, "EnemyAI")
    enemy = _guide(studio)
    assert enemy["tag"] == "enemy" and ops.casts_shadow(enemy), "an enemy, its lamp shadow kept"
    assert _config(studio, "Combat")["target_tag"] == "player", "it attacks the player, not enemies (itself)"
    assert "enemy now" in studio.message
    before, after = _swing_at_the_guide(studio)
    assert after < before == 20, "the player's attack hurts it"

    studio.undo()
    person = _guide(studio)
    assert person["tag"] == "npc" and "EnemyAI" not in person["behaviours"] and "cast_shadow" not in person, "one undo step"
    assert _config(studio, "Combat")["target_tag"] == "enemy"


def test_the_enemy_switch_works_both_ways_and_leaves_other_objects_alone(studio: Any) -> None:
    studio.select(_guide(studio)["id"])
    studio.set_enemy(_guide(studio), True)
    assert _guide(studio)["tag"] == "enemy" and _guide(studio)["cast_shadow"] == {"enabled": True}
    _add(studio, "Combat")
    assert _config(studio, "Combat")["target_tag"] == "player", "an attack added to an enemy aims at the player"
    studio.set_enemy(_guide(studio), False)
    assert _guide(studio)["tag"] == "npc" and "cast_shadow" not in _guide(studio)
    _add(studio, "PatternAttacker")
    assert _guide(studio)["tag"] == "enemy", "the third behaviour that is an enemy's"
    studio.undo()
    assert not any(can_be_enemy({"tag": tag, "behaviours": []}, {"enemy"}) for tag in ("player", "door", "spawn_point", "boss"))


def _shown(studio: Any) -> list[str]:
    """The inspector's texts, top to bottom."""
    return [str(w.text) for w in studio.ui.walk_widgets() if getattr(w, "text", "")]


def _click(studio: Any, label: str) -> None:
    next(w for w in studio.ui.walk_widgets() if getattr(w, "text", "") == label and hasattr(w, "on_click")).on_click(None)


def test_the_switch_is_named_by_what_it_does_and_keeps_the_behaviours(studio: Any) -> None:
    studio.select(_guide(studio)["id"])
    for name in ("Health", "Combat", "EnemyAI"):
        _add(studio, name)
    before = _guide(studio)
    studio.expanded = None
    studio._rebuild()
    _click(studio, "The player can hit it: On")
    off = _guide(studio)
    assert "can no longer hit it. What it does itself stays as it is." in studio.message
    assert off["tag"] == "npc" and (off["behaviours"], off["behaviour_config"]) == (before["behaviours"], before["behaviour_config"])
    _click(studio, "The player can hit it: Off")
    assert _guide(studio)["tag"] == "enemy" and "The player can hit it." in studio.message
    assert _guide(studio)["behaviour_config"] == before["behaviour_config"]


def test_a_project_whose_player_hits_people_gets_no_enemies_it_cant_hit(studio: Any) -> None:
    """The way round before the switch: the player's own attack aimed at the tag npc."""
    player = next(e for e in ops.entities(studio.project.scene()) if e["name"] == "Player")
    studio.select(player["id"])
    _add(studio, "Combat")
    studio._edit(lambda s: ops.set_behaviour_param(s, player["id"], "Combat", "target_tag", "npc"))
    studio.select(_guide(studio)["id"])
    _add(studio, "Health")
    _add(studio, "EnemyAI")
    assert _guide(studio)["tag"] == "npc", "still what this project's player hits"
    assert not any(text.startswith("The player can hit it") for text in _shown(studio))


def test_a_warning_for_a_character_that_attacks_the_player_but_cant_be_hit_back(studio: Any) -> None:
    def warned() -> bool:
        studio.expanded = None
        studio._rebuild()
        return any("can't hit it back" in text for text in _shown(studio))

    studio.select(_guide(studio)["id"])
    for name in ("Health", "Combat"):
        _add(studio, name)
        assert not warned(), "nothing makes it attack yet"
    _add(studio, "EnemyAI")
    assert not warned(), "an enemy: the player can hit it"
    _click(studio, "The player can hit it: On")
    assert warned()
    _click(studio, "The player can hit it: Off")
    assert not warned()


def _health_beside_the_guide(studio: Any, dx: float, seconds: list[float]) -> list[float]:
    """F4 with the player ``dx`` px from the Guide, doing nothing: the player's health at each of ``seconds``."""
    studio.play()
    window = studio.window
    try:
        sprites = {s.mesh_name: s for s in window.scene_controller.all_sprites}
        player, guide = sprites["Player"], sprites["Guide"]
        health = next(b for b in player.mesh_behaviours_runtime if type(b).__name__ == "Health")
        assert health.hp == 30
        player.center_x, player.center_y = guide.center_x + dx, guide.center_y
        seen, frame = [], 0
        for until in seconds:
            while frame < until * 60:
                window.dispatch_event("on_update", 1 / 60)
                frame += 1
            seen.append(health.hp)
        return seen
    finally:
        studio.stop()


@pytest.mark.parametrize("behaviours", [("Combat", "EnemyAI"), ("EnemyAI", "Combat"), ("Shooter", "RangedEnemyAI")])
def test_an_enemy_made_in_studio_with_nothing_set_hurts_a_new_projects_player(studio: Any, behaviours: tuple[str, ...]) -> None:
    studio.select(_guide(studio)["id"])
    for name in ("Health", *behaviours):
        _add(studio, name)
    after = _health_beside_the_guide(studio, 40 if "Combat" in behaviours else 150, [3.0])[0]
    assert 0 < after < 30, "it hurts, and three seconds are no defeat"


def test_a_hazard_made_in_studio_with_nothing_set_hurts_but_not_all_at_once(studio: Any) -> None:
    studio.select(_guide(studio)["id"])
    _add(studio, "DamageOnTouch")
    first, second, third = _health_beside_the_guide(studio, 0, [0.5, 1.5, 2.5])
    assert 30 > first > second > third > 0, (first, second, third)
    assert first == 27, "one hit in the first half second: 5 less the player's defence of 2"


def test_settings_open_on_the_game_over_screen_close_when_the_play_test_stops(studio: Any) -> None:
    from engine.game_runtime.defeat import show_game_over

    key, window = optional_arcade.arcade.key, studio.window
    studio.play()
    show_game_over(window)
    window.on_key_press(key.ESCAPE, 0)
    assert window.pause_menu.visible
    studio.stop()
    studio.play()
    try:
        assert not window.pause_menu.visible, "the next play-test starts without them"
        window.on_key_press(key.ESCAPE, 0)
        assert (window.pause_menu.visible, window.pause_menu.state) == (True, "main"), "and Esc opens the whole menu"
    finally:
        studio.stop()


def test_the_switch_leaves_a_persons_own_attack_alone_unless_it_hunts_the_player(studio: Any) -> None:
    studio.select(_guide(studio)["id"])
    for name in ("Health", "Combat"):
        _add(studio, name)
    person = _guide(studio)
    studio.set_enemy(person, True)
    assert (_guide(studio)["tag"], _config(studio, "Combat")["target_tag"]) == ("enemy", "enemy"), "only the tag"
    studio.set_enemy(_guide(studio), False)
    assert _guide(studio) == person, "On and Off: as it was"

    studio.set_enemy(_guide(studio), True)
    _add(studio, "EnemyAI")
    assert _config(studio, "Combat")["target_tag"] == "player", "hunting the player now, not itself"

    # An enemy from before the switch: tag npc, its attack at its default.
    studio._edit(lambda s: ops.set_behaviour_param(s, person["id"], "Combat", "target_tag", "enemy"))
    studio._edit(lambda s: ops.set_entity_fields(s, person["id"], tag="npc"))
    studio.set_enemy(_guide(studio), True)
    assert _config(studio, "Combat")["target_tag"] == "player" and "looks for the player now" in studio.message


def test_an_object_that_only_names_its_prefab_counts_by_the_prefabs_tag(studio: Any) -> None:
    from engine.prefabs import get_prefab_manager

    base = {"name": "Ogre", "behaviours": ["Health", "Combat", "EnemyAI"],
            "behaviour_config": {"Combat": {"target_tag": "player"}, "EnemyAI": {}}}
    file = studio.project.root / "assets/prefabs.json"
    file.write_text(json.dumps([*json.loads(file.read_text(encoding="utf-8")), *(
        {"id": f"{tag}_ogre", "display_name": "Ogre", "tags": [], "entity": {**base, "tag": tag}} for tag in ("enemy", "boss", "npc"))]), encoding="utf-8")
    get_prefab_manager().load(force=True)
    guide = _guide(studio)["id"]

    def shown(prefab: str) -> tuple[bool, set[str]]:
        entity = {"id": guide, "name": "Guide", "x": 320.0, "y": 128.0, "prefab_id": prefab}
        studio.project.edit_scene(lambda s: {**s, "entities": [entity if e["id"] == guide else e for e in s["entities"]]})
        studio.selected = None
        studio.select(guide)
        studio._open_tab("behaviours")
        texts = _shown(studio)  # (a button's text twice: its own and its label's)
        return any("can't hit it back" in text for text in texts), {x for x in texts if x.startswith("The player can hit it")}

    assert shown("enemy_ogre") == (False, {"The player can hit it: On"})
    assert shown("boss_ogre") == (True, set()), "this player hits enemies, and a project's own tag stays its own"
    assert shown("npc_ogre") == (True, {"The player can hit it: Off"})


def test_a_sword_put_on_and_taken_off_in_the_bag_counts_once_and_then_not_at_all(studio: Any) -> None:
    """The player's attack, left as Studio adds it (its stats'), on an enemy made in Studio: 5 bare, 10 with a +5 sword."""
    from engine.inventory import get_or_create_inventory

    player = next(e for e in ops.entities(studio.project.scene()) if e["name"] == "Player")
    studio.select(player["id"])
    _add(studio, "Combat")
    studio.select(_guide(studio)["id"])
    _add(studio, "Health")
    _type(studio, "param_Health_max_hp", "50")
    studio.set_enemy(_guide(studio), True)
    key, window = optional_arcade.arcade.key, studio.window
    studio.play()
    try:
        assert get_or_create_inventory(window.game_state_controller.state.values).add_item("rusty_sword")
        sprites = {s.mesh_name: s for s in window.scene_controller.all_sprites}
        hero, guide = sprites["Player"], sprites["Guide"]
        health = next(b for b in guide.mesh_behaviours_runtime if type(b).__name__ == "Health")
        combat = next(b for b in hero.mesh_behaviours_runtime if type(b).__name__ == "Combat")
        lost = []
        for worn in ("", "put on", "taken off"):
            if worn:
                window.toggle_inventory_overlay()
                window.on_key_press(key.E, 0)
                window.toggle_inventory_overlay()
            hero.center_x, hero.center_y = guide.center_x - 30, guide.center_y
            before = health.hp
            assert combat.attack(toward=(1.0, 0.0))
            for _ in range(70):
                window.dispatch_event("on_update", 1 / 60)
            lost.append(before - health.hp)
        assert lost == [5.0, 10.0, 5.0]
    finally:
        studio.stop()


def test_studio_adds_attacks_and_hazards_with_values_but_never_the_players_own(studio: Any) -> None:
    fields = {b["name"]: {f["name"]: f["default"] for f in b["fields"]} for b in ops.behaviour_catalog()}
    studio.select(_guide(studio)["id"])
    for name, values in {"Combat": {"damage": 5.0}, "Shooter": {"damage": 5.0}, "Projectile": {"damage": 5.0},
                         "DamageOnTouch": {"damage": 5.0, "cooldown": 1.0}}.items():
        _add(studio, name)
        assert _config(studio, name) == {**fields[name], **values}, name
        assert fields[name]["damage"] == 1.0, "the behaviour's own default is as it was"
        studio.undo()
        assert name not in _guide(studio)["behaviours"], "one undo step"
    studio.select(next(e for e in ops.entities(studio.project.scene()) if e["name"] == "Player")["id"])
    _add(studio, "Combat")
    player = next(e for e in ops.entities(studio.project.scene()) if e["name"] == "Player")
    assert "damage" not in player["behaviour_config"]["Combat"], "(its stats' attack)"
