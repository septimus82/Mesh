"""An HD-2D room's standing structures are drawn only where they are in the picture, and into the sun's shadow map in one
draw: the picture and both shadow maps are, byte for byte, those with every batch drawn, one by one, as before (the old way
is kept here, as the oracle; each change alone and both). Round a village with houses that open, structures that come, go
and move, tall and turned ones at the picture's edge, shadows from outside it, and in Mesh Studio's own view. And one
that starts to move is left out of the batches where it is drawn on its own (as if they were baked without it: the oracle),
with nothing baked. Hidden windows only. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import base64
import contextlib
import json
import math
import os
import random
import sys
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
PX = 32.0
KINDS = ("crate", "barrel", "wall_2m", "fence_2m", "lamp_post", "cottage", "bridge_6m", "stairs")


def _structure(sid: str, kind: str, x: float, y: float, **more: Any) -> dict[str, Any]:
    return {"id": sid, "model": f"assets/models/{kind}.glb", "x": x * PX, "y": y * PX, **more}


@contextlib.contextmanager
def _as_before(*, scene: bool, sun: bool) -> Iterator[None]:
    """``scene``: every batch drawn into the picture; ``sun``: each on its own into the sun's shadow map."""
    from engine.hd2d.lighting import Lighting
    from engine.hd2d.renderer import Hd2dRenderer

    render = Lighting.render_shadows
    with pytest.MonkeyPatch.context() as patch:
        if scene:
            patch.setattr(Hd2dRenderer, "_standing_in_view", lambda self, _vp: list(self.static))
        if sun:
            patch.setattr(Lighting, "render_shadows", lambda self, *a, **k: render(self, *a, **{**k, "standing": None}))
        yield


def _depths(texture: Any) -> bytes:
    from pyglet import gl

    data = (gl.GLfloat * (texture.width * texture.height))()
    gl.glActiveTexture(gl.GL_TEXTURE0)
    gl.glBindTexture(gl.GL_TEXTURE_2D, texture.glo)
    gl.glPixelStorei(gl.GL_PACK_ALIGNMENT, 1)
    gl.glGetTexImage(gl.GL_TEXTURE_2D, 0, gl.GL_DEPTH_COMPONENT, gl.GL_FLOAT, data)
    return bytes(data)


def _same(hd: Any, draw: Callable[[], Any]) -> tuple[Any, int]:
    """``draw()``, the same with either change, both and none (the lamps' maps drawn again each time). And how many
    batches were left out of it."""
    def drawn(**before: bool) -> Any:
        with _as_before(**before):
            hd.lighting.invalidate()
            picture = draw()
            return picture, _depths(hd.lighting.sun_map), _depths(hd.lighting.point_map), hd.draw_calls, hd.lighting.shadow_draws

    old, both = drawn(scene=True, sun=True), drawn(scene=False, sun=False)
    for name, one in (("both", both), ("in view", drawn(scene=False, sun=True)), ("one shadow draw", drawn(scene=True, sun=False))):
        assert one[0] == old[0], f"{name}: the picture"
        assert one[1] == old[1], f"{name}: the sun's shadow map"
        assert one[2] == old[2], f"{name}: the lamps' shadow maps"
    assert old[4] - both[4] == max(0, len(hd.static) - 1)
    return both[0], old[3] - both[3]


@contextlib.contextmanager
def _baked_without_the_live(hd: Any) -> Iterator[None]:
    """The batches as they were made before, each time one started to move: baked again without it."""
    lighting = hd.lighting
    kept = {name: getattr(hd, name) for name in ("static", "static_spans", "standing", "_cutaway", "_glow", "_buffers", "triangles")}
    lamps = lighting._standing, lighting._standing_of
    hd.static, hd.static_spans, hd._buffers = [], {}, list(hd._buffers)
    try:
        hd._build_batches(set(hd.live) | hd.hidden)
        yield
    finally:
        for buffer in hd._buffers[len(kept["_buffers"]):]:
            buffer.delete()
        for name, value in kept.items():
            setattr(hd, name, value)
        lighting._standing, lighting._standing_of = lamps


def _as_baked(hd: Any, draw: Callable[[], Any]) -> Any:
    """``draw()``, the same with the live structures baked out of the batches: the picture and both shadow maps (of the lamps'
    only what the engine itself found stale is drawn again)."""
    def drawn() -> Any:
        return draw(), _depths(hd.lighting.sun_map), _depths(hd.lighting.point_map)

    now = drawn()
    with _baked_without_the_live(hd):
        hd.lighting.invalidate()
        old = drawn()
    for got, want, what in zip(now, old, ("the picture", "the sun's shadow map", "the lamps' shadow maps")):
        assert got == want, what
    return now[0]


