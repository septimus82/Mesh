"""E38: a structure with a ``move`` (and ``engine.hd2d.movers.move_structure``) moves, and its floors and walls move with
its picture, every frame: the way a gate opens is where its lower edge clears it. Parser and messages, the collision world
equal to one built at the pose, only the moving structure rebuilt, who is in the way, one started and finished for each
movement, the first frame, the keys that read the layout. Headless: the real World and the real tick function, with the
renderer's part (``on_pose``) recorded; the picture is in tests/test_hd2d_movers_gpu.py."""

from __future__ import annotations

import dataclasses
import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine.hd2d import world as world_module
from engine.hd2d.glb import Collider, Model
from engine.hd2d.movers import advance_structures, move_structure
from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d
from engine.hd2d.world import World, build_world

pytestmark = pytest.mark.fast

DT = 1 / 30
P = PIXELS_PER_METRE


def _deck(kind: str, lo: tuple[float, float], hi: tuple[float, float], z: float) -> Collider:
    a, b, c, d = (lo[0], lo[1], z), (hi[0], lo[1], z), (hi[0], hi[1], z), (lo[0], hi[1], z)
    return Collider("deck", kind, [(a, b, c), (a, c, d)], (lo[0], lo[1], z), (hi[0], hi[1], z))


# Three small models made here (no file): a gate (a wall 4 m wide, 0.2 m thick, 3 m high), an open deck (a lift or a cart: a
# floor with nothing under it) and a block (a solid platform).
MODELS = {
    "gate.glb": Model(Path("gate.glb"), [], [Collider("wall", "wall", [], (-2.0, -0.1, 0.0), (2.0, 0.1, 3.0))]),
    "deck.glb": Model(Path("deck.glb"), [], [_deck("floor", (-2.0, -2.0), (2.0, 2.0), 0.5)]),
    "block.glb": Model(Path("block.glb"), [], [_deck("solid", (-1.0, -1.0), (1.0, 1.0), 1.0)]),
}
GATE_AT = (12.0, 8.0)  # m: where the gate is placed


def _structure(sid: str, x_m: float, y_m: float, move: object = None, model: str = "gate.glb") -> dict[str, Any]:
    out: dict[str, Any] = {"id": sid, "model": model, "x": x_m * P, "y": y_m * P}
    if move is not None:
        out["move"] = move
    return out


def _gate(**changes: Any) -> dict[str, Any]:
    """A gate: up 3 m over a second while ``gate_up`` is set."""
    move = {"to": {"up": 3.0}, "seconds": 1.0, "when": {"require_flags": ["gate_up"]}, **changes}
    return _structure("gate", *GATE_AT, move)


class Walker(SimpleNamespace):
    left = property(lambda s: s.center_x - s.width / 2)
    right = property(lambda s: s.center_x + s.width / 2)
    bottom = property(lambda s: s.center_y - s.height / 2)
    top = property(lambda s: s.center_y + s.height / 2)


class Health:
    """What the engine's ``alive`` looks for (by type name)."""

    def __init__(self, dead: bool) -> None:
        self._dead, self.hp = dead, 0.0 if dead else 5.0


def walker(x_m: float, y_m: float, *, player: bool = False, name: str = "w") -> Walker:
    """A 32 x 48 px character with its feet at (x, y) m, on the ground."""
    return Walker(center_x=x_m * P, center_y=y_m * P + 18, width=32.0, height=48.0, scale_x=1.0, visible=True,
                  sprite_lists=[object()], mesh_name=name, mesh_id=name, mesh_tag="player" if player else "enemy",
                  mesh_behaviours=["Patrol"], mesh_behaviours_runtime=[], mesh_hd2d_floor="ground",
                  mesh_entity_data={"elevation": 0.0, "components": {"collider": {"kind": "box", "auto": True}}})


class Room:
    """A room's World, flags and tick function; the events it sent and the poses its picture was told."""

    def __init__(self, structures: list[dict[str, Any]], *sprites: Any, flags: dict[str, bool] | None = None) -> None:
        self.settings = parse_hd2d({"structures": structures, "ground": {"from": [0, 0], "to": [2048, 1024]}})
        world, _models, _aside = build_world(self.settings, None, Path, models=dict(MODELS))
        assert world is not None
        self.events: list[Any] = []
        self.shown: list[tuple[str, Any]] = []
        self.world, self.flags = world, {} if flags is None else flags
        world.tended, world.on_pose = True, lambda sid, off: self.shown.append((sid, off))
        self.sprites = list(sprites)
        self.window = SimpleNamespace(hd2d_world=world, studio=None, emit_event=self.events.append,
                                      cutscene_controller=SimpleNamespace(is_running=False),
                                      get_flag=lambda n, d=False: self.flags.get(n, d),
                                      scene_controller=SimpleNamespace(all_sprites=self.sprites, solid_sprites=[],
                                                          find_entity=lambda n: next((s for s in self.sprites if s.mesh_name == n), None)))

    def tick(self, frames: int = 1, dt: float = DT) -> None:
        for _ in range(frames):
            advance_structures(self.window, dt, self.window.get_flag)

    def told(self) -> list[str]:
        return [f"{e.type}:{e.payload['id']}" for e in self.events]

    def up(self, sid: str = "gate") -> float:
        return float(self.world.pose.get(sid, (0.0, 0.0, 0.0))[2])


