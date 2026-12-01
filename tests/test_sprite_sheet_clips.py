"""A sprite sheet's clip is cut as it always was (pixels, sizes, hit boxes, short sheets, odd requests) without making
the frames before it, and without decoding the sheet again for each of its clips; a changed file is seen as before."""

from __future__ import annotations

import os
import random
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from engine import optional_arcade
from engine.assets import AssetManager

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not optional_arcade.HAS_ARCADE, reason="needs arcade")]


def _before(path: Path, frame_width: Any, frame_height: Any, total: Any, start: Any = 0) -> list[Any]:
    """The algorithm before (the oracle): every frame up to the last one asked for, then the range."""
    arcade = optional_arcade.arcade
    columns = arcade.load_texture(str(path)).width // frame_width
    columns = 1 if columns <= 0 else columns
    try:
        sheet = arcade.load_spritesheet(str(path))
        sheet.image.load()  # (closes its file, should a frame's request be refused)
        frames = sheet.get_texture_grid(
            size=(int(frame_width), int(frame_height)), columns=int(columns), count=int(start + total), margin=(0, 0, 0, 0))
        if start > 0:
            frames = frames[start:] if start < len(frames) else []
        return list(frames[:total])
    except Exception:  # noqa: BLE001  # (as the asset manager: an unusable request gives no frames)
        return []


def _facts(textures: list[Any]) -> list[Any]:
    return [(t.image.mode, t.image.size, t.image.tobytes(), t.size, t.width, t.height, t.hit_box_points, t.image_data.hash,
             t.file_path, t.crop_values) for t in textures]


def _sheet(path: Path, size: tuple[int, int], *, mode: str = "RGBA", seed: int = 1) -> Path:
    rng = random.Random(seed)
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    for _ in range(60):  # shapes of every corner, so the hit boxes differ, and half-transparent ones
        x, y = rng.randrange(size[0]), rng.randrange(size[1])
        box = (x, y, min(size[0], x + rng.randrange(1, 14)), min(size[1], y + rng.randrange(1, 14)))
        image.paste((rng.randrange(256), rng.randrange(256), rng.randrange(256), rng.choice((255, 255, 120, 10))), box)
    (image if mode == "RGBA" else image.convert(mode)).save(path)
    return path


# frame width, frame height, frames, first frame: whole clips, late ones, past the end, short rows, odd requests
REQUESTS = [(32, 48, 4, 0), (32, 48, 4, 4), (32, 48, 3, 13), (32, 48, 8, 14), (32, 48, 2, 40), (32, 48, 1, 15), (32, 48, 0, 3),
            (30, 40, 5, 7), (200, 48, 3, 1), (32, 500, 2, 1), (32.0, 48.0, 2, 3), (32, 48, 4, -2), (32, 48, -1, 5),
            (32, 48, 2.0, 1), (32, 48, 2, 1.0), (32, 0, 2, 1), (32, -5, 2, 1)]


@pytest.mark.parametrize("mode", ["RGBA", "P", "L"])
@pytest.mark.parametrize("request_", REQUESTS, ids=str)
def test_a_clip_is_what_it_was(tmp_path: Path, mode: str, request_: tuple[Any, ...]) -> None:
    sheet = _sheet(tmp_path / "s.png", (128, 192), mode=mode)
    manager = AssetManager()
    for _ in range(2):  # (the second manager call of another clip reads the sheet it has: the same frames)
        manager.load_sprite_sheet(str(sheet), 32, 48, 1, 2)
        assert _facts(manager.load_sprite_sheet(str(sheet), *request_)) == _facts(_before(sheet, *request_))
        manager._sheets.clear()


def test_only_the_clips_frames_are_made_and_the_sheet_is_decoded_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sheet, arcade = _sheet(tmp_path / "s.png", (128, 192)), optional_arcade.arcade
    made, decoded = [], []
    original_init, original_open = arcade.Texture.__init__, Image.open

    def init(self: Any, *args: Any, **kwargs: Any) -> None:
        made.append(1)
        original_init(self, *args, **kwargs)

    def opened(*args: Any, **kwargs: Any) -> Any:
        decoded.append(1)
        return original_open(*args, **kwargs)

    manager = AssetManager()
    manager.load_sprite_sheet(str(sheet), 32, 48, 4, 12)
    monkeypatch.setattr(arcade.Texture, "__init__", init)
    monkeypatch.setattr(Image, "open", opened)
    for start in range(1, 12):
        manager.load_sprite_sheet(str(sheet), 32, 48, 4, start)
    assert len(made) == 11 * 4  # (before: 4 + start each)
    assert not decoded  # (before: a decode each)


