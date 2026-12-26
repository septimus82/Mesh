"""Particles cut from a picture sheet show their frame, read from the pixels of a real hidden window: with and without
render batching, by ``frame``, ``frame_xy``, ``rect`` and ``anim_frames``. Frame 0 is the sheet's top left, counted along
the rows, as the Animator and Mesh Studio count. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
]

REPO = Path(__file__).resolve().parents[1]
SIZE = 96
COLS, ROWS, CELL = 4, 3, 8
SCALE = 4
CORNERS = {"top left": 0, "top right": COLS - 1, "bottom left": COLS * (ROWS - 1), "bottom right": COLS * ROWS - 1}


@pytest.fixture(scope="module")
def window() -> Iterator[Any]:
    with pytest.MonkeyPatch.context() as env:  # (no_activate marks the process as automation: for this module only)
        env.syspath_prepend(str(REPO / "tooling"))
        env.setenv("MESH_AUTOMATION", "1")
        from hidden_windows import no_activate

        no_activate()  # hidden and never activated: no focus or keys taken from the person
        win = optional_arcade.arcade.Window(SIZE, SIZE, "Mesh particle check", visible=False, vsync=False)
        try:
            yield win
        finally:
            win.close()


def _colours(frame: int) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """A frame's top left quarter, and the rest of it: no two frames share one, and a flipped one is seen."""
    return (40 + frame * 15, 255, 0), (40 + frame * 15, 0, 255)


