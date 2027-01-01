"""``feet_up`` drawn (HD-2D): a picture's part below its feet lies over the floor in front of it. Without the key: the same
vertices, pixels and buffers as the code before it (kept here as the oracle). With it: over a clear floor the picture is, pixel
for pixel, the whole one drawn upright where no floor is; people, walls, gates as they stand now and steps hide it as they
should. A real hidden window; GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import json
import math
import os
import random
import sys
from array import array
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))
PX, SIZE, ROWS, UP = 32.0, (400, 300), 88, 24
FLAT = (14.0, 3.2, 0.0)  # (m: open grass south of the starter village's path)


@lru_cache(maxsize=None)
def _art(seed: int = 0, size: tuple[int, int] = (64, ROWS)) -> Any:
    """A picture whose every 4 px square has a colour of its own, with holes, and a club down to its last row."""
    from PIL import Image

    rng, image = random.Random(seed), Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(4, size[0] - 4, 4):
        for y in range(0, size[1], 4):
            if rng.random() < 0.85:
                image.paste((rng.randrange(60, 256), rng.randrange(60, 256), rng.randrange(60, 256), 255), (x, y, x + 4, y + 4))
    return optional_arcade.arcade.Texture(image)


class Room:
    """The starter village with only the player shown, drawn by a camera of our own into a small picture."""

    def __init__(self, game: Any) -> None:
        self.game, self.window, self.renderer = game, game.window, game.window.hd2d_renderer
        self.player, self.other = game.player(), game.sprite("Mara")
        self.sprites = list(self.window.scene_controller.all_sprites)
        for s in self.sprites:
            s.mesh_behaviours_runtime = []
        self.target = self.window.ctx.framebuffer(color_attachments=[self.window.ctx.texture(SIZE, components=4)],
                                                  depth_attachment=self.window.ctx.depth_texture(SIZE))
        self.reset()

    def reset(self) -> None:
        for s in self.sprites:
            s.visible = s is self.player
        self.put(self.player, *FLAT)

    def put(self, sprite: Any, x: float, y: float, z: float, *, up: Any = UP, seed: int = 0, scale: float = 1.0) -> Any:
        """``sprite`` with its feet at (x, y, z) m; ``up`` None: a whole picture standing on its frame."""
        sprite.texture, sprite.scale = _art(seed), scale
        sprite.sync_hit_box_to_texture()
        data = sprite.mesh_entity_data
        for key in ("feet", "feet_up"):
            data.pop(key, None)
        data.update({"feet": "frame"} if up is None else {"feet_up": up})
        sprite.center_x, sprite.center_y = x * PX, y * PX + ROWS * scale / 2 - (up or 0) * scale
        data["elevation"], sprite.visible = z * PX, True
        return sprite

    def camera(self, at: tuple[float, float, float], pitch: float = 30.0, *, fov: float = 12.0, ortho: bool = False,
               yaw: float = 0.0, distance: float = 30.0) -> Any:
        from engine.hd2d.camera import Camera

        cam = Camera(pitch, fov, distance, ortho, yaw)
        cam.target = (at[0], at[1], at[2] + 0.4)
        return cam

    def draw(self, cam: Any, *, solid: Any = None) -> bytes:
        previous = self.window.ctx.active_framebuffer
        self.target.use()
        try:
            return bytes(self.renderer.draw(camera=cam, read=True, solid=solid))
        finally:
            previous.use()


@pytest.fixture(scope="module")
def village(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Room]:
    import hd2d_demo

    from engine.project_scaffold import create_project

    with pytest.MonkeyPatch.context() as env:
        base = tmp_path_factory.mktemp("feet_up")
        env.setenv("MESH_SAVE_DIR", str(base / "saves"))
        env.delenv("MESH_REPO_ROOT", raising=False)
        root = base / "game"
        create_project(root, "Feet", "hd2d_rpg")
        config = json.loads((root / "config.json").read_text(encoding="utf-8"))
        config.update(width=320, height=200, vsync=False, master_volume=0.0, tour_completed=True)
        (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
        game = hd2d_demo.HiddenGame(root, (320, 200))
        try:
            game.load(config["start_scene"])
            game.step(3)
            yield Room(game)
        finally:
            game.close()


@pytest.fixture
def room(village: Room) -> Room:
    village.reset()
    return village


def _reds(picture: bytes) -> set[int]:
    return {i // 3 for i in range(0, len(picture), 3) if picture[i] > 200 and picture[i + 1] < 60}


def _different(a: bytes, b: bytes) -> int:
    return sum(1 for i in range(0, len(a), 3) if a[i:i + 3] != b[i:i + 3])


def _rows(reds: set[int]) -> tuple[int, int]:
    rows = [i // SIZE[0] for i in reds]  # (bottom-up)
    return min(rows), max(rows)


# ------------------------------------------------------------------------------------------- without the key
def _old_feet_y(sprite: Any) -> float:
    data = sprite.mesh_entity_data
    if isinstance(data, dict) and data.get("feet") == "frame":
        return float(sprite.center_y) - abs(float(sprite.height)) / 2
    return float(sprite.bottom)


def _old_quads(self: Any, sprites: list[Any], shadows: bool, right: tuple[float, float, float] = (1.0, 0.0, 0.0), *,
               stretch: float) -> tuple[array, array, list[tuple[Any, int, int]]]:
    """Hd2dRenderer._sprite_quads before ``feet_up`` (without the painted blob, unchanged)."""
    from engine.hd2d.renderer import MIRRORED_CORNERS, _flash_of

    verts, idx, ranges = array("f"), array("I"), []
    groups: dict[int, tuple[Any, list[Any]]] = {}
    for sprite in sprites:
        tex = self._sprite_texture(sprite.texture)
        groups.setdefault(id(tex), (tex, []))[1].append(sprite)
    for tex, members in groups.values():
        first = len(idx)
        for sprite in members:
            half = abs(sprite.width) / PX / 2
            h = abs(sprite.height) / PX * stretch
            x, y = sprite.center_x / PX, _old_feet_y(sprite) / PX
            z = self.elevation_of(sprite) / PX
            mirrored = getattr(sprite.texture, "_vertex_order", None) == MIRRORED_CORNERS
            u0, u1 = (1.0, 0.0) if (getattr(sprite, "scale_x", 1.0) < 0) != mirrored else (0.0, 1.0)
            rx, ry = right[0] * half, right[1] * half
            f = _flash_of(sprite)
            self._quad(verts, idx, (x - rx, y - ry, z, u0, 1.0, *f, x + rx, y + ry, z, u1, 1.0, *f,
                                    x - rx, y - ry, z + h, u0, 0.0, *f, x + rx, y + ry, z + h, u1, 0.0, *f))
        ranges.append((tex, first, len(idx) - first))
    return verts, idx, ranges


def test_without_the_key_the_vertices_pixels_and_buffers_are_what_they_were(room: Room, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.hd2d.placement import billboard_stretch
    from engine.hd2d.renderer import Hd2dRenderer

    new, seen = Hd2dRenderer._sprite_quads, set()

    def held() -> set[int]:
        return {id(o) for o in room.renderer.gl_objects() if "Texture" not in type(o).__name__}

    room.player.mesh_entity_data.pop("feet_up")
    room.draw(room.camera(FLAT))
    before = held()
    for seed in range(40):
        rng = random.Random(seed)
        for sprite in room.sprites:
            room.put(sprite, rng.uniform(11, 17), rng.uniform(2, 6), rng.choice((0.0, 0.5, -0.3)), up=None, seed=rng.randrange(3),
                     scale=rng.choice((1.0, 0.7, 1.65)))
            if rng.random() < 0.6:
                sprite.mesh_entity_data["feet"] = "pixels"
            if rng.random() < 0.3:
                sprite.texture = sprite.texture.flip_left_right()
            if rng.random() < 0.3:
                sprite.scale_x = -sprite.scale_x
            sprite.mesh_flash = (255, 50, 20, rng.random()) if rng.random() < 0.3 else None
            sprite.visible = rng.random() < 0.8
        cam = room.camera(FLAT, rng.uniform(10, 85), fov=rng.uniform(10, 40), ortho=rng.random() < 0.3, yaw=rng.uniform(0, 360))
        shown, stretch = room.renderer._sprites(), billboard_stretch(cam.pitch)
        ours, old = (f(room.renderer, shown, False, cam.right(), stretch=stretch) for f in (new, _old_quads))
        assert ours[0].tobytes() == old[0].tobytes() and ours[1:] == old[1:], seed
        picture, calls = room.draw(cam), room.renderer.draw_calls
        monkeypatch.setattr(Hd2dRenderer, "_sprite_quads", lambda self, sprites, shadows, right=(1.0, 0.0, 0.0), *, stretch:
                            _old_quads(self, sprites, shadows, right, stretch=stretch))
        monkeypatch.setattr(Hd2dRenderer, "_draw_below_feet", lambda *args: None)
        assert room.draw(cam) == picture and room.renderer.draw_calls == calls, seed
        monkeypatch.undo()
        seen.add(picture)
    assert len(seen) == 40 and room.renderer.below_feet is None
    assert len(held() - before) <= 2, "the sprites' own buffers, grown for more of them"
    for sprite in room.sprites:
        sprite.mesh_flash = None


# ------------------------------------------------------------------------------------------- with it
@pytest.mark.parametrize("scale", [1.0, 1.65])
def test_over_a_clear_floor_it_is_the_whole_picture_drawn_upright(room: Room, scale: float) -> None:
    """The oracle: the same picture whole, in the air, sunk by the rows below its feet (there no floor cuts it)."""
    from engine.hd2d.placement import billboard_stretch

    x, y, _z = FLAT
    for pitch in (12.0, 20.0, 30.0, 45.0, 60.0, 80.0):
        for lens in ({"fov": 12.0}, {"fov": 40.0, "distance": 12.0}, {"ortho": True}):
            high = (x, y, 200.0)  # (over any floor, lamp or shadow)
            aside = (x + 0.0137, y + 0.0071, 200.0)  # (no pixel's middle just between two rows)
            cam = room.camera(aside, pitch, **lens)
            room.put(room.player, x, y, 200.0 - UP * scale / PX * billboard_stretch(pitch), up=None, scale=scale)
            whole, mask = room.draw(cam), _reds(room.draw(cam, solid=room.player))
            room.put(room.player, *high, scale=scale)
            assert _different(room.draw(cam), whole) <= 8, (pitch, lens)
            room.put(room.player, *FLAT, scale=scale)
            on_ground = _reds(room.draw(room.camera((*aside[:2], 0.0), pitch, **lens), solid=room.player))
            assert len(on_ground ^ mask) <= 8 and len(mask) > 2000, (pitch, lens)


def _below(room: Room, cam: Any) -> int:
    """How many pixels of the player's part below its feet show."""
    shown = _reds(room.draw(cam, solid=room.player))
    vp, p = room.renderer.last_vp, room.player
    feet = (p.center_x / PX, (p.center_y - ROWS / 2 + UP) / PX, room.renderer.elevation_of(p) / PX, 1.0)
    up, w = (sum(vp[i][j] * v for j, v in enumerate(feet)) for i in (1, 3))
    return sum(1 for i in shown if i // SIZE[0] < (up / w * 0.5 + 0.5) * SIZE[1] - 1)


def test_people_in_front_hide_it_and_people_behind_do_not(room: Room) -> None:
    cam, (x, y, z), hidden = room.camera(FLAT), FLAT, []
    for away in (-0.4, 0.4):
        room.put(room.other, x, y + away, z, up=None, seed=1)
        both, person, mine = room.draw(cam), _reds(room.draw(cam, solid=room.other)), _reds(room.draw(cam, solid=room.player))
        in_front, behind = (person, mine) if away < 0 else (mine, person)
        room.player.visible, room.other.visible = away > 0, away < 0
        nearer = room.draw(cam)
        room.player.visible = room.other.visible = True
        assert sum(1 for i in in_front if both[i * 3:i * 3 + 3] != nearer[i * 3:i * 3 + 3]) <= len(in_front) * 0.02, away
        hidden.append(len(in_front & behind))
    assert min(hidden) > 300, "they do overlap"


def test_it_ends_at_the_first_wall_as_it_stands_now(room: Room) -> None:
    """The village's fence (its middle at y = 16 m), then the same fence hidden by its flags."""
    world, renderer, cottage = room.window.hd2d_world, room.renderer, {"cottage"}  # (it stands in the camera's way)

    def hide(ids: set[str]) -> None:
        renderer.set_hidden_ids(ids)
        world.set_hidden(ids)

    hide(cottage)
    at = (8.0, 16.7, 0.0)
    room.put(room.player, *at)
    cam = room.camera(at)
    stopped = _below(room, cam)
    hide(cottage | {s.id for s in renderer.settings.structures if s.id.startswith("fence")})
    assert _below(room, cam) > stopped + 200, "it comes out where no fence is any more"
    hide(cottage)
    assert _below(room, cam) == stopped
    shown = []
    for step in range(12):  # (walking up to the fence: a little less of it each step, none at its foot, never a jump back)
        room.put(room.player, 8.0, 17.6 - step * 0.13, 0.0)
        shown.append(_reach(room))
    assert shown == sorted(shown, reverse=True) and shown[0] == pytest.approx(UP / PX / math.sin(math.radians(30.0)), abs=0.15)
    assert shown[-1] < 0.25
    hide(set())


def test_a_kit_crate_hides_it_and_nothing_comes_out_in_front(room: Room) -> None:
    crate = next(s for s in room.renderer.settings.structures if s.model.endswith("crate.glb"))
    at = (crate.x / PX, crate.y / PX + 0.52, crate.elevation / PX)  # (2 cm behind it)
    room.put(room.player, *at)
    assert _below(room, room.camera(at)) == 0


def _reach(room: Room) -> float:
    """How far (m) towards the camera the player's part below its feet is laid."""
    from engine.hd2d import below_feet
    from engine.hd2d.placement import billboard_stretch
    from engine.physics_model import feet_line

    p, cam = room.player, room.camera(FLAT)
    line = feet_line(p)
    assert line is not None
    c = below_feet.quad((p.center_x / PX, line.stands / PX, p.mesh_entity_data["elevation"] / PX), 1.0, line, p.height, (0.0, 1.0),
                        (0.0,) * 4, cam, billboard_stretch(cam.pitch), room.renderer.ahead)
    return line.stands / PX - c[27] / c[29] if c else 0.0


def test_it_reaches_out_over_a_terraces_edge_and_over_steps_that_rise_to_the_camera(room: Room) -> None:
    edge = (28.0, 22.3, 2.0)
    room.put(room.player, *edge)
    flat = _below(room, room.camera(FLAT))
    assert flat == 0
    clear = _below(room, room.camera(edge))
    room.put(room.player, *FLAT)
    assert clear == pytest.approx(_below(room, room.camera(FLAT)), rel=0.02), "all of it, over the drop"
    from engine.hd2d.world import floor_near

    foot = (15.0, 17.6, 0.0)  # (before the stairs that rise north, seen from the north: they rise to the camera)
    foot = (*foot[:2], floor_near(room.window.hd2d_world, foot[0] * PX, foot[1] * PX, 0.0))
    room.put(room.player, *foot)
    cam = room.camera(foot, 55.0, yaw=180.0)
    whole = _below(room, cam)
    ahead, room.renderer.ahead = room.renderer.ahead, None
    try:
        assert _below(room, cam) < whole * 0.8, "laid level, the steps cut it"
    finally:
        room.renderer.ahead = ahead


def test_falling_or_carried_it_stays_whole_from_frame_to_frame(room: Room) -> None:
    x, y, _z = FLAT
    counts = []
    for z in [i * 0.07 for i in range(40)]:  # (thrown up from the ground: no floor under its feet)
        room.put(room.player, x, y, z)
        counts.append(_below(room, room.camera((x, y, z))))
    assert max(counts) - min(counts) <= max(counts) * 0.03


def test_clips_of_any_size_and_line_keep_the_feet_on_one_pixel(room: Room) -> None:
    cam, p, places = room.camera(FLAT), room.player, set()
    room.put(p, *FLAT, up=0)
    p.center_y = FLAT[1] * PX + ROWS / 2
    from PIL import Image

    for rows, line in ((ROWS, None), (ROWS, 24), (120, 30), (60, 0)):
        image = Image.new("RGBA", (64, rows), (0, 0, 0, 0))
        image.paste((255, 255, 255, 255), (0, rows - (line or 0) - 1, 64, rows - (line or 0)))  # (only the row its feet are in)
        p.texture, p.mesh_clip_feet = optional_arcade.arcade.Texture(image), (64.0, float(ROWS), line)
        places.add(_rows(_reds(room.draw(cam, solid=p))))
    del p.mesh_clip_feet
    assert len(places) == 1


def test_a_hit_flash_goes_over_both_parts(room: Room) -> None:
    cam = room.camera(FLAT)
    mask = _reds(room.draw(cam, solid=room.player))
    room.player.mesh_flash = (0, 255, 0, 1.0)
    picture = room.draw(cam)
    room.player.mesh_flash = None
    assert len(mask) > 2000 and all(picture[i * 3:i * 3 + 3] == b"\x00\xff\x00" for i in mask)


def test_it_is_lit_as_the_feet_are(room: Room) -> None:
    """Beside a lamp and in the sun: no seam at the feet, no shadow of the ground on what is drawn over it."""
    from PIL import Image

    lamp = room.renderer.lighting.lamps[0]
    at = (lamp.x / PX - 1.0, lamp.y / PX - 0.5, 0.0)
    room.put(room.player, *at)
    room.player.texture = optional_arcade.arcade.Texture(Image.new("RGBA", (64, ROWS), (200, 200, 200, 255)))
    cam = room.camera(at)
    mask, picture = _reds(room.draw(cam, solid=room.player)), room.draw(cam)
    low, high = _rows(mask)
    column = {i // SIZE[0]: picture[i * 3] for i in mask if i % SIZE[0] == SIZE[0] // 2}
    feet = low + round((high - low) * UP / ROWS)
    assert max(column[r] for r in range(low, feet)) - min(column[r] for r in range(low, feet)) <= 2
    assert abs(column[feet - 2] - column[feet + 2]) <= 4 and column[feet] > 60


def test_what_is_made_for_it_is_freed_with_the_room(room: Room) -> None:
    room.draw(room.camera(FLAT))
    made = room.renderer.below_feet
    assert made is not None and set(map(id, made.gl_objects())) <= set(map(id, room.renderer.gl_objects()))
    made.release()
    room.renderer.below_feet = None
    assert _below(room, room.camera(FLAT)) > 400, "made again"
