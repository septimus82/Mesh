"""#802: a structure in ``settings.hd2d.structures`` with ``show_when`` ({require_flags, forbid_flags}, as an entity's
ConditionalActivator) is drawn and collided with only while the flags allow. Parser, collision, the per-frame refresh."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.hd2d.glb import load_glb
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.runtime import refresh_structures
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d
from engine.hd2d.world import build_world

pytestmark = pytest.mark.integration  # (reads the starter kit's models)

COTTAGE = Path(__file__).resolve().parents[1] / "assets" / "hd2d_starter" / "models" / "cottage.glb"
MODEL = "assets/hd2d_starter/models/cottage.glb"
AT = (384.0, 256.0)


def _hd2d(show_when: object = None, strict: bool = True) -> dict:
    structure: dict = {"id": "gate", "model": MODEL, "x": AT[0], "y": AT[1]}
    if show_when is not None:
        structure["show_when"] = show_when
    return {"structures": [structure, {"id": "always", "model": MODEL, "x": 1500.0, "y": 256.0}],
            "ground": {"from": [0, 0], "to": [2048, 512]}}


def _flags(**on: bool) -> object:
    return lambda name, default=False: on.get(name, default)


def test_show_when_parses_and_decides_by_the_entities_flag_test() -> None:
    gate, always = parse_hd2d(_hd2d({"require_flags": ["open"], "forbid_flags": ["burned"]})).structures
    assert gate.show_when == (("open",), ("burned",)) and always.show_when == ((), ())
    assert not gate.shown(_flags()) and gate.shown(_flags(open=True)) and not gate.shown(_flags(open=True, burned=True))
    assert always.shown(_flags()) and always.shown(None) and gate.shown(None)  # (no flags to read: as authored)


@pytest.mark.parametrize("bad", ["open", ["open"], {"require": ["open"]}, {"require_flags": "open"},
                                 {"forbid_flags": [3]}, {"require_flags": [""]}])
def test_a_malformed_show_when_is_refused_naming_it(bad: object) -> None:
    for lenient in (False, True):
        with pytest.raises(Hd2dSettingsError, match=r"structures\[0\]\.show_when"):
            parse_hd2d(_hd2d(bad), lenient=lenient)


def _world(show_when: object) -> tuple[Any, Any]:
    settings = parse_hd2d(_hd2d(show_when))
    world, _models, _aside = build_world(settings, None, lambda rel: COTTAGE, models={MODEL: load_glb(COTTAGE)})
    assert world is not None
    return settings, world


def _floors(world: Any, at: tuple[float, float]) -> set[str]:
    return {s.floor.partition("/")[0] for _h, s in world.heights_at(at[0] / PIXELS_PER_METRE, at[1] / PIXELS_PER_METRE)}


def test_a_hidden_structure_has_no_floors_and_no_walls_and_a_shown_one_gets_them_back() -> None:
    _settings, world = _world({"require_flags": ["open"]})
    walls = len(world.walls)
    assert "gate" in _floors(world, AT) and "always" in _floors(world, (1500.0, 256.0))
    world.set_hidden(frozenset({"gate"}))
    assert "gate" not in _floors(world, AT) and "ground" in _floors(world, AT)
    assert "always" in _floors(world, (1500.0, 256.0))
    assert not any(w.name.startswith("gate/") for w in world.walls)
    assert len(world.walls) < walls
    world.set_hidden(frozenset())
    assert "gate" in _floors(world, AT) and len(world.walls) == walls


def test_hiding_and_showing_again_leaves_the_world_as_it_was() -> None:
    """(review P2-1) The flat ground is not a structure's: toggling never adds it again, nor changes the digest."""
    _settings, world = _world({"require_flags": ["open"]})
    surfaces, digest, cells = len(world.surfaces), world.collision_digest(), sum(map(len, world._index.values()))
    hidden = {"gate"}
    for _ in range(2):
        world.set_hidden(frozenset(hidden))
        assert len(world.surfaces) < surfaces
        world.set_hidden(frozenset())
        assert len(world.surfaces) == surfaces and sum(map(len, world._index.values())) == cells
        assert world.collision_digest() == digest