@pytest.fixture(scope="module")
def sheet(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from PIL import Image

    image = Image.new("RGBA", (COLS * CELL, ROWS * CELL))
    for frame in range(COLS * ROWS):
        x, y = frame % COLS * CELL, frame // COLS * CELL
        quarter, rest = _colours(frame)
        image.paste((*rest, 255), (x, y, x + CELL, y + CELL))
        image.paste((*quarter, 255), (x, y, x + CELL // 2, y + CELL // 2))
    path = tmp_path_factory.mktemp("sheet") / "sheet.png"
    image.save(path)
    return path


def _manager(window: Any, batching: bool) -> Any:  # (``manager.window`` is the game: its pictures are the asset manager's)
    """The game's particle manager, drawing into the hidden window by itself or through the game's render queue."""
    from engine.assets import AssetManager
    from engine.particles import ParticleManager
    from engine.render_queue import SpriteRenderQueue
    from engine.render_queue_arcade import ArcadeSpriteBatcher

    game = SimpleNamespace(ctx=window.ctx, render_batching_enabled=batching, assets=AssetManager())
    game.render_queue = SpriteRenderQueue(ArcadeSpriteBatcher(game))
    game.particle_manager = ParticleManager(game)
    return game.particle_manager


def _emit(manager: Any, sheet: Path, **config: Any) -> None:
    from engine.behaviours.particle_emitter import ParticleEmitter

    entity = SimpleNamespace(center_x=SIZE / 2, center_y=SIZE / 2, mesh_entity_data={})
    ParticleEmitter(entity, manager.window, count=1, sprite=str(sheet), speed_min=0.0, speed_max=0.0, life_min=60.0,
                    life_max=60.0, scale0=SCALE, scale1=SCALE, alpha0=255.0, alpha1=255.0, **config).update(1 / 60)


def _seen(window: Any, draw: Any) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...], tuple[int, ...]]:
    """What stands in the window's middle: its four quarters' pixels, and black all round it."""
    window.clear(color=(0, 0, 0, 255))
    window.default_camera.use()
    draw()
    image = optional_arcade.arcade.get_image(0, 0, SIZE, SIZE).convert("RGB")
    half = CELL * SCALE // 2
    assert image.getbbox() == (SIZE // 2 - half, SIZE // 2 - half, SIZE // 2 + half, SIZE // 2 + half)
    a, b = SIZE // 2 - half // 2, SIZE // 2 + half // 2
    return tuple(image.getpixel(at) for at in ((a, a), (b, a), (a, b), (b, b)))


def _frame(frame: int) -> tuple[tuple[int, int, int], ...]:
    quarter, rest = _colours(frame)
    return quarter, rest, rest, rest


@pytest.mark.parametrize("batching", [False, True], ids=["plain", "batched"])
@pytest.mark.parametrize("corner", CORNERS)
def test_a_particle_shows_its_frame_of_the_sheet(window: Any, sheet: Path, corner: str, batching: bool) -> None:
    frame = CORNERS[corner]
    column, row = frame % COLS, frame // COLS
    for config in ({"frame": frame, "frame_size": [CELL, CELL], "grid_cols": COLS},
                   {"frame_xy": [column, row], "frame_size": [CELL, CELL]},
                   {"rect": [column * CELL, row * CELL, CELL, CELL]}):
        manager = _manager(window, batching)
        _emit(manager, sheet, **config)
        manager.update(1 / 60)
        assert _seen(window, manager.draw) == _frame(frame), config
        assert manager.sprite_load_failures == 0


@pytest.mark.parametrize("batching", [False, True], ids=["plain", "batched"])
def test_an_animated_particle_steps_through_the_sheets_frames(window: Any, sheet: Path, batching: bool) -> None:
    manager = _manager(window, batching)
    frames = [*CORNERS.values(), 5]
    _emit(manager, sheet, anim_frames=frames, anim_fps=10.0, frame_size=[CELL, CELL], grid_cols=COLS)
    manager.update(0.05)
    for frame in (*frames, frames[0]):
        assert _seen(window, manager.draw) == _frame(frame)
        manager.update(0.1)


@pytest.mark.parametrize("batching", [False, True], ids=["plain", "batched"])
def test_all_the_frames_of_a_sheet_take_one_read_of_the_file(window: Any, sheet: Path, batching: bool,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """Each frame's first showing read and decoded the whole sheet again: a stutter with a big one. A hot reload's
    clearing lets go of the picture and its pieces, so the changed file is read."""
    from PIL import Image

    arcade, read, reads = optional_arcade.arcade, optional_arcade.arcade.load_texture, []
    monkeypatch.setattr(arcade, "load_texture", lambda path, **how: reads.append(Path(path).name) or read(path, **how))
    own = sheet.with_name(f"own_{batching}.png")
    own.write_bytes(sheet.read_bytes())
    manager = _manager(window, batching)
    frames = list(range(COLS * ROWS))
    _emit(manager, own, anim_frames=frames, anim_fps=10.0, frame_size=[CELL, CELL], grid_cols=COLS)
    manager.update(0.05)
    for frame in (*frames, *frames):
        assert _seen(window, manager.draw) == _frame(frame)
        manager.update(0.1)
    assert reads == [own.name]

    Image.new("RGBA", (COLS * CELL, ROWS * CELL), (9, 8, 7, 255)).save(own)
    manager.window.assets.clear()
    manager.clear_render_cache()
    manager.update(0.1)
    assert _seen(window, manager.draw) == ((9, 8, 7),) * 4
    assert reads == [own.name, own.name]


def test_a_sheet_that_is_not_there_or_a_frame_outside_it_shows_the_white_dot(window: Any, sheet: Path) -> None:
    for path, rect in ((sheet.with_name("gone.png"), [0, 0, 4, 4]), (sheet, [COLS * CELL, 0, CELL, CELL])):
        manager = _manager(window, False)
        _emit(manager, path, rect=rect)
        manager.update(1 / 60)
        texture = manager.live()[0][1].texture
        assert texture.size == (4, 4) and texture.image.getpixel((2, 2)) == (255, 255, 255, 255)
        assert manager.sprite_load_failures == 1


@pytest.mark.parametrize("batching", [False, True], ids=["plain", "batched"])
def test_two_circles_that_differ_only_in_alpha_keep_their_own(window: Any, batching: bool) -> None:
    """Arcade names a circle's picture by its size and red, green and blue: the second one drawn showed the first's."""
    from engine.behaviours.particle_emitter import ParticleEmitter

    manager = _manager(window, batching)
    for x, alpha in ((24, 60), (72, 255)):
        entity = SimpleNamespace(center_x=x, center_y=SIZE / 2, mesh_entity_data={})
        ParticleEmitter(entity, manager.window, count=1, size=20, color=[255, 0, 0, alpha], speed_min=0.0, speed_max=0.0,
                        life_min=60.0, life_max=60.0, scale0=1.0, scale1=1.0, alpha0=255.0, alpha1=255.0).update(1 / 60)
    manager.update(1 / 60)
    window.clear(color=(0, 0, 0, 255))
    window.default_camera.use()
    manager.draw()
    image = optional_arcade.arcade.get_image(0, 0, SIZE, SIZE).convert("RGB")
    assert [image.getpixel((x, SIZE // 2)) for x in (24, 72)] == [(60, 0, 0), (255, 0, 0)]


def test_the_render_queue_cuts_a_sheet_it_is_only_told_about(window: Any, sheet: Path) -> None:
    """A command with a texture key and no texture: the batcher gets the picture itself, with and without the game's
    asset manager."""
    from engine.assets import AssetManager
    from engine.render_queue import DrawSpriteCmd, SpriteDrawList
    from engine.render_queue_arcade import ArcadeSpriteBatcher

    batchers = [ArcadeSpriteBatcher(SimpleNamespace(ctx=window.ctx, assets=assets)) for assets in (None, AssetManager())]
    for batcher, frame in ((batcher, frame) for batcher in batchers for frame in CORNERS.values()):
        cut = (frame % COLS * CELL, frame // COLS * CELL, CELL, CELL)
        command = DrawSpriteCmd(texture_key=("sprite", str(sheet), cut), texture=None, x=SIZE / 2, y=SIZE / 2,
                                scale=SCALE, alpha=255, rotation=0.0, layer=0, blend_mode="normal", color=None)
        assert _seen(window, lambda cmd=command, batcher=batcher: batcher.draw(SpriteDrawList(commands=[cmd]))) == _frame(frame)