@contextlib.contextmanager
def _nothing_baked() -> Iterator[None]:
    from engine.hd2d import renderer

    def baked(*_args: Any) -> Any:
        raise AssertionError("the room was baked again")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(renderer, "_bake", baked)
        yield


class Village:
    def __init__(self, root: Path) -> None:
        import hd2d_demo

        from engine.project_scaffold import create_project

        create_project(root, "In view", "hd2d_rpg")
        self.start = root / "packs/core_regions/scenes/start.json"
        for kind in KINDS:
            (root / f"assets/models/{kind}.glb").write_bytes((REPO / f"assets/hd2d_starter/models/{kind}.glb").read_bytes())
        self.template = self.start.read_text(encoding="utf-8")
        self.game = hd2d_demo.HiddenGame(root, (480, 270))
        self.window = self.game.window
        assert not self.window.visible

    def load(self, *structures: dict[str, Any], sun: list[float] | None = None, lamps: list[dict[str, Any]] | None = None,
             empty: bool = False) -> Any:
        """The template's village, or its bare ground (``empty``), with these structures too."""
        scene = json.loads(self.template)
        hd2d = scene["settings"]["hd2d"]
        hd2d["shadow_resolution"] = 1024
        hd2d["structures"] = ([] if empty else hd2d["structures"]) + list(structures)
        hd2d["sun"]["direction"] = sun or hd2d["sun"]["direction"]
        if lamps is not None:
            scene["lights"] = lamps
        if empty:
            scene["entities"] = [e for e in scene["entities"] if "player" in e["id"]]
        name = self.start.with_name("seen.json")
        name.write_text(json.dumps(scene), encoding="utf-8")
        self.window.load_scene("packs/core_regions/scenes/seen.json")
        self.game.step(2)
        hd = self.window.hd2d_renderer
        assert self.window.hd2d_error is None and hd is not None and hd.lighting.enabled
        return hd

    def stand(self, x: float, y: float) -> None:
        """The player there (m), and the camera with them."""
        player = self.game.player()
        player.center_x, player.center_y = x * PX, y * PX
        self.game.step(90)

    def look(self, hd: Any) -> tuple[Any, int]:
        """The game's own picture."""
        return _same(hd, lambda: hd.draw(read_final=True))


@pytest.fixture(scope="module")
def village(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Village]:
    with pytest.MonkeyPatch.context() as patch:
        base = tmp_path_factory.mktemp("inview")
        patch.setenv("MESH_SAVE_DIR", str(base / "saves"))
        patch.setenv("MESH_USER_DIR", str(base / "user"))
        patch.delenv("MESH_REPO_ROOT", raising=False)
        it = Village(base / "game")
        try:
            yield it
        finally:
            it.game.close()


def _ids(hd: Any) -> set[str]:
    """The structures of the batches drawn into the last picture."""
    return {sid for draw in hd._standing_in_view(hd.last_vp) for sid, _first, _count in hd.static_spans[id(draw)]}


@pytest.mark.parametrize("seed", [1, 2])
def test_the_same_picture_all_round_a_village_where_things_come_go_and_move(village: Village, seed: int) -> None:
    rng = random.Random(seed)
    gate = {"to": {"up": 3.0}, "seconds": 0.5, "when": {"require_flags": ["up"]}}
    hd = village.load(*(_structure(f"s{i}", KINDS[i % len(KINDS)], rng.uniform(1, 39), rng.uniform(1, 43),
                                   rotation=rng.choice((0.0, 90.0, rng.uniform(0, 360))), scale=rng.choice((0.5, 1.0, 3.0)),
                                   cutaway=i % 3 == 0,
                                   **({"show_when": {"require_flags": ["shown"]}} if i % 5 == 1 else {"move": gate} if i % 5 == 2 else {}))
                        for i in range(24)))
    left_out = []
    for spot in range(8):
        village.stand(rng.uniform(2, 38), rng.uniform(2, 42))
        left_out.append(village.look(hd)[1])
        village.window.set_flag(rng.choice(("shown", "up")), rng.random() < 0.6)
        if spot % 3 == 2:
            hd.set_live_ids(rng.sample([st.id for st in hd.settings.structures], 2))
            for sid in sorted(hd.live):
                hd.set_live(sid, rng.uniform(0, 1280), rng.uniform(0, 1400), rng.uniform(0, 90), rng.uniform(0, 360), rng.uniform(0.5, 3))
        village.game.step(rng.choice((2, 12, 40)))  # (12: in the middle of the move)
        left_out.append(village.look(hd)[1])
    assert min(left_out) >= 0 and sum(n > 0 for n in left_out) > len(left_out) // 2, left_out