def _gated(settings: Any, flags: dict[str, bool]) -> SimpleNamespace:
    """What refresh_structures asks of a renderer (the real one needs GL), by the real Structure.shown."""
    names = tuple(sorted({n for st in settings.structures for part in st.show_when for n in part}))
    renderer = SimpleNamespace(settings=settings, hidden=frozenset(), rebuilt=0, gate_flags=names, gate_seen=None)
    renderer.gate_snapshot = lambda: tuple(bool(flags.get(n)) for n in names)

    def hidden_now() -> frozenset[str]:
        renderer.gate_seen = renderer.gate_snapshot()
        return frozenset(st.id for st in settings.structures if not st.shown(lambda n, d=False: flags.get(n, d)))

    def set_hidden_ids(ids: frozenset[str]) -> None:
        renderer.hidden, renderer.rebuilt = ids, renderer.rebuilt + 1

    renderer.hidden_now, renderer.set_hidden_ids = hidden_now, set_hidden_ids
    return renderer


def test_the_tick_refresh_follows_the_flags_and_rebuilds_only_on_a_change() -> None:
    settings, world = _world({"require_flags": ["open"]})
    flags: dict[str, bool] = {}
    renderer = _gated(settings, flags)
    window = SimpleNamespace(hd2d_renderer=renderer, hd2d_world=world)
    refresh_structures(window)
    assert renderer.hidden == {"gate"} and "gate" not in _floors(world, AT)
    refresh_structures(window)
    assert renderer.rebuilt == 1  # (nothing changed: nothing rebuilt)
    flags["open"] = True
    refresh_structures(window)
    assert renderer.hidden == frozenset() and "gate" in _floors(world, AT) and renderer.rebuilt == 2


def test_a_room_without_show_when_does_nothing_each_tick() -> None:
    renderer = SimpleNamespace(gate_flags=(), hidden_now=lambda: pytest.fail("asked"), gate_snapshot=lambda: pytest.fail("read"))
    refresh_structures(SimpleNamespace(hd2d_renderer=renderer, hd2d_world=None))


def _character(x: float, y: float) -> SimpleNamespace:
    return SimpleNamespace(center_x=x, center_y=y + 9.0, width=14.0, height=18.0, mesh_tag="player",
                           mesh_entity_data={"elevation": 0.0}, mesh_hd2d_floor="ground")


def test_a_character_where_a_structure_appears_is_put_on_the_nearest_free_spot() -> None:
    """(review P2-4) The cottage comes up over the player: he ends up where he can move, not inside its walls."""
    settings, world = _world({"require_flags": ["open"]})
    flags: dict[str, bool] = {}
    renderer = _gated(settings, flags)
    player = _character(AT[0] + 2.4 * PIXELS_PER_METRE, AT[1])  # (in its east wall)
    window = SimpleNamespace(hd2d_renderer=renderer, hd2d_world=world, scene_controller=SimpleNamespace(all_sprites=[player]))
    refresh_structures(window)  # hidden: he stands in the open where its east wall will be
    start = (player.center_x, player.center_y)
    flags["open"] = True
    refresh_structures(window)  # shown: its floor and walls are where he stands
    from engine.physics_model import entity_aabb

    box = entity_aabb(player)
    half = (box.w / 2 / PIXELS_PER_METRE, box.h / 2 / PIXELS_PER_METRE)
    spot = (box.x / PIXELS_PER_METRE, box.y / PIXELS_PER_METRE)
    assert (player.center_x, player.center_y) != start
    assert world.stand(*spot, player.mesh_entity_data["elevation"] / PIXELS_PER_METRE, *half) is not None
    assert world.reseat(player) is False  # (already free)


def test_a_shared_room_refuses_a_structure_with_show_when() -> None:
    """(review P2-3) The server world hides nothing, so a client would be told its collision differs: refused at load."""
    from mesh_net.scene_room import Unsupported, refuse_unsupported

    refuse_unsupported({"entities": [], "settings": {"hd2d": _hd2d()}})
    refuse_unsupported({"entities": [], "settings": {"hd2d": _hd2d({"require_flags": []})}})  # (no flags: always shown)
    with pytest.raises(Unsupported, match="structure 'gate' depends on game flags"):
        refuse_unsupported({"entities": [], "settings": {"hd2d": _hd2d({"forbid_flags": ["raid"]})}})


