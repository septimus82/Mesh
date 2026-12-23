"""#806 E44: a DropTable with ``coins`` drops its rolled gold as coins (engine.behaviours.coin_pickup): split biggest
first, scattered clear of walls, popping out STAGGER s apart, bouncing (HOPS) to rest REST px up, collected by the
player walking into them (counter, "+N", sound), gone on a room change and never in a save."""
from __future__ import annotations

import json
import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine import optional_arcade
from engine.behaviours.coin_pickup import HALF, HOPS, REST, SCATTER, STAGGER, hop, land, parse_scatter, split
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.world import World

GOLD, SILVER, COPPER = 100, 10, 1


@pytest.mark.fast
def test_split_pays_biggest_coin_first() -> None:
    assert split(123, [1, 100, 10]) == [100, 10, 10, 1, 1, 1]
    assert split(9, [100, 10, 1]) == [1] * 9
    assert split(200, [100, 10, 1]) == [100, 100]
    assert split(0, [100, 10, 1]) == []
    assert split(127, [100, 5]) == [100, 5, 5, 5, 5, 5]  # (2 left over: the DropTable pays it at once)


@pytest.mark.fast
def test_bounce_is_three_shrinking_hops_then_rest() -> None:
    starts = [0.0, HOPS[0][1], HOPS[0][1] + HOPS[1][1]]
    for (height, length), start in zip(HOPS, starts):
        assert hop(start) == pytest.approx(REST)
        assert hop(start + length / 2) == pytest.approx(REST + height)  # h * 4t(1 - t) at t = 1/2
        assert hop(start + length / 4) == pytest.approx(REST + height * 0.75)
    total = sum(length for _h, length in HOPS)
    assert hop(total) == pytest.approx(REST) and hop(total + 5.0) == REST
    assert [h for h, _l in HOPS] == [26.0, 11.0, 4.0] and [length for _h, length in HOPS] == [0.42, 0.28, 0.18]


@pytest.mark.fast
def test_hd2d_coins_land_on_a_floor_never_past_its_edge() -> None:
    """At the ground's west edge (x 0), half the directions have no floor: every coin still lands on the ground, and
    records the floor it landed on, not the enemy's."""
    world = World(parse_hd2d({"ground": {"elevation": 64}}), {})
    window = SimpleNamespace(hd2d_world=world, scene_controller=SimpleNamespace(solid_sprites=None))
    rng = random.Random(3)
    spot = {"x": 2.0, "y": 100.0, "elevation": 64.0, "floor": "deck"}
    for _ in range(20):
        coin = SimpleNamespace(center_x=0.0, center_y=0.0, mesh_entity_data={"elevation": 64.0})
        land(window, coin, spot, rng)
        assert coin.center_x >= 0.0
        assert world.stand(coin.center_x / PIXELS_PER_METRE, coin.center_y / PIXELS_PER_METRE, 2.0, HALF, HALF)
        assert coin.mesh_entity_data["elevation"] == 64.0 and coin.mesh_hd2d_floor == "ground"


@pytest.mark.fast
def test_hd2d_coins_miss_the_solids_on_their_level_only() -> None:
    """A crate on the ground east of the enemy is never landed in; one 6 m up west of it (on a deck) is no obstacle."""
    arcade = optional_arcade.arcade
    world = World(parse_hd2d({"ground": {"elevation": 64}}), {})
    crate, high = arcade.SpriteSolidColor(64, 64, 250, 100), arcade.SpriteSolidColor(64, 64, 150, 100)
    crate.mesh_entity_data, high.mesh_entity_data = {"elevation": 64.0}, {"elevation": 64.0 + 6 * PIXELS_PER_METRE}
    window = SimpleNamespace(hd2d_world=world, scene_controller=SimpleNamespace(solid_sprites=[crate, high]))
    rng = random.Random(5)
    under_high = 0
    for _ in range(30):
        coin = arcade.SpriteSolidColor(18, 18)
        coin.mesh_entity_data = {"elevation": 64.0}
        land(window, coin, {"x": 200.0, "y": 100.0, "elevation": 64.0}, rng)
        assert not arcade.check_for_collision(coin, crate), "a coin landed in the crate"
        under_high += arcade.check_for_collision(coin, high)
    assert under_high > 0


@pytest.mark.fast
def test_hd2d_bounce_is_the_coins_elevation_even_without_a_world() -> None:
    """An HD-2D room is one with its renderer: a flat one with no colliding models has no World (build_world), and its
    coins still bounce by elevation, never by y (which is depth there)."""
    from engine.behaviours.coin_pickup import CoinPickup

    window = SimpleNamespace(hd2d_world=None, hd2d_renderer=SimpleNamespace(),
                             scene_controller=SimpleNamespace(_find_player_sprite=lambda: None))
    coin = SimpleNamespace(center_x=100.0, center_y=100.0, visible=True, mesh_entity_data={"elevation": 64.0})
    behaviour = CoinPickup(coin, window, value=5, delay=0.1)
    assert coin.visible is False
    behaviour.update(0.1)
    assert coin.visible is True
    behaviour.update(HOPS[0][1] / 2)
    assert coin.mesh_entity_data["elevation"] == pytest.approx(64.0 + REST + HOPS[0][0])
    assert coin.center_y == 100.0  # (in HD-2D the picture stays on its spot: the renderer lifts it)
    behaviour.update(5.0)
    assert coin.mesh_entity_data["elevation"] == pytest.approx(64.0 + REST)