def _rewrite_unnoticeably(path: Path, other: Path) -> None:
    """The file's content replaced by one the same length, its times restored: only its bytes tell."""
    stat, data = path.stat(), other.read_bytes()
    assert len(data) == stat.st_size
    path.write_bytes(data)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def test_a_changed_sheet_is_seen_by_its_next_new_clip(tmp_path: Path) -> None:
    first = Image.new("RGBA", (128, 48), (200, 0, 0, 255))
    second = Image.new("RGBA", (128, 48), (0, 200, 0, 255))
    sheet, other = tmp_path / "s.bmp", tmp_path / "o.bmp"
    first.convert("RGB").save(sheet)
    second.convert("RGB").save(other)
    manager = AssetManager()
    for start in (0, 1):
        assert manager.load_sprite_sheet(str(sheet), 32, 48, 1, start)[0].image.getpixel((0, 0)) == (200, 0, 0, 255)
    _rewrite_unnoticeably(sheet, other)
    assert manager.load_sprite_sheet(str(sheet), 32, 48, 1, 2)[0].image.getpixel((0, 0)) == (0, 200, 0, 255)
    assert manager.load_sprite_sheet(str(sheet), 32, 48, 1, 0)[0].image.getpixel((0, 0)) == (200, 0, 0, 255)  # (kept clips stay)
    assert manager._sheet_files
    manager.clear()
    assert not manager._sheet_files
    assert manager.load_sprite_sheet(str(sheet), 32, 48, 1, 0)[0].image.getpixel((0, 0)) == (0, 200, 0, 255)


def test_a_sheet_changed_before_its_first_clip_is_cut_as_the_file_is(tmp_path: Path) -> None:
    sheet = tmp_path / "s.bmp"
    Image.new("RGB", (128, 48), (200, 0, 0)).save(sheet)
    manager = AssetManager()
    manager.get_texture(str(sheet))  # (kept, and stale from here on)
    Image.new("RGB", (128, 48), (0, 200, 0)).save(sheet)
    for start in range(3):
        assert manager.load_sprite_sheet(str(sheet), 32, 48, 1, start)[0].image.getpixel((0, 0)) == (0, 200, 0, 255)


def test_a_hot_reloaded_texture_is_not_taken_for_the_old_one(tmp_path: Path) -> None:
    red, green = Image.new("RGB", (64, 48), (200, 0, 0)), Image.new("RGB", (64, 48), (0, 200, 0))
    sheet = tmp_path / "s.bmp"
    red.save(sheet)
    manager = AssetManager()
    manager.load_sprite_sheet(str(sheet), 32, 48, 1, 0)
    red_bytes = sheet.read_bytes()
    green.save(sheet)  # changed, reloaded in place (engine.assets_reload), then put back as it was
    manager._textures[str(sheet)] = manager._load_texture_internal(str(sheet))
    sheet.write_bytes(red_bytes)
    assert manager.load_sprite_sheet(str(sheet), 32, 48, 1, 1)[0].image.getpixel((0, 0)) == (200, 0, 0, 255)


def test_nothing_more_is_kept_alive_and_a_callers_list_is_its_own(tmp_path: Path) -> None:
    sheet = _sheet(tmp_path / "s.png", (128, 192))
    manager = AssetManager()
    for start in range(4):
        manager.load_sprite_sheet(str(sheet), 32, 48, 2, start)
    assert len(manager._textures) == 1 and sum(len(v) for v in manager._sheets.values()) == 8
    clip = manager.load_sprite_sheet(str(sheet), 32, 48, 2, 0)
    clip.clear()
    assert len(manager.load_sprite_sheet(str(sheet), 32, 48, 2, 0)) == 2
    whole = manager._textures.pop(str(sheet))
    (kept, _digest), = manager._sheet_files.values()
    del whole
    import gc  # noqa: PLC0415

    gc.collect()
    assert kept() is None  # (the whole texture is the texture cache's alone)