def _walk_north(room: Room, who: Walker, metres: float = 2.0, frames: int = 20) -> float:
    """Walk ``who`` towards smaller y by ``metres`` in small steps; how far (m) it got."""
    y0 = who.center_y
    for _ in range(frames):
        room.world.move(who, (0.0, -metres * P / frames), [])
    return float(y0 - who.center_y) / P


# ------------------------------------------------------------------------------------------------------------ the file
def test_a_move_parses_and_every_wrong_value_is_refused_by_name_in_metres() -> None:
    [st] = parse_hd2d({"structures": [_gate()]}).structures
    assert st.move is not None and st.move.to == (0.0, 0.0, 3.0) and st.move.seconds == 1.0
    assert st.move.when == (("gate_up",), ())
    [bare] = parse_hd2d({"structures": [_structure("a", 1, 1, {"to": {"x": 2}})]}).structures
    assert bare.move is not None and bare.move.when is None  # (no condition: only the game's call moves it)
    [none] = parse_hd2d({"structures": [_structure("a", 1, 1, {})]}).structures
    assert none.move is None
    bad = [("up", {"to": {"up": "3"}}), ("up", {"to": {"up": float("nan")}}), ("up", {"to": {"up": 2000}}),
           ("seconds", {"to": {}, "seconds": -1}), ("seconds", {"to": {}, "seconds": 61}),
           ("seconds", {"to": {}, "seconds": float("inf")}), ("move.to", {"to": [1, 2, 3]}), ("move.to", {"seconds": 1}),
           ("move.to", {"to": {"turn": 5}}), ("move", {"to": {}, "turn": 90}), ("move", 5),
           ("move.when", {"to": {}, "when": ["a"]}), ("move.when.require_flags", {"to": {}, "when": {"require_flags": 1}})]
    for part, move in bad:
        for lenient in (False, True):
            with pytest.raises(Hd2dSettingsError, match=r"structures\[0\]\.move") as raised:
                parse_hd2d({"structures": [_structure("a", 1, 1, move)]}, lenient=lenient)
            assert part in str(raised.value), (move, str(raised.value))
    with pytest.raises(Hd2dSettingsError, match="metres"):
        parse_hd2d({"structures": [_structure("a", 1, 1, {"to": {"up": 2000}})]})


# ------------------------------------------------------------------------------------------------------------ the way
def test_a_gate_opens_the_way_where_its_lower_edge_clears_it_and_closes_it_again() -> None:
    hero = walker(GATE_AT[0], GATE_AT[1] + 1.0, player=True)
    room = Room([_gate()], hero)
    room.tick()
    assert _walk_north(room, hero) < 0.7, "closed: the wall stops the walk"
    room.flags["gate_up"] = True
    opened = None
    for frame in range(40):
        room.tick()
        hero.center_y = (GATE_AT[1] + 1.0) * P + 18
        if _walk_north(room, hero) > 1.5 and opened is None:
            opened = frame
    assert opened is not None and 8 < opened < 20, "open when its lower edge is past the head, not before"
    assert room.up() == 3.0
    hero.center_y = (GATE_AT[1] + 1.0) * P + 18
    room.flags["gate_up"] = False
    room.tick(45)
    assert room.up() == 0.0 and _walk_north(room, hero) < 0.7, "and shut again"