def test_a_house_opens_as_it_did(village: Village) -> None:
    hd = village.load()
    village.stand(10.0, 15.0)  # (behind the template's cottage)
    opened, left_out = village.look(hd)
    assert left_out > 0 and hd._cutaway
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(hd, "_cutaway", set())
        assert hd.draw(read_final=True) != opened, "its roof is open in that picture"


def test_a_shadow_falls_into_the_picture_from_outside_it(village: Village) -> None:
    """A tall tower west of the picture, a low sun behind it: nothing of it is drawn, its shadow is there."""
    hd = village.load(_structure("tower", "wall_2m", 3.0, 32.0, rotation=90.0, scale=6.0, show_when={"forbid_flags": ["gone"]}),
                      _structure("crate", "crate", 20.0, 31.0), sun=[-0.95, 0.0, 0.3], empty=True)
    village.stand(20.0, 30.0)
    picture, left_out = village.look(hd)
    assert left_out > 0 and _ids(hd) == {"crate"}
    village.window.set_flag("gone", True)
    village.game.step(2)
    assert village.look(hd)[0] != picture, "its shadow was in the picture"
    village.window.set_flag("gone", False)


def test_a_lamps_shadow_comes_from_outside_the_picture(village: Village) -> None:
    """A lamp and the wall before it just outside the picture, its light and the wall's shadow in it."""
    lamp = {"id": "lamp", "x": 9.0 * PX, "y": 30.0 * PX, "elevation": 48.0, "radius": 400.0, "intensity": 2.0, "color": "#ffcc88",
            "mode": "soft"}
    hd = village.load(_structure("wall", "wall_2m", 9.6, 30.0, rotation=90.0, show_when={"forbid_flags": ["gone"]}),
                      _structure("crate", "crate", 22.0, 31.0), lamps=[lamp], empty=True)
    village.stand(23.0, 30.0)
    picture, left_out = village.look(hd)
    assert left_out > 0 and _ids(hd) == {"crate"}
    village.window.set_flag("gone", True)
    village.game.step(2)
    assert village.look(hd)[0] != picture, "its shadow was in the picture"
    village.window.set_flag("gone", False)


def test_tall_and_turned_structures_come_into_the_picture_as_they_did(village: Village) -> None:
    """Past each edge in small steps, near and far, the camera turned or not: a part of one in the picture is in it."""
    from engine.hd2d.camera import Camera

    tall = [_structure(f"t{i}", kind, 10.0 + 7 * i, 22.0, rotation=turn, scale=size) for i, (kind, turn, size) in enumerate(
        (("lamp_post", 0.0, 5.0), ("fence_2m", 37.0, 3.0), ("cottage", 45.0, 1.5), ("stairs", 200.0, 2.0)))]
    hd = village.load(*tall, empty=True)
    seen = set()
    for turn, flat in ((0.0, False), (30.0, False), (0.0, True)):
        camera = Camera(40.0, 12.0, 45.0, flat, yaw=turn)
        for step in range(40):
            out = step / 40 * math.tau
            camera.target = (20.0 + 17 * math.cos(out), 22.0 + 15 * math.sin(out), 0.0)
            _picture, left_out = _same(hd, lambda: hd.draw(camera=camera, read_final=True))
            seen.add(left_out)
    assert len(seen) >= 4, seen


def test_a_room_with_everything_in_the_picture_and_one_with_nothing(village: Village) -> None:
    from engine.hd2d.camera import Camera

    hd = village.load()
    camera = Camera(60.0, 40.0, 80.0, False)
    camera.target = (20.0, 20.0, 0.0)
    assert _same(hd, lambda: hd.draw(camera=camera, read_final=True))[1] == 0
    camera.target = (500.0, 20.0, 0.0)
    assert _same(hd, lambda: hd.draw(camera=camera, read_final=True))[1] == len(hd.static)
    hd = village.load(empty=True)
    assert hd.standing is None and not hd.static and village.look(hd)[1] == 0