def _world_of(model: str, x: float = 384.0, y: float = 256.0) -> Any:
    """A world with one gated structure of a starter model (hidden) on open ground."""
    path = COTTAGE.parent / f"{model}.glb"
    rel = f"assets/hd2d_starter/models/{model}.glb"
    raw = {"structures": [{"id": "gate", "model": rel, "x": x, "y": y, "show_when": {"require_flags": ["on"]}}],
           "ground": {"from": [0, 0], "to": [1024, 768]}}
    world, _m, _a = build_world(parse_hd2d(raw), None, lambda _r: path, models={rel: load_glb(path)})
    assert world is not None
    world.set_hidden(frozenset({"gate"}))
    return world


@pytest.mark.parametrize("model", ["crate", "platform_4m"])
def test_a_solid_topped_structure_appearing_over_a_character_never_puts_it_on_top(model: str) -> None:
    """(review round 2) The nearest spot at any height is the top of what just appeared (1 m, 2 m up: stuck). It is
    put at his own height, the ground, and has room to walk."""
    world = _world_of(model)
    player = _character(384.0, 256.0)
    world.set_hidden(frozenset())
    assert world.reseat(player)
    assert player.mesh_entity_data["elevation"] == 0.0 and player.mesh_hd2d_floor == "ground"
    moved = 0
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        before = (player.center_x, player.center_y)
        for _ in range(40):
            world.move(player, (dx * 2.0, dy * 2.0), [], sweep=_plain_sweep)
        moved = max(moved, abs(player.center_x - before[0]) + abs(player.center_y - before[1]))
        player.center_x, player.center_y = before
    assert moved > 1.0 * PIXELS_PER_METRE  # (room to walk away: over a metre in some direction)


def _plain_sweep(sprite: Any, delta: tuple[float, float], _solids: Any, push_out: bool = True) -> None:
    sprite.center_x += delta[0]
    sprite.center_y += delta[1]


def test_a_character_whose_floor_went_is_settled_on_the_one_under_it() -> None:
    """(review round 2) Standing on the cottage's floor (0.1 m) when it is hidden: the ground is within a step, so it
    stays, but its recorded floor and height are the ground's now, not the hidden structure's."""
    world = _world_of("cottage")
    world.set_hidden(frozenset())
    player = _character(384.0, 256.0)
    player.mesh_entity_data["elevation"] = 0.1 * PIXELS_PER_METRE
    player.mesh_hd2d_floor = "gate/col_floor"
    world.set_hidden(frozenset({"gate"}))
    assert world.reseat(player) is False
    assert player.mesh_hd2d_floor == "ground" and player.mesh_entity_data["elevation"] == 0.0


def test_a_character_whose_floor_goes_drops_to_the_ground_below_not_onto_a_neighbours_floor() -> None:
    """(review round 3) On platform A, 2 m up, with platform B at the same height 5.5 m away: A is hidden, and he falls
    to the ground under him rather than being carried sideways onto B."""
    rel = "assets/hd2d_starter/models/platform_4m.glb"
    path = COTTAGE.parent / "platform_4m.glb"
    raw = {"structures": [{"id": "a", "model": rel, "x": 384.0, "y": 256.0, "show_when": {"require_flags": ["on"]}},
                          {"id": "b", "model": rel, "x": 384.0 + 5.5 * PIXELS_PER_METRE, "y": 256.0}],
           "ground": {"from": [0, 0], "to": [1024, 768]}}
    world, _m, _a = build_world(parse_hd2d(raw), None, lambda _r: path, models={rel: load_glb(path)})
    assert world is not None
    world.set_hidden(frozenset())
    player = _character(384.0, 256.0)
    top = max(h for h, _s in world.heights_at(384.0 / PIXELS_PER_METRE, 256.0 / PIXELS_PER_METRE))
    assert top > 1.0  # (a platform to stand on)
    player.mesh_entity_data["elevation"] = top * PIXELS_PER_METRE
    player.mesh_hd2d_floor = "a/col_platform"
    world.set_hidden(frozenset({"a"}))
    start = (player.center_x, player.center_y)
    assert world.reseat(player)
    assert (player.center_x, player.center_y) == start  # (no sideways move)
    assert player.mesh_entity_data["elevation"] == 0.0 and player.mesh_hd2d_floor == "ground"
