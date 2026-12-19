"""C-10 (#855): the player's stats, its equipment bonus and the HD-2D reseat follow the engine's one player rule
(engine/player_identity.py), not the exact tag "player". A "Player"-tagged hero and a PlayerController-only hero get
them as a "player"-tagged one does; a non-player never does; of two tagged players, only the one the game finds.

A real hidden window loading a real room (tests/_b01_arena.py): Health and Combat take the player's stats in their
constructors, inside the room's load, before its sprites join all_sprites, which is the case a sprite-only check misses.
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from tests._b01_arena import PIC, Arena, close_window, make_window

pytestmark = [pytest.mark.integration,  # (real hidden windows: the gpu lane runs this, TD0 D-05)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

MAX_HP, ATTACK, DEFENSE, WEAPON = 37.0, 4.0, 3.0, 5.0
HEROES = {  # the variant: (tag, behaviours). Health before PlayerController: its constructor runs first.
    "tag player": ("player", ["Health", "Combat"]),
    "tag Player": ("Player", ["Health", "Combat"]),
    "PlayerController only": (None, ["Health", "Combat", "PlayerController"]),
}


def _entity(eid: str, x: float, tag: str | None, behaviours: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {"id": eid, "name": eid, "x": x, "y": 50, "sprite": PIC, "behaviours": behaviours}
    if tag is not None:
        out["tag"] = tag
    return out  # (no max_hp, hp or damage written: the player's come from its stats, #651)


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Arena]:
    window = make_window()
    cfg = window.engine_config
    cfg.player_base_max_hp, cfg.player_base_attack, cfg.player_base_defense = MAX_HP, ATTACK, DEFENSE
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _behaviour(arena: Arena, eid: str, name: str) -> Any:
    return next(b for b in arena.by_id(eid).mesh_behaviours_runtime if type(b).__name__ == name)


def _enter(arena: Arena, variant: str) -> None:
    tag, behaviours = HEROES[variant]
    arena.write_room(_entity("hero", 50, tag, behaviours), _entity("goblin", 90, "enemy", ["Health", "Combat"]))
    arena.enter()


@pytest.mark.parametrize("variant", sorted(HEROES))
def test_the_player_gets_its_stats_by_the_engines_rule(arena: Arena, variant: str) -> None:
    _enter(arena, variant)
    health, combat = _behaviour(arena, "hero", "Health"), _behaviour(arena, "hero", "Combat")
    assert (health.max_hp, health.hp, combat.damage) == (MAX_HP, MAX_HP, ATTACK)
    health.apply_damage(10, source_entity="goblin")
    assert health.hp == MAX_HP - (10 - DEFENSE)  # (its defense)
    goblin = _behaviour(arena, "goblin", "Health")
    assert (goblin.max_hp, _behaviour(arena, "goblin", "Combat").damage) == (1.0, 1.0)  # (a non-player: defaults)
    goblin.hp = goblin.max_hp = 20.0
    goblin.apply_damage(10, source_entity="hero")
    assert goblin.hp == 10.0  # (no defense)


@pytest.mark.parametrize("variant", sorted(HEROES))
def test_the_players_swing_gets_its_weapon_bonus(arena: Arena, variant: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.inventory as inventory

    _enter(arena, variant)
    monkeypatch.setattr(arena.window.game_state_controller, "equipped_in_kind", lambda kind: "blade" if kind == "weapon" else None)
    blade = SimpleNamespace(effects={"damage": WEAPON})
    monkeypatch.setattr(inventory, "load_item_database", lambda: SimpleNamespace(get=lambda i: blade if i == "blade" else None))
    made: list[dict[str, Any]] = []
    create = arena.controller._create_sprite
    monkeypatch.setattr(arena.controller, "_create_sprite", lambda data: (made.append(data), create(data))[1])
    _behaviour(arena, "hero", "Combat")._spawn_hitbox()
    _behaviour(arena, "goblin", "Combat")._spawn_hitbox()
    assert [d["behaviour_config"]["Hitbox"]["damage"] for d in made] == [ATTACK + WEAPON, 1.0]


class _World:
    """What refresh_structures asks of an HD-2D world (the real one needs the room's 3D models): it records reseats."""

    def __init__(self) -> None:
        self.hidden: frozenset[str] = frozenset()
        self.reseated: list[str] = []

    def set_hidden(self, hidden: frozenset[str]) -> None:
        self.hidden = hidden

    def reseat(self, sprite: Any) -> bool:
        self.reseated.append(sprite.mesh_id)
        return True


@pytest.mark.parametrize("variant", sorted(HEROES))
def test_the_player_is_reseated_when_a_structure_hides_or_shows(arena: Arena, variant: str) -> None:
    from engine.hd2d.runtime import refresh_structures

    _enter(arena, variant)
    renderer = SimpleNamespace(gate_flags=("open",), gate_seen=None, hidden=frozenset())
    renderer.gate_snapshot = lambda: (True,)
    renderer.hidden_now = lambda: frozenset({"gate"})
    renderer.set_hidden_ids = lambda ids: setattr(renderer, "hidden", ids)
    world = _World()
    arena.window.hd2d_renderer, arena.window.hd2d_world = renderer, world
    try:
        refresh_structures(arena.window)
    finally:
        arena.window.hd2d_renderer = arena.window.hd2d_world = None
    assert world.reseated == ["hero"]  # (the goblin has never moved on the room's floors: no mesh_hd2d_floor)


def test_of_two_tagged_players_only_the_one_the_game_finds_gets_the_players_stats(arena: Arena) -> None:
    """Health and Combat gave both the player's stats (the exact tag on each); now only the player the game finds,
    the first. No scanned project has a room with two (TD2-S5 Phase A)."""
    arena.write_room(_entity("hero_a", 50, "player", ["Health", "Combat"]), _entity("hero_b", 90, "player", ["Health", "Combat"]))
    arena.enter()
    assert arena.controller._find_player_sprite() is arena.by_id("hero_a")
    assert (_behaviour(arena, "hero_a", "Health").max_hp, _behaviour(arena, "hero_a", "Combat").damage) == (MAX_HP, ATTACK)
    assert (_behaviour(arena, "hero_b", "Health").max_hp, _behaviour(arena, "hero_b", "Combat").damage) == (1.0, 1.0)
    for eid, after in (("hero_a", 20.0 - (10 - DEFENSE)), ("hero_b", 10.0)):  # (a hit, after the load: its defense)
        health = _behaviour(arena, eid, "Health")
        health.hp = health.max_hp = 20.0
        health.apply_damage(10, source_entity="goblin")
        assert health.hp == after, eid


def test_a_room_rebuilt_in_one_frame_gives_its_new_hero_the_players_stats(arena: Arena) -> None:
    """#908 review F1: in-game undo/redo, the command palette and entity paint rebuild the room in place
    (debug_apply_authored_scene_payload: its layers cleared, every sprite made again). The finder's walk from before
    the rebuild must not judge the new hero: its Health and Combat take the player's stats, and it is the one found."""
    import copy

    from engine.player_identity import find_player_sprite

    tag, behaviours = HEROES["tag player"]  # (the goblin made first: the hero is the last to join its layer)
    arena.write_room(_entity("goblin", 90, "enemy", ["Health", "Combat"]), _entity("hero", 50, tag, behaviours))
    arena.enter()
    ctrl = arena.controller
    ctrl.mesh_tick = getattr(ctrl, "mesh_tick", 0) + 1  # (a frame: the HUD's walk finds the hero)
    old = arena.by_id("hero")
    assert find_player_sprite(ctrl) is old
    assert ctrl.debug_apply_authored_scene_payload(copy.deepcopy(ctrl._loaded_scene_source_data))
    hero = arena.by_id("hero")
    assert hero is not old and find_player_sprite(ctrl) is hero
    health, combat = _behaviour(arena, "hero", "Health"), _behaviour(arena, "hero", "Combat")
    assert (health.max_hp, health.hp, combat.damage) == (MAX_HP, MAX_HP, ATTACK)
    assert _behaviour(arena, "goblin", "Health").max_hp == 1.0


def test_a_hero_deleted_in_one_frame_is_no_longer_found(arena: Arena) -> None:
    """#908 review F1: a debug delete (_debug_remove_sprite: the list's own remove, then the behaviours' ending)."""
    from engine.player_identity import find_player_sprite
    from engine.scene_runtime.authoring.entity_ops_parts._shared import _debug_remove_sprite

    _enter(arena, "tag player")
    ctrl = arena.controller
    ctrl.mesh_tick = getattr(ctrl, "mesh_tick", 0) + 1
    hero = arena.by_id("hero")
    assert find_player_sprite(ctrl) is hero
    _debug_remove_sprite(ctrl, hero)
    assert find_player_sprite(ctrl) is None and not ctrl._find_player_sprite()


@pytest.mark.parametrize("tag", ["player", "Player"])
def test_a_tagged_hero_added_beside_a_playercontroller_escort_gets_the_players_stats(arena: Arena, tag: str) -> None:
    """TD2-S5c (S5-3, a #902 regression): the room's only player so far is an escort with just a PlayerController; a
    hero tagged player (any case, D1) is added while the game runs, made by _create_sprite and appended to its layer as
    paint, the palette and the console do. While its behaviours are made it isn't in the room yet, so the finder finds
    the escort; once it joins it outranks the escort (tagged before PlayerController-only), so its Health and Combat
    take the player's stats. Before S5 "player" got them (37/4) and "Player" didn't; after S5 neither did (1/1)."""
    arena.write_room(_entity("escort", 50, None, ["Health", "Combat", "PlayerController"]),
                     _entity("goblin", 90, "enemy", ["Health", "Combat"]))
    arena.enter()
    ctrl = arena.controller
    ctrl.mesh_tick = getattr(ctrl, "mesh_tick", 0) + 1  # (a frame: the HUD's walk finds the escort)
    assert ctrl._find_player_sprite() is arena.by_id("escort")
    hero = ctrl._create_sprite(_entity("hero", 70, tag, ["Health", "Combat"]))
    ctrl.layers["entities"].append(hero)
    ctrl.mesh_tick += 1  # (the next frame)
    assert ctrl._find_player_sprite() is hero
    health, combat = _behaviour(arena, "hero", "Health"), _behaviour(arena, "hero", "Combat")
    assert (health.max_hp, health.hp, combat.damage) == (MAX_HP, MAX_HP, ATTACK)