def test_leaving_and_making_the_batches_again_free_the_one_buffer(village: Village) -> None:
    hd = village.load()
    first = hd.standing[0]
    stats = village.window.ctx.stats
    hd.draw()
    village.window.ctx.gc()
    before = stats.buffer[0] - stats.buffer[1]  # (made, freed)
    for _ in range(3):
        hd.set_hidden_ids(frozenset({hd.settings.structures[0].id}))
        hd.set_hidden_ids(frozenset())
        hd.draw()
        village.window.ctx.gc()
    assert hd.standing[0] is not first and stats.buffer[0] - stats.buffer[1] == before


@pytest.mark.parametrize("seed", [1, 2])
def test_what_starts_to_move_is_drawn_as_if_the_room_were_baked_without_it(village: Village, seed: int) -> None:
    """By its flag (``move``, some with a ``show_when`` or a roof that opens too), by a call, and by a game's own hand."""
    from engine.hd2d.movers import move_structure

    rng = random.Random(seed)
    gate = {"to": {"up": 3.0}, "seconds": 0.5, "when": {"require_flags": ["up"]}}
    hd = village.load(*(_structure(f"s{i}", KINDS[i % len(KINDS)], rng.uniform(1, 39), rng.uniform(1, 43), rotation=rng.uniform(0, 360),
                                   cutaway=i % 3 == 0, **({"move": gate} if i % 4 == 0 else {}),
                                   **({"show_when": {"require_flags": ["shown"]}} if i % 5 == 0 else {})) for i in range(24)))
    window, ids = village.window, [st.id for st in hd.settings.structures]
    window.set_flag("shown", True)  # (each state of the flags is baked once)
    village.game.step(2)
    window.set_flag("shown", False)
    village.game.step(2)
    batches, live = list(hd.static), set()
    for step in range(14):
        with _nothing_baked():
            window.set_flag("up", step % 4 < 2)
            if step % 5 == 1:
                window.set_flag("shown", not window.get_flag("shown"))
            if step % 5 == 3:
                move_structure(window, rng.choice(ids), x=rng.uniform(-3, 3), up=rng.uniform(0, 2), seconds=0.3)
            if step % 5 == 4:
                hd.set_live_ids(rng.sample(ids, 2))
            village.stand(rng.uniform(2, 38), rng.uniform(2, 42)) if step % 3 == 0 else village.game.step(rng.choice((2, 12, 40)))
        live.add(len(hd.live))
        _as_baked(hd, lambda: hd.draw(read_final=True))
    with _nothing_baked():
        for name in ("up", "shown"):
            window.set_flag(name, False)
        for sid in list(hd.live):
            move_structure(window, sid)
        village.game.step(120)
        hd.set_live_ids(())
    assert len(live) > 3 and not hd.live and not hd._left_out and len(hd.static) == len(batches)
    _as_baked(hd, lambda: hd.draw(read_final=True))


def test_one_is_taken_out_while_the_batches_are_made_anew(village: Village) -> None:
    """At the same moment, before and after it, and one that is hidden and shown again while it is live."""
    hd = village.load()
    village.stand(20.0, 30.0)
    a, b, c = (st.id for st in hd.settings.structures[:3])
    def draw() -> Any:
        return hd.draw(read_final=True)

    for live, hidden in (({a}, {b}), ({a, c}, {b}), ({a, c}, {a}), ({c}, {a, b}), ({c}, {c}), ({a, b, c}, set()), ({b}, {a}), (set(), set())):
        hd.set_live_ids(live)
        hd.set_hidden_ids(frozenset(hidden))
        _as_baked(hd, draw)
        assert set(hd._left_out) == live - hidden


def test_a_room_left_while_something_was_away_is_whole_when_it_is_visited_again(village: Village) -> None:
    from engine.hd2d import renderer

    gate = _structure("gate", "cottage", 20.0, 36.0, move={"to": {"up": 3.0}, "seconds": 0.1, "when": {"require_flags": ["up"]}})
    crate = _structure("crate", "crate", 22.0, 30.0)
    hd = village.load(gate, crate, empty=True)
    village.stand(20.0, 30.0)
    shut = hd.draw(read_final=True)
    kept = {key: (room[1].batches, room[1].standing) for key, room in renderer._baked_rooms.items()}
    village.window.set_flag("up", True)
    village.game.step(20)
    assert hd._left_out.keys() == {"gate"} and hd.draw(read_final=True) != shut
    with _nothing_baked():
        again = village.load(gate, crate, empty=True)  # (left with the gate up, and entered with it up)
        assert again is not hd and "gate" in again.live
    _as_baked(again, lambda: again.draw(read_final=True))
    village.window.set_flag("up", False)
    with _nothing_baked():
        hd = village.load(gate, crate, empty=True)
    village.stand(20.0, 30.0)
    assert not hd.live and hd.draw(read_final=True) == shut, "in the batches again, whole"
    assert all((renderer._baked_rooms[key][1].batches, renderer._baked_rooms[key][1].standing) == was for key, was in kept.items())