@pytest.mark.fast
def test_scatter_sets_how_far_coins_land() -> None:
    """A big enemy's body hides coins within the default 8-22 px: ``scatter`` [nearest, farthest] widens the ring."""
    window = SimpleNamespace(hd2d_world=None, scene_controller=SimpleNamespace(solid_sprites=None))
    rng = random.Random(7)
    for _ in range(40):
        coin = SimpleNamespace(center_x=0.0, center_y=0.0, mesh_entity_data={})
        land(window, coin, {"x": 500.0, "y": 500.0}, rng, (60.0, 90.0))
        assert 60.0 - 1e-6 <= ((coin.center_x - 500) ** 2 + (coin.center_y - 500) ** 2) ** 0.5 <= 90.0 + 1e-6


@pytest.mark.fast
@pytest.mark.parametrize(("raw", "expected"), [
    (None, SCATTER), ([90, 60], (60.0, 90.0)), ([-5, 30.5], (0.0, 30.5)), ([40, 40], (40.0, 40.0)),
    ([10], SCATTER), ([1, 2, 3], SCATTER), ("far", SCATTER), (50, SCATTER), ([True, 50], SCATTER),
    ([0, float("inf")], SCATTER),
])
def test_scatter_reads_nearest_and_farthest_or_falls_back(raw: Any, expected: tuple[float, float]) -> None:
    assert parse_scatter(raw) == expected


@pytest.mark.fast
def test_a_drop_table_lands_its_coins_within_its_scatter() -> None:
    from engine.behaviours.drop_table import DropTable
    from engine.events import MeshEventBus
    from engine.game_state_controller import GameStateController

    spawned: list[Any] = []
    entities = SimpleNamespace(enqueue_spawn=lambda coin, **_k: spawned.append(coin), apply_pending_ops=lambda *_a, **_k: None)
    controller = SimpleNamespace(solid_sprites=None, entities=entities, create_sprite=lambda data: SimpleNamespace(
        center_x=data["x"], center_y=data["y"], mesh_entity_data=data))
    window = SimpleNamespace(event_bus=MeshEventBus(), console_log=lambda _m: None, hd2d_world=None,
                             scene_controller=controller)
    window.game_state_controller = GameStateController(window)
    entity = SimpleNamespace(center_x=300.0, center_y=300.0)
    DropTable(entity, window, drops=[{"gold": 12}], coins=[{"value": 1, "sprite": "c.png"}], scatter=[70, 40], seed=3)
    window.event_bus.emit("died", actor=entity)
    assert len(spawned) == 12
    for coin in spawned:
        assert 40.0 - 1e-6 <= ((coin.center_x - 300) ** 2 + (coin.center_y - 300) ** 2) ** 0.5 <= 70.0 + 1e-6


@pytest.mark.fast
def test_without_a_scene_the_gold_is_paid_at_once() -> None:
    from engine.behaviours.drop_table import DropTable
    from engine.events import MeshEventBus
    from engine.game_state_controller import GameStateController

    window = SimpleNamespace(event_bus=MeshEventBus(), console_log=lambda _m: None)
    window.game_state_controller = GameStateController(window)
    entity = SimpleNamespace(center_x=0.0, center_y=0.0)
    DropTable(entity, window, drops=[{"gold": 123}], coins=[{"value": 10, "sprite": "c.png"}], currency="shells")
    window.event_bus.emit("died", actor=entity)
    assert window.game_state_controller.get_counter("shells") == 123
    assert window.game_state_controller.get_counter("gold") == 0


# ---------------------------------------------------------------------------------------------- a real game (hidden)
needs_arcade = pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")


def _strip(path: Path, rgb: tuple[int, int, int]) -> str:
    from PIL import Image

    Image.new("RGBA", (18 * 8, 18), (*rgb, 255)).save(path)
    path.with_suffix(".json").write_text(json.dumps({"w": 18, "h": 18, "frames": 8, "fps": 10.0}), encoding="utf-8")
    return str(path)


@pytest.fixture()
def arena(tmp_path: Path) -> Iterator[Any]:
    from tests._b01_arena import Arena, close_window, make_window

    window = make_window()
    try:
        yield Arena(window, tmp_path)
    finally:
        close_window(window)


def _coin(sprite: Any) -> Any:
    return next(b for b in sprite.mesh_behaviours_runtime if type(b).__name__ == "CoinPickup")


def _frames(arena: Any, seconds: float, each: Any = None) -> None:
    for _ in range(round(seconds / 0.05)):
        arena.window.on_update(0.05)
        if each is not None:
            each()