def test_the_collision_world_is_the_one_built_at_the_pose_after_any_moves() -> None:
    """(the main test) After any sequence of poses, with hiding and showing in between, the floors, walls, index and digest
    equal a world built from scratch with the structures placed there."""
    rng = random.Random(38)
    models = ("gate.glb", "deck.glb", "block.glb")
    room = Room([_structure(f"s{i}", 5.0 + 6 * i, 8.0 + 3 * (i % 2), model=models[i % 3]) for i in range(6)])
    for _ in range(80):
        sid = f"s{rng.randrange(6)}"
        if rng.random() < 0.2:
            room.world.set_hidden(frozenset(f"s{rng.randrange(6)}" for _ in range(rng.randrange(3))))
        room.world.set_pose(sid, (rng.uniform(-4, 4), rng.uniform(-4, 4), rng.uniform(-2, 5)))
    room.world.settle()
    placed = tuple(dataclasses.replace(
        st, x=st.x + room.world.pose.get(st.id, (0, 0, 0))[0] * P, y=st.y + room.world.pose.get(st.id, (0, 0, 0))[1] * P,
        elevation=st.elevation + room.world.pose.get(st.id, (0, 0, 0))[2] * P) for st in room.settings.structures)
    fresh, _m, _a = build_world(dataclasses.replace(room.settings, structures=placed), None, Path, models=dict(MODELS))
    assert fresh is not None
    fresh.set_hidden(room.world.hidden)

    def key(c: tuple[float, ...]) -> tuple[int, ...]:
        return tuple(round(v * 1e4) for v in c)

    def faces(w: World) -> list[Any]:
        return sorted((s.floor, s.solid, tuple(key(c) for c in s.corners)) for s in w.surfaces)

    def walls(w: World) -> list[Any]:
        return sorted((x.name, key(x.lo), key(x.hi)) for x in w.walls)

    assert faces(room.world) == faces(fresh) and walls(room.world) == walls(fresh)
    assert room.world.collision_digest() == fresh.collision_digest()
    for _ in range(400):  # (the index answers the same, from where nothing was and where something is)
        x, y = rng.uniform(0, 64), rng.uniform(0, 32)
        got = sorted((round(h, 4), s.floor) for h, s in room.world.heights_at(x, y))
        assert got == sorted((round(h, 4), s.floor) for h, s in fresh.heights_at(x, y)), (x, y)
    assert room.world.bounds == fresh.bounds


def test_each_frame_only_the_moving_structure_is_made_again(monkeypatch: pytest.MonkeyPatch) -> None:
    room = Room([_structure(f"s{i}", 3.0 + 3 * i, 8.0, {"to": {"up": 4.0}, "seconds": 2.0,
                                                        "when": {"require_flags": [f"f{i}"]}}, model="deck.glb")
                 for i in range(12)])
    room.tick()
    made = {"n": 0}

    def counting(real: Any) -> Any:
        def count(*args: Any, **kwargs: Any) -> Any:
            made["n"] += 1
            return real(*args, **kwargs)
        return count

    monkeypatch.setattr(world_module, "_surface", counting(world_module._surface))
    monkeypatch.setattr(world_module, "_wall", counting(world_module._wall))
    room.tick(5)
    assert made["n"] == 0, "nothing moves: nothing is made"
    room.flags["f0"] = True
    room.tick(1)
    one = made["n"]
    assert one == 2, "a deck's two triangles"
    made["n"] = 0
    room.tick(4)
    assert made["n"] == 4 * one, "its own, every frame, and no other structure's"
    room.flags["f7"] = True
    made["n"] = 0
    room.tick(5)
    assert made["n"] == 10 * one, "two moving: two structures' worth"


# ------------------------------------------------------------------------------------------------------------ in the way
def test_a_gate_coming_down_waits_for_whoever_stands_in_it_and_finishes_late() -> None:
    hero = walker(*GATE_AT, player=True)
    room = Room([_gate()], hero, flags={"gate_up": True})
    room.tick()
    assert room.up() == 3.0 and room.told() == [], "loaded open: there, no events"
    room.flags["gate_up"] = False
    room.tick(120)
    assert 1.4 < room.up() < 1.7, "it holds above the head"
    assert room.told() == ["structure_move_started:gate", "structure_move_held:gate"], "and says so once, not every frame"
    assert room.events[1].payload["who"] == ["w"]
    hero.center_y += 3 * P  # (steps out)
    room.tick(60)
    assert room.up() == 0.0
    assert room.told() == ["structure_move_started:gate", "structure_move_held:gate", "structure_move_finished:gate"]
    assert room.events[-1].payload["at"] == "home"


def test_the_dead_the_hidden_and_those_already_stuck_are_not_waited_for() -> None:
    dead, gone, stuck = walker(*GATE_AT, name="dead"), walker(GATE_AT[0] + 1.0, GATE_AT[1], name="gone"), walker(
        GATE_AT[0] - 1.0, GATE_AT[1], name="stuck")
    dead.mesh_behaviours_runtime, gone.visible = [Health(dead=True)], False
    room = Room([_gate()], dead, gone, flags={"gate_up": True})
    room.tick()
    room.flags["gate_up"] = False
    room.tick(60)
    assert room.up() == 0.0 and room.told() == ["structure_move_started:gate", "structure_move_finished:gate"]
    # (in the wall's place when it was put there: it could not stand even before, and is left to the room to put down)
    room.sprites.append(stuck)
    room.world.set_pose("gate", (0.0, 0.0, 1.0))
    room.world.settle()
    assert not room.world.stands(stuck)
    room.events.clear()
    room.tick(60)
    assert room.up() == 0.0 and room.told() == ["structure_move_started:gate", "structure_move_finished:gate"]


