"""A new project's player starts with health (30 of 30), and nothing in it needs adding by hand.

Every template's player (the shared ``player`` prefab, the room each one starts in, a room added later) has Health;
then a fresh 2D and a fresh HD-2D game are played in a hidden window with real keys (tests/_e2e_creator_driver.py,
a process per game): a potion from the bag heals, a hazard hurts, losing it all is game over and SPACE brings the
player back at full health.

The hazards and the pickup are left on their defaults: "player" in any case means the player by the one-player rule,
which a new project's "Player" is (it was an exact sprite name, and missed it).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine import project_ops as ops
from engine.player_identity import is_player_payload
from engine.project_scaffold import create_project
from engine.project_templates import list_templates
from tests.test_e2e_creator_workflow import SIGN, _child, _mesh

TEMPLATES = [t.id for t in list_templates()]


def _rooms(root: Path) -> list[dict[str, Any]]:
    world = json.loads((root / "packs/core_regions/worlds/main.json").read_text(encoding="utf-8"))
    return [json.loads((root / rel).read_text(encoding="utf-8")) for _key, _label, rel in ops.world_rooms(world)]


@pytest.mark.fast
@pytest.mark.parametrize("template", TEMPLATES)
def test_every_templates_player_has_health(template: str, tmp_path: Path) -> None:
    root = tmp_path / "game"
    create_project(root, "Game", template_id=template)
    prefabs = json.loads((root / "assets/prefabs.json").read_text(encoding="utf-8"))
    shared = next(p for p in prefabs if p["id"] == ops.PLAYER_PREFAB)["entity"]
    assert "Health" in shared["behaviours"], shared["behaviours"]
    assert shared["behaviour_config"]["Health"] == {"invulnerable": False}, "no hp or max_hp: the player's stats give 30"
    for room in _rooms(root):
        players = [e for e in room["entities"] if is_player_payload(e)]
        assert players and all(e.get("prefab_id") == ops.PLAYER_PREFAB for e in players), room["name"]
    # a room made later (Studio's New Room, mesh author) copies the shared player: Health too
    world = json.loads((root / "packs/core_regions/worlds/main.json").read_text(encoding="utf-8"))
    _, made, _, _ = ops.new_room(world, "Cellar", "packs/core_regions/scenes", shared)
    assert "Health" in next(e for e in made["entities"] if is_player_payload(e))["behaviours"]


def _plan(root: Path, hd2d: bool = False) -> list[dict[str, Any]]:
    start = json.loads((root / "packs/core_regions/scenes/start.json").read_text(encoding="utf-8"))
    hero = next(e for e in start["entities"] if is_player_payload(e))
    px, py = float(hero["x"]), float(hero["y"])
    ops_: list[dict[str, Any]] = []

    def place(name: str, x: float, y: float, behaviour: str, params: dict[str, Any]) -> None:
        ref = {"room": "start", "entity_id": f"@{len(ops_)}"}
        ops_.extend([{"op": "place_blank", "room": "start", "name": name, "x": x, "y": y},
                     {"op": "set_picture", "sprite": SIGN, **ref},
                     {"op": "add_behaviour", "behaviour": behaviour, **ref},
                     *({"op": "set_behaviour_param", "behaviour": behaviour, "param": k, "value": v, **ref}
                       for k, v in params.items())])

    # (a few steps from the start, each reached from the last: an HD-2D village has walls and doors further on)
    near = hd2d
    place("Potion", px + 22, py + (60 if near else 192), "PickupCollectible", {"item_id": "healing_potion", "item_amount": 4})
    place("Thorns", px + (110 if near else 322), py + (0 if near else 192), "DamageOnTouch",
          {"damage": 7, "once": True})
    place("Deadly", px + (200 if near else 322), py + (-80 if near else 40), "DamageOnTouch",
          {"damage": 500, "once": True})
    place("Charm", px + (110 if near else 322), py + (0 if near else 192), "Collectible", {})  # (under the Thorns)
    return ops_


@pytest.mark.integration
@pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")
@pytest.mark.parametrize("template", ["starter", "hd2d_rpg"])
def test_a_fresh_game_heals_hurts_and_recovers(template: str, tmp_path: Path) -> None:
    assert _mesh("new", "game", "--template", template, "--dest", str(tmp_path))[0] == 0
    root = tmp_path / "game"
    plan = tmp_path / "changes.json"
    plan.write_text(json.dumps(_plan(root, template == "hd2d_rpg")), encoding="utf-8")
    code, out = _mesh("author", "apply", str(plan), "--project", str(root))
    assert code == 0 and json.loads(out)["ok"], out

    facts = _child("fresh_health", root, tmp_path)
    assert facts["start"]["hp"] == facts["start"]["max_hp"] == 30.0
    assert facts["start"]["hud"] == "30 / 30" and facts["start"]["potions"] == 0
    assert facts["picked"]["potions"] == 4
    assert facts["overlaps"] == facts["overlaps_used"] == [], "the health bar covers no other text"
    hurt, used = facts["hurt"], facts["used"]
    assert hurt["hp"] < 30.0 and hurt["hud"] == f"{hurt['hp']:.0f} / 30" and hurt["potions"] == 4
    assert used["opened"] and used["closed"]
    assert used["hp"] > hurt["hp"] and used["potions"] == 3 and used["hud"] == f"{used['hp']:.0f} / 30"
    assert facts["charm_taken"] is True, "the default Collectible is picked up by the player"
    assert facts["defeated"] == {"hero_gone": True, "game_over": True, "screen": True}
    retried = facts["retried"]
    assert (retried["game_over"], retried["screen"]) == (False, False)
    assert retried["hp"] == retried["max_hp"] == 30.0 and retried["hud"] == "30 / 30"


@pytest.mark.integration
@pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")
def test_a_monster_battle_hides_the_health_bar_and_it_comes_back(tmp_path: Path) -> None:
    assert _mesh("new", "game", "--template", "monster", "--dest", str(tmp_path))[0] == 0
    facts = _child("battle_hud", tmp_path / "game", tmp_path)
    assert facts["overworld"] is True and facts["battle_started"] is True
    assert facts["in_battle"] is False, "no player health bar beside the monster's HP"
    assert (facts["after_defeat"], facts["after_escape"]) == (True, True)
    assert facts["after_load"] is True
    assert facts["battle_after_load"] == [True, False], "a load keeps a battle that is still on, with its bar hidden"
    assert facts["after_new_game"] == [False, True], "a new game abandons the battle: the bar is back"