def test_a_house_opens_while_it_is_drawn_on_its_own(village: Village) -> None:
    hd = village.load()
    village.stand(10.0, 15.0)  # (behind the template's cottage)
    opened = hd.draw(read_final=True)
    with _nothing_baked():
        hd.set_live_ids([st.id for st in hd.settings.structures if st.cutaway])
        assert hd.live and hd.draw(read_final=True) == opened, "at its place, opened as in the batches"
        hd.set_live_ids(())
    assert hd.draw(read_final=True) == opened


def test_a_house_that_never_opens_stays_shut_while_it_is_drawn_on_its_own(village: Village) -> None:
    """The player right behind it, in a room where another house does open."""
    hd = village.load(_structure("shut", "cottage", 20.0, 30.0), _structure("opens", "cottage", 32.0, 30.0, cutaway=True), empty=True)
    village.stand(20.0, 34.0)
    shut = hd.draw(read_final=True)
    with _nothing_baked():
        hd.set_live_ids(["shut"])
        assert hd.live and hd.draw(read_final=True) == shut


@pytest.fixture
def studio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    from hd2d_studio_demo import StudioDriver

    from engine import studio_ai
    from engine.project_scaffold import create_project

    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(tmp_path / "user_settings.json"))
    monkeypatch.setenv("MESH_SAVE_DIR", str(tmp_path / "saves"))
    monkeypatch.setattr(studio_ai, "LOOK_EVERY", 0.0)
    monkeypatch.setattr(studio_ai, "LOOK_REST", 0.0)
    create_project(tmp_path / "game", "In view", "hd2d_rpg")
    start = tmp_path / "game/packs/core_regions/scenes/start.json"
    scene = json.loads(start.read_text(encoding="utf-8"))
    for st in scene["settings"]["hd2d"]["structures"]:  # (the one it drags could move in the game)
        if "cottage" in st["model"]:
            st["move"] = {"to": {"up": 3.0}, "seconds": 1.0, "when": {"require_flags": ["up"]}}
    start.write_text(json.dumps(scene), encoding="utf-8")
    driver = StudioDriver(tmp_path / "game")
    try:
        yield driver
    finally:
        driver.close()


def test_mesh_studios_view_and_look_at_room_show_what_they_did(studio: Any) -> None:
    from engine.runtime_look import pack

    view, hd = studio.studio.hd2d, studio.renderer
    left_out = []

    def same() -> None:
        left_out.append(_same(hd, lambda: hd.draw(camera=view.camera, viewport=view.viewport(), overlay=view._overlay, read_final=True))[1])

    same()
    view.structure = next(st.id for st in hd.settings.structures if "cottage" in st.model)
    view.frame_selected()
    for turn in (0.0, 70.0):
        view.turn(turn)
        for zoom in (4, 4, -14):
            view.zoom(zoom)
            same()
    view.frame_selected()
    view.start_placing("assets/models/cottage.glb")
    x, y, w, h = view.viewport()
    studio.window.dispatch_event("on_mouse_motion", x + w // 3, y + h // 2, 0, 0)
    assert hd.preview is not None
    same()
    hd.set_live_ids({view.structure})  # (a drag)
    hd.set_live(view.structure, 500.0, 600.0, 0.0, 30.0, 1.0)
    same()
    _as_baked(hd, lambda: hd.draw(camera=view.camera, viewport=view.viewport(), overlay=view._overlay, read_final=True))
    assert max(left_out) > 0 and min(left_out) == 0, left_out
    view.placing = None
    hd.set_preview(None)
    hd.set_live_ids(())
    looks = []
    for before in (True, False):
        with _as_before(scene=before, sun=before):
            answer = pack(studio.studio.ai.look_at_room("", "player_start", True), width=640)
        assert answer["ok"] is True, answer
        looks.append(base64.b64decode(answer["picture"]["data"]))
    assert looks[0] == looks[1]