# ------------------------------------------------------------------------------------------------------------ movements
def test_a_reversal_in_the_middle_goes_on_from_where_it_is_with_one_pair_of_events() -> None:
    room = Room([_gate()])
    room.tick()
    room.flags["gate_up"] = True
    room.tick(15)
    half = room.up()
    assert 1.0 < half < 2.0
    room.flags["gate_up"] = False
    room.tick(1)
    assert room.up() < half
    room.tick(40)
    assert room.up() == 0.0 and room.told() == ["structure_move_started:gate", "structure_move_finished:gate"]
    assert room.events[1].payload["at"] == "home"


def test_a_condition_that_flickers_every_frame_ends_at_what_it_last_said() -> None:
    room = Room([_gate()])
    room.tick()
    for frame in range(90):
        room.flags["gate_up"] = bool(frame % 2)
        room.tick()
    assert 0.0 <= room.up() < 0.5, "it hovers: it never gets anywhere"
    assert room.told() == ["structure_move_started:gate"]
    room.flags["gate_up"] = True
    room.tick(60)
    assert room.up() == 3.0 and room.told() == ["structure_move_started:gate", "structure_move_finished:gate"]


def test_a_call_moves_a_structure_and_a_call_during_a_hold_takes_it_elsewhere() -> None:
    hero = walker(*GATE_AT, player=True)
    room = Room([_gate()], hero, flags={"gate_up": True})
    room.tick()
    room.flags["gate_up"] = False
    room.tick(120)
    assert 1.4 < room.up() < 1.7, "held over the hero"
    move_structure(room.window, "gate", x=9.0, y=0.0, up=3.0, seconds=0.5)  # (away from the hero, and up)
    room.tick(60)
    assert room.world.pose["gate"] == (9.0, 0.0, 3.0)
    assert room.told() == ["structure_move_started:gate", "structure_move_held:gate", "structure_move_finished:gate"]
    assert room.events[-1].payload["at"] == "place"
    move_structure(room.window, "gate")  # (back to what the flags say: closed)
    hero.center_y += 20 * P
    room.tick(120)
    assert room.world.pose["gate"] == (0.0, 0.0, 0.0)


def test_a_call_that_is_wrong_says_so_in_metres_and_a_room_without_floors_does_nothing() -> None:
    room = Room([_gate()])
    wrong: list[dict[str, Any]] = [{"structure_id": "nope"}, {"x": float("nan")}, {"up": 5000.0}, {"up": "1"},
                                   {"seconds": -1.0}, {"seconds": 61.0}]
    for bad in wrong:
        with pytest.raises(ValueError, match="move_structure"):
            move_structure(room.window, **{"structure_id": "gate", **bad})
    with pytest.raises(ValueError, match="metres"):
        move_structure(room.window, "gate", up=5000.0)
    assert room.world.pose == {}
    move_structure(SimpleNamespace(hd2d_world=None), "anything", up=1.0)


def test_two_structures_move_through_each_other_each_to_its_own_end() -> None:
    room = Room([_structure("a", 12.0, 8.0, {"to": {"x": 6}, "seconds": 1.0, "when": {"require_flags": ["go"]}}),
                 _structure("b", 18.0, 8.0, {"to": {"x": -6}, "seconds": 1.0, "when": {"require_flags": ["go"]}})])
    room.tick()
    room.flags["go"] = True
    room.tick(60)
    assert room.world.pose == {"a": (6.0, 0.0, 0.0), "b": (-6.0, 0.0, 0.0)}
    assert sorted(room.told()) == ["structure_move_finished:a", "structure_move_finished:b", "structure_move_started:a",
                                   "structure_move_started:b"]


def test_a_call_with_no_seconds_moves_at_the_next_frame_and_tells_both() -> None:
    room = Room([_structure("a", 12.0, 8.0)])
    move_structure(room.window, "a", up=2.0)
    room.tick(2)
    assert room.world.pose["a"] == (0.0, 0.0, 2.0) and room.told() == ["structure_move_started:a", "structure_move_finished:a"]


def test_a_goal_that_is_where_it_already_is_still_ends_with_its_one_finished() -> None:
    room = Room([_gate()])
    room.tick()
    room.flags["gate_up"] = True
    room.tick(5)
    up = room.up()
    assert 0.0 < up < 3.0
    move_structure(room.window, "gate", up=up, seconds=0.0)  # (the goal is where it is)
    room.tick(3)
    assert room.told() == ["structure_move_started:gate", "structure_move_finished:gate"]