@pytest.mark.integration
@needs_arcade
def test_an_enemy_drops_coins_that_bounce_and_are_collected_never_saved(arena: Any, tmp_path: Path,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    from tests._b01_arena import PIC, set_hp

    tiers = [{"value": COPPER, "sprite": _strip(tmp_path / "coin_copper.png", (180, 100, 60))},
             {"value": GOLD, "sprite": _strip(tmp_path / "coin_gold.png", (250, 210, 60)), "sound": "sounds/coin.wav"},
             {"value": SILVER, "sprite": _strip(tmp_path / "coin_silver.png", (200, 200, 210))}]
    hero = {"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 40, "sprite": PIC, "scale": 0.25}
    goblin = {"id": "gob", "name": "Goblin", "x": 200, "y": 100, "sprite": PIC, "layer": "entities",
              "behaviours": ["Health", "DropTable"],
              "behaviour_config": {"Health": {"max_hp": 5, "hp": 5},
                                   "DropTable": {"drops": [{"gold": 123}], "coins": tiers, "seed": 7}}}
    rock = {"id": "rock", "name": "Rock", "x": 250, "y": 100, "sprite": PIC, "solid": True}  # (a wall east of it)
    arena.write_room(hero, goblin, rock)
    arena.enter()
    sounds: list[str] = []
    monkeypatch.setattr(arena.window.audio, "play_sound", lambda path, volume=1.0: sounds.append(path))
    gs = arena.window.game_state_controller

    set_hp(arena.by_id("gob"), 5)
    health = next(b for b in arena.by_id("gob").mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(99)

    coins = arena.named("Coin")
    by_value = sorted(coins, key=lambda s: -_coin(s).value)
    assert [_coin(s).value for s in by_value] == [GOLD, SILVER, SILVER, COPPER, COPPER, COPPER]  # 123
    assert gs.get_counter("gold") == 0  # (not paid at once)
    assert {s.mesh_entity_data["sprite"] for s in coins} == {t["sprite"] for t in tiers}
    assert all(s.mesh_animator is not None and (s.width, s.height) == (18, 18) for s in coins)  # (its strip spins)
    assert sorted(_coin(s).age for s in coins) == pytest.approx([-STAGGER * i for i in range(5, -1, -1)])
    assert sorted(s.visible for s in coins) == [False] * 5 + [True]  # (one at a time)
    rock_sprite = arena.by_id("rock")
    for s in coins:
        assert ((s.center_x - 200) ** 2 + (s.center_y - 100) ** 2) ** 0.5 <= SCATTER[1] + 1e-6
        assert not optional_arcade.arcade.check_for_collision(s, rock_sprite), "a coin landed in the wall"
    assert len({(round(s.center_x), round(s.center_y)) for s in coins}) == len(coins)  # (scattered)

    # A save while they lie there has none of them.
    saved = arena.save("slot1")
    assert not [e for e in saved["entities"] if e.get("name") == "Coin"]
    assert not [r for r in arena.records("slot1") if "Coin" in json.dumps(r)]

    peak = {id(s): 0.0 for s in coins}

    def heights() -> None:
        for s in coins:
            peak[id(s)] = max(peak[id(s)], s.center_y - _coin(s)._floor)

    _frames(arena, 1.6, heights)  # (the last one pops out at 0.35 s and lands at 1.23 s)
    for s in coins:
        assert s.visible and s.center_y == pytest.approx(_coin(s)._floor + REST)  # at rest
        assert peak[id(s)] > REST + 20.0  # (it hopped)
    assert gs.get_counter("gold") == 0  # (the hero is away from them)

    while arena.named("Coin"):
        target = arena.named("Coin")[0]
        hero_sprite = arena.by_id("hero")
        hero_sprite.center_x, hero_sprite.center_y = target.center_x, target.center_y
        before = gs.get_counter("gold")
        # (two frames: a sprite listed after one taken in the same frame misses that frame's update, engine-wide)
        _frames(arena, 0.1)
        assert target not in arena.sprites() and gs.get_counter("gold") > before
    texts = sorted(n.text for n in arena.window.damage_numbers_overlay.model.items)
    assert gs.get_counter("gold") == 123
    assert texts == sorted(["+100", "+10", "+10", "+1", "+1", "+1"])
    assert sounds == ["sounds/coin.wav"]

    # Coins never outlive the room: a fresh drop, then a room change, then a save.
    arena.write_room(hero, {**goblin, "id": "gob2"}, rock)  # (room memory keeps the first goblin dead)
    arena.enter()
    health = next(b for b in arena.by_id("gob2").mesh_behaviours_runtime if type(b).__name__ == "Health")
    health.apply_damage(99)
    assert len(arena.named("Coin")) == 6
    arena.enter()
    assert arena.named("Coin") == []
    saved = arena.save("slot2")
    assert not [e for e in saved["entities"] if e.get("name") == "Coin"]
    assert not [r for r in arena.records("slot2") if "Coin" in json.dumps(r)]
    assert gs.get_counter("gold") == 123