# ------------------------------------------------------------------------------------------------------------ entering
def test_a_room_entered_with_its_flags_set_starts_there_with_no_movement_and_no_events() -> None:
    room = Room([_gate()], flags={"gate_up": True})
    before = room.world.layout
    room.tick()
    assert room.world.layout > before, "what keeps a picture of the floors is told (the routes' grid, the minimap)"
    assert room.world.pose["gate"] == (0.0, 0.0, 3.0) and room.events == []
    assert room.shown == [("gate", (0.0, 0.0, 3.0))], "drawn there at once"
    layout = room.world.layout
    room.tick(10)
    assert room.events == [] and room.world.layout == layout and len(room.shown) == 1, "and nothing moves afterwards"


def test_a_character_saved_where_the_gate_now_is_is_not_waited_for_in_the_first_frame() -> None:
    saved = walker(*GATE_AT, name="saved")
    room = Room([_gate()], saved, flags={"gate_up": True})
    room.tick()
    assert room.world.pose["gate"] == (0.0, 0.0, 3.0) and room.world.stands(saved)
    saved2 = walker(*GATE_AT, name="saved2")
    room = Room([_gate()], saved2, flags={"gate_up": False})
    room.tick(10)
    assert room.events == [] and room.up() == 0.0 and room.world.stands(saved2), "put out of it in the first frame"


# ------------------------------------------------------------------------------------------------------------ the keys
def test_what_keeps_a_picture_of_the_floors_changes_when_a_structure_arrives_not_while_it_goes() -> None:
    from engine.behaviours.way_home import _sig

    room = Room([_gate()])
    room.tick()
    before, nav, layout = _sig(room.window), room.world._nav_grid(), room.world.layout
    room.flags["gate_up"] = True
    room.tick(10)
    assert _sig(room.window) == before and room.world.layout == layout, "a search is not thrown away each frame it goes"
    assert room.world._nav is nav
    room.tick(40)
    assert room.up() == 3.0 and _sig(room.window) != before and room.world.layout == layout + 1
    assert room.world._nav is None, "the routes' grid is made again when asked"
    room.world.set_hidden(frozenset({"gate"}))
    assert room.world.layout == layout + 2


def test_a_lift_never_starts_under_somebody_and_goes_when_they_step_off() -> None:
    rider = walker(20.0, 8.0, player=True)
    rider.mesh_entity_data["elevation"] = 0.5 * P  # (stands on the deck, 0.5 m up)
    room = Room([_structure("lift", 20.0, 8.0, {"to": {"up": 3.0}, "seconds": 1.0, "when": {"require_flags": ["up"]}},
                            model="deck.glb")], rider)
    room.tick()
    assert room.world.stands(rider)
    room.flags["up"] = True
    room.tick(60)
    assert 0.0 < room.up("lift") <= room.world.step + 0.05 and room.world.stands(rider), "no further than a step: it holds"
    assert rider.mesh_entity_data["elevation"] == 0.5 * P, "and nobody is carried"
    assert room.told() == ["structure_move_started:lift", "structure_move_held:lift"]
    rider.center_x += 6 * P
    room.tick(60)
    assert room.up("lift") == 3.0 and room.told()[-1] == "structure_move_finished:lift"


def test_the_minimap_is_baked_again_when_a_structure_arrives_not_while_it_goes(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui_overlays import minimap

    room = Room([_gate()])
    room.tick()
    window = SimpleNamespace(scene_controller=room.window.scene_controller, hd2d_world=room.world, world_controller=None,
                             get_flag=room.window.get_flag)
    baked: list[int] = []
    monkeypatch.setattr(minimap.MinimapOverlay, "_on", lambda self: True)
    monkeypatch.setattr(minimap.MinimapOverlay, "_track", lambda self, subscribe=False: None)

    def bake(world: Any) -> str:
        baked.append(1)
        return "bake"

    monkeypatch.setattr(minimap.model, "bake_hd2d", bake)
    overlay = minimap.MinimapOverlay(window)
    overlay.update(DT)
    overlay.update(DT)
    assert len(baked) == 1
    room.flags["gate_up"] = True
    for _ in range(10):
        room.tick()
        overlay.update(DT)
    assert len(baked) == 1, "not each frame it goes"
    room.tick(40)
    overlay.update(DT)
    assert len(baked) == 2, "again when it is there"


def test_the_sound_occlusion_walls_are_a_new_list_when_a_structure_moves() -> None:
    room = Room([_gate()])
    walls = room.world.walls
    room.world.set_pose("gate", (0.0, 0.0, 1.0))
    assert room.world.walls is not walls and room.world.walls != walls, "the key (world, walls) sees it"


def test_the_renderer_part_is_told_where_each_frame_goes() -> None:
    room = Room([_gate()])
    room.tick()
    room.flags["gate_up"] = True
    room.tick(45)
    ups = [off[2] for sid, off in room.shown if sid == "gate"]
    assert ups == sorted(ups) and ups[-1] == 3.0 and 25 <= len(ups) <= 31, ups


def test_a_structure_that_is_always_under_way_never_throws_a_search_away() -> None:
    from engine.behaviours.way_home import _sig

    room = Room([_structure("cart", 20.0, 8.0, model="deck.glb")])
    seen = set()
    for frame in range(90):
        move_structure(room.window, "cart", x=(frame % 2) * 5.0, seconds=60.0)  # (called again and again)
        room.tick()
        seen.add(_sig(room.window))
    assert len(seen) == 1 and room.world.pose["cart"] != (0.0, 0.0, 0.0)


def test_a_shared_room_refuses_a_structure_with_a_move() -> None:
    """The server world never moves it, so a client moving it by its own flags would differ: refused at load."""
    from mesh_net.scene_room import Unsupported, refuse_unsupported

    refuse_unsupported({"entities": [], "settings": {"hd2d": {"structures": [_structure("a", 1, 1)]}}})
    refuse_unsupported({"entities": [], "settings": {"hd2d": {"structures": [_structure("a", 1, 1, {})]}}})
    with pytest.raises(Unsupported, match="structure 'gate' moves"):
        refuse_unsupported({"entities": [], "settings": {"hd2d": {"structures": [_gate()]}}})


# ------------------------------------------------------------------------------------------------------------ review r1
def _holding(room: Room) -> None:
    """Open the gate, then ask it to close with whoever is in ``room.sprites`` near it: it must wait where it is."""
    room.tick()
    room.flags["gate_up"] = False
    room.tick(120)


def test_a_guard_that_never_took_a_step_holds_a_gate_by_its_feet_and_so_does_a_tall_body() -> None:
    for tall in (None, 129.0, 170.0):  # (a body 129 or 170 px high: its middle is far above its feet)
        guard = walker(*GATE_AT, name="guard")
        del guard.mesh_hd2d_floor  # (it has not taken a step: the room has not marked it)
        if tall is not None:
            guard.height, guard.center_y = tall, GATE_AT[1] * P + tall / 2 - 12
        room = Room([_gate()], guard, flags={"gate_up": True})
        _holding(room)
        assert 1.4 < room.up() < 1.7 and room.world.stands(guard), f"held by its feet (height {tall})"


@pytest.mark.parametrize("behaviour", ["CoinPickup", "PickupCollectible", "RewardChest"])
def test_a_coin_a_drop_or_a_chest_does_not_hold_a_gate(behaviour: str) -> None:
    coin = walker(*GATE_AT, name="coin")
    coin.mesh_behaviours = [behaviour]  # (it carries a floor mark, but it walks nowhere)
    room = Room([_gate()], coin, flags={"gate_up": True})
    _holding(room)
    assert room.up() == 0.0 and room.told() == ["structure_move_started:gate", "structure_move_finished:gate"]


def test_a_villager_moved_by_a_sequence_or_the_game_holds_a_gate_with_one_of_each_kind_near() -> None:
    villager = walker(*GATE_AT, name="villager")
    villager.mesh_behaviours = ["Dialogue"]  # (no walking behaviour: a sequence or a schedule stood it on a floor)
    coin = walker(GATE_AT[0] + 1.0, GATE_AT[1], name="coin")
    coin.mesh_behaviours = ["CoinPickup"]
    room = Room([_gate()], villager, coin, flags={"gate_up": True})
    _holding(room)
    assert 1.4 < room.up() < 1.7 and room.world.stands(villager) and room.events[-1].payload["who"] == ["villager"]
    villager.center_y += 3 * P  # (walks out)
    room.tick(60)
    assert room.up() == 0.0


def test_when_a_movement_ends_whoever_cannot_stand_there_is_put_on_a_free_spot_the_player_too() -> None:
    hero = walker(*GATE_AT, player=True)
    room = Room([_gate()], hero)
    room.world.set_pose("gate", (0.0, 0.0, 1.0))
    room.world.settle()
    assert not room.world.stands(hero)  # (it was put in the gate's place: nothing waits for what is stuck)
    move_structure(room.window, "gate", up=0.0, seconds=0.5)
    room.tick(30)
    assert room.up() == 0.0 and room.told()[-1] == "structure_move_finished:gate"
    assert room.world.stands(hero), "nobody stays in a wall for good"


def test_a_held_gate_says_so_once_with_who_stands_there_and_a_frame_of_no_length_does_nothing() -> None:
    hero = walker(*GATE_AT, player=True, name="hero")
    room = Room([_gate()], hero, flags={"gate_up": True})
    _holding(room)
    held = [e for e in room.events if e.type == "structure_move_held"]
    assert len(held) == 1 and held[0].payload == {"id": "gate", "who": ["hero"]}
    before = (room.up(), len(room.events))
    room.tick(5, dt=0.0)
    assert (room.up(), len(room.events)) == before
    room.tick(5, dt=-1.0)
    assert (room.up(), len(room.events)) == before


def test_no_seconds_in_the_file_goes_there_at_once_and_never_makes_nothing_of_the_structure() -> None:
    room = Room([_gate(seconds=0)], flags={"gate_up": True})
    room.tick()
    room.flags["gate_up"] = False
    room.tick()
    room.tick()
    assert room.up() == 0.0 and room.told()[-1] == "structure_move_finished:gate"
    room.tick(3, dt=0.0)  # (the engine makes frames of no length itself)
    room.flags["gate_up"] = True
    room.tick(3)
    assert room.up() == 3.0


def test_a_call_is_taken_back_only_by_the_structures_own_flags_when_they_change() -> None:
    room = Room([_gate(), _structure("other", 30, 8, {"to": {"up": 2.0}, "when": {"require_flags": ["other_up"]}})])
    room.tick()
    move_structure(room.window, "gate", up=3.0)
    room.tick(5)
    assert room.up() == 3.0
    room.flags["other_up"] = True  # (not the gate's flag: the gate stays where the call put it)
    room.tick(60)
    assert room.up() == 3.0 and room.up("other") == 2.0
    room.flags["gate_up"] = True
    room.tick(2)
    room.flags["gate_up"] = False  # (its own flag changed: now it is taken back)
    room.tick(60)
    assert room.up() == 0.0


def test_a_call_to_stay_at_home_before_the_first_frame_stands_and_a_call_in_a_handler_is_allowed() -> None:
    room = Room([_gate(), _structure("plain", 30, 8)], flags={"gate_up": True})
    move_structure(room.window, "gate", up=0.0)
    room.tick(3)
    assert room.up() == 0.0

    def handler(event: Any) -> None:
        room.events.append(event)
        move_structure(room.window, "plain", up=1.0)

    room.window.emit_event = handler
    move_structure(room.window, "gate", up=1.0)  # (its events call for a structure with no move of its own: no dictionary error)
    room.tick(3)
    room.tick(3)
    assert room.up("plain") == 1.0


def test_a_call_with_a_bool_or_a_number_too_big_to_compare_is_refused_as_a_value_error() -> None:
    room = Room([_gate()])
    for kw in ({"up": True}, {"x": 10**400}, {"up": -(10**400)}, {"seconds": True}, {"seconds": 10**400}):
        with pytest.raises(ValueError, match="metres|seconds"):
            move_structure(room.window, "gate", **{"up": 1.0, **kw})


def test_a_handler_that_leaves_the_room_stops_the_old_rooms_loop() -> None:
    room = Room([_gate(), _structure("b", 30, 8, {"to": {"up": 1.0}, "when": {"require_flags": ["gate_up"]}})],
                flags={"gate_up": False})
    seen: list[str] = []

    def leave(event: Any) -> None:
        seen.append(event.payload["id"])
        room.window.hd2d_world = None  # (load_scene: a new room's world, or none)

    room.window.emit_event = leave
    room.tick()
    room.flags["gate_up"] = True
    room.tick()
    assert seen == ["gate"], "the second structure's loop did not go on in a room that was left"


def test_a_cutscene_that_holds_people_in_the_gateway_holds_the_gate_and_it_shuts_when_they_are_led_out() -> None:
    from engine.cutscene_controller import CutsceneController

    hero = walker(GATE_AT[0] + 5.0, GATE_AT[1], player=True, name="hero")
    room = Room([_gate()], hero, flags={"gate_up": True})
    room.tick()
    scenes = CutsceneController(room.window)
    room.window.cutscene_controller = scenes
    gx, gy = GATE_AT[0] * P, GATE_AT[1] * P + 18
    out_x, out_y = (GATE_AT[0] + 5.0) * P, GATE_AT[1] * P + 18
    scenes.register_cutscenes([{"id": "stand", "steps": [
        {"type": "move_entity", "entity": "hero", "x": gx, "y": gy, "duration": 0.0}, {"type": "wait", "duration": 2.0},
        {"type": "move_entity", "entity": "hero", "x": out_x, "y": out_y, "duration": 0.0}, {"type": "wait", "duration": 1.0}]}])
    assert scenes.play_cutscene("stand")
    room.flags["gate_up"] = False  # (the gate is told to shut as the cutscene stands them in its gateway)
    waited = 0.0
    while scenes.is_running and waited < 20.0:
        scenes.update(DT)
        room.tick()
        waited += DT
        if waited < 1.9:
            assert room.up() > 1.0, "held while they stand in it: not shut over their head"
    assert not scenes.is_running and waited < 20.0
    room.tick(60)
    assert room.up() == 0.0 and room.world.stands(hero)
    assert room.told() == ["structure_move_started:gate", "structure_move_held:gate", "structure_move_finished:gate"]


@pytest.mark.parametrize("cutscene", [True, False])
def test_a_player_a_cutscene_holds_in_the_air_is_not_dropped_when_a_structure_nearby_arrives(cutscene: bool) -> None:
    from engine.hd2d.world import elevation_of

    hero = walker(GATE_AT[0] + 3.0, GATE_AT[1], player=True, name="hero")
    hero.mesh_entity_data["elevation"] = 2.0 * P
    room = Room([_gate()], hero, flags={"gate_up": True})
    room.window.cutscene_controller = SimpleNamespace(is_running=cutscene)
    room.tick()
    room.flags["gate_up"] = False
    room.tick(60)
    assert room.up() == 0.0 and room.told()[-1] == "structure_move_finished:gate"
    assert (elevation_of(hero) == 2.0) == cutscene, "held while the cutscene runs; put down as usual otherwise"


@pytest.mark.parametrize("entered", [False, True], ids=["after_a_movement", "first_frame_of_a_loaded_save"])
@pytest.mark.parametrize("offset", [-0.2, -0.05, 0.0, 0.05, 0.2])
def test_whoever_is_put_out_of_a_gate_comes_out_on_the_side_they_were_on(offset: float, entered: bool) -> None:
    hero = walker(GATE_AT[0], GATE_AT[1] + offset, player=True, name="hero")
    if entered:  # (a save made while the gate waits for you: it loads shut over you)
        room = Room([_gate()], hero, flags={"gate_up": False})
        room.tick()
    else:
        room = Room([_gate()], hero, flags={"gate_up": True})
        room.tick()
        room.world.set_pose("gate", (0.0, 0.0, 1.0))  # (somebody the gate cannot wait for: in it already)
        room.world.settle()
        move_structure(room.window, "gate", up=0.0, seconds=0.5)
        room.tick(30)
    assert room.up() == 0.0 and room.world.stands(hero)
    side = (hero.center_y - 18) / P - GATE_AT[1]
    assert abs(side) < 1.0, "a step out of the wall, not across the room"
    if offset != 0.0:
        assert (side > 0) == (offset > 0), f"on the side they were on ({side:+.2f} m from {offset:+.2f} m)"


@pytest.mark.parametrize("behaviour", ["Dialogue", "DialogueRunner", "NpcSchedule", "QuestGiver", "SequencePlayer", "Vendor"])
def test_a_villager_who_only_stands_holds_a_gate_and_a_sign_does_not(behaviour: str) -> None:
    villager = walker(*GATE_AT, name="villager")
    villager.mesh_behaviours = [behaviour]
    del villager.mesh_hd2d_floor  # (never moved: the room has not marked it)
    sign = walker(GATE_AT[0] + 1.0, GATE_AT[1], name="sign")
    sign.mesh_behaviours = ["Interactable"]
    del sign.mesh_hd2d_floor
    room = Room([_gate()], villager, sign, flags={"gate_up": True})
    _holding(room)
    assert 1.4 < room.up() < 1.7 and room.events[-1].payload["who"] == ["villager"]


def _shut_on(who: Walker, how: str) -> Room:
    """A room where a gate comes down on ``who`` (put in it by a script) while a cutscene runs."""
    who.mesh_hd2d_floor = "ground"
    room = Room([_gate()], who, flags={"gate_up": how == "afterwards"})
    room.window.cutscene_controller.is_running = True
    room.tick()
    if how == "afterwards":
        room.world.set_pose("gate", (0.0, 0.0, 1.0))  # (a script put them in it: nothing could wait for them)
        room.world.settle()
        move_structure(room.window, "gate", up=0.0, seconds=0.5)
        room.tick(30)
    assert room.up() == 0.0 and not room.world.stands(who), "left in the wall while the cutscene runs"
    return room


@pytest.mark.parametrize("how", ["afterwards", "entered_during_a_cutscene"])
@pytest.mark.parametrize("kind", ["player_without_a_mark", "villager", "walker_back_where_it_stood"])
def test_whoever_a_cutscene_left_in_a_gate_is_put_out_once_it_is_over(kind: str, how: str) -> None:
    who = walker(*GATE_AT, player=kind == "player_without_a_mark", name="who")
    if kind == "villager":
        who.mesh_behaviours = ["Dialogue"]
    room = _shut_on(who, how)
    room.tick(5)
    assert not room.world.stands(who), "still while the cutscene runs"
    room.window.cutscene_controller.is_running = False
    room.tick(2)
    assert room.world.stands(who), "put out when it is over"
