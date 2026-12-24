"""Draw the door every new project gets, and the sample game's stand-in pictures: two monsters, a goblin, the old
placeholder player and the demonstration map's tiles (original, drawn here; no third-party art, no generator).

    py -3.13 tooling/make_sample_sprites.py [OUT_DIR]

Writes assets/sprites/door.png (64 x 64), sproutling.png (7 frames of 107 x 109), shelltide.png (7 of 128 x 128),
goblin.png (64 x 64) and animated_player.png (4 x 2 tiles of 64 x 64: standing, then walking), and
assets/tilemaps/basic_tiles.png (4 tiles of 32 x 32: three kinds of ground, then the hazard). OUT_DIR stands for
assets/. They replace pictures whose origin nobody could prove, at the same sizes and frame layouts, so no room, prefab
or species changed (assets/NOTICE.md).

Deterministic to the byte: the figures are Pillow's, but the PNGs are packed here, because the zlib inside Pillow and
Python differs between versions and systems and packs the same pixels differently.
"""

from __future__ import annotations

import struct
import sys
import zlib
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "assets"
OUTLINE, WHITE, EYE = (34, 28, 40, 255), (250, 250, 246, 255), (30, 26, 44, 255)
BOB = (0, 1, 2, 3, 2, 1, 0)  # how far the body sinks in each of the seven idle frames


def _eye(d: ImageDraw.ImageDraw, x: int, y: int, *, shut: bool = False) -> None:
    if shut:
        d.rectangle((x - 4, y, x + 4, y + 1), fill=OUTLINE)
        return
    d.ellipse((x - 5, y - 6, x + 5, y + 6), fill=WHITE, outline=OUTLINE)
    d.rectangle((x - 1, y - 2, x + 2, y + 3), fill=EYE)


def sproutling(frame: int) -> Image.Image:
    """A round green seed with a yellow flower on its stalk, bouncing."""
    img = Image.new("RGBA", (107, 109), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = BOB[frame]
    sway = (0, 1, 2, 2, 1, 0, -1)[frame]
    for x in (38, 60):  # feet
        d.ellipse((x, 80, x + 13, 90), fill=(58, 118, 62, 255), outline=OUTLINE)
    d.line((53, 46 + s, 53 + sway, 32 + s), fill=OUTLINE, width=5)  # stalk
    d.line((53, 46 + s, 53 + sway, 32 + s), fill=(58, 118, 62, 255), width=3)
    fx, fy = 53 + sway, 25 + s
    for dx, dy in ((-7, -4), (7, -4), (-5, 5), (5, 5), (0, -8)):  # petals
        d.ellipse((fx + dx - 5, fy + dy - 5, fx + dx + 5, fy + dy + 5), fill=(246, 206, 74, 255), outline=OUTLINE)
    d.ellipse((fx - 4, fy - 4, fx + 4, fy + 4), fill=(206, 112, 52, 255))
    d.ellipse((25 - s, 42 + 2 * s, 81 + s, 87), fill=(112, 184, 92, 255), outline=OUTLINE, width=2)  # body
    d.ellipse((38, 66 + s, 68, 84), fill=(178, 218, 138, 255))  # belly
    for x in (43, 63):
        _eye(d, x, 60 + s, shut=frame == 3)
    d.arc((48, 64 + s, 58, 72 + s), 20, 160, fill=OUTLINE, width=2)
    return img


def shelltide(frame: int) -> Image.Image:
    """A blue drop of water under a coral fan shell, with a wave at its foot."""
    img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = BOB[frame]
    d.ellipse((26 - s, 58 + s, 101 + s, 104), fill=(74, 142, 204, 255), outline=OUTLINE, width=2)  # body
    d.pieslice((16, 20 + s, 111, 115 + s), 180, 360, fill=(226, 122, 108, 255), outline=OUTLINE, width=2)  # shell
    for x in (24, 44, 64, 83, 103):  # its ribs
        d.line((x, 38 + s + abs(x - 64) // 3, 64, 66 + s), fill=(166, 74, 78, 255), width=2)
    d.rectangle((16, 64 + s, 111, 70 + s), fill=(246, 214, 186, 255), outline=OUTLINE)  # its rim
    for x in (51, 76):
        _eye(d, x, 81 + s, shut=frame == 3)
    d.arc((58, 86 + s, 70, 94 + s), 20, 160, fill=OUTLINE, width=2)
    for i in range(6):  # the wave
        up = (i + frame) % 2 * 3
        d.ellipse((18 + 15 * i, 94 + up, 34 + 15 * i, 106), fill=(168, 220, 240, 255), outline=(52, 104, 164, 255))
    return img


def goblin(_frame: int = 0) -> Image.Image:
    """A small green goblin in a red tunic, facing the viewer, empty-handed."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    skin, tunic, boot = (106, 164, 84, 255), (164, 62, 58, 255), (84, 56, 38, 255)
    for x in (19, 31):  # legs
        d.rectangle((x, 52, x + 7, 63), fill=boot, outline=OUTLINE)
    for x in (11, 40):  # arms
        d.rectangle((x, 38, x + 6, 52), fill=skin, outline=OUTLINE)
    d.rectangle((17, 36, 40, 55), fill=tunic, outline=OUTLINE)
    d.rectangle((18, 48, 39, 50), fill=boot)  # belt
    d.polygon(((17, 18), (9, 14), (17, 32)), fill=skin, outline=OUTLINE)  # ears
    d.polygon(((40, 18), (48, 14), (40, 32)), fill=skin, outline=OUTLINE)
    d.ellipse((15, 13, 42, 38), fill=skin, outline=OUTLINE)
    for x in (21, 33):
        d.rectangle((x, 22, x + 4, 26), fill=(246, 214, 86, 255), outline=OUTLINE)
        d.point((x + 2, 24), fill=EYE)
    d.line((22, 32, 35, 32), fill=OUTLINE)
    d.rectangle((24, 31, 25, 33), fill=WHITE)  # a tooth
    return img


def player_tile(frame: int) -> Image.Image:
    """A blue tile with a white walking figure: a placeholder that says "the player goes here". It fills its tile, as
    the picture it replaces did, so the player's collision box is the same."""
    walking = frame >= 4
    img = Image.new("RGBA", (64, 64), (64, 112, 156, 255) if walking else (72, 92, 136, 255))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 63, 63), outline=(38, 50, 78, 255), width=3)
    s = 0 if walking else (0, 1, 2, 1)[frame]
    left, right = ((-8, 0), (0, 0), (0, 8), (0, 0))[frame - 4] if walking else (0, 0)  # which leg is out
    d.ellipse((25, 9 + s, 38, 22 + s), fill=WHITE)
    d.rectangle((26, 25 + s, 37, 41 + s), fill=WHITE)
    for x, out in ((28, left), (35, right)):
        d.line((x, 41 + s, x + out, 55), fill=WHITE, width=5)
    for x, out in ((24, -3 - right), (39, 3 - left)):  # the arm against it
        d.line((x, 27 + s, x + out, 40 + s), fill=WHITE, width=4)
    return img


def map_tile(index: int) -> Image.Image:
    """A plain, solid tile with a darker edge: slate, moss, sand, and orange for the hazard."""
    colour = ((104, 116, 138), (118, 146, 86), (206, 184, 134), (224, 112, 40))[index]
    img = Image.new("RGBA", (32, 32), (*colour, 255))
    ImageDraw.Draw(img).rectangle((0, 0, 31, 31), outline=(*(c * 2 // 3 for c in colour), 255), width=2)
    return img


def door() -> Image.Image:
    """A closed door of upright planks in a dark frame, with two iron straps and a ring to pull. Mesh Studio's doors
    and every new project use it. It fills the same 48 x 62 px as the door it replaced, so rooms made with either
    behave alike."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    iron, shine = (62, 66, 78, 255), (120, 126, 142, 255)
    d.rectangle((8, 2, 55, 63), fill=(58, 42, 34, 255))  # frame
    for i, wood in enumerate(((124, 78, 42), (136, 88, 50), (116, 72, 38), (130, 82, 46))):  # planks
        x = 12 + 10 * i
        d.rectangle((x, 6, x + 9, 63), fill=(*wood, 255))
        d.line((x + 9, 6, x + 9, 63), fill=(80, 50, 30, 255))
    d.line((12, 6, 51, 6), fill=(80, 50, 30, 255))  # the frame's shadow
    for y in (15, 49):  # straps, from the hinges on the left
        d.rectangle((10, y, 43, y + 4), fill=iron)
        d.line((10, y, 43, y), fill=shine)
        for x in (16, 26, 36):
            d.point((x, y + 2), fill=shine)
    d.ellipse((42, 30, 50, 40), outline=iron, width=2)  # ring
    d.rectangle((45, 28, 47, 31), fill=shine)
    return img


def sheet(draw: Callable[[int], Image.Image], columns: int, rows: int = 1) -> Image.Image:
    frames = [draw(i) for i in range(columns * rows)]
    w, h = frames[0].size
    img = Image.new("RGBA", (w * columns, h * rows), (0, 0, 0, 0))
    for i, frame in enumerate(frames):
        img.paste(frame, (i % columns * w, i // columns * h))
    return img


def _deflate(data: bytes) -> bytes:
    """DEFLATE (RFC 1951) in one block with the fixed codes, packing only runs of one byte."""
    out, i = ["110"], 0
    while i < len(data):
        byte, end = data[i], i + 1
        while end < len(data) and data[end] == byte:
            end += 1
        out.append(f"{0x30 + byte:08b}" if byte < 144 else f"{0x190 + byte - 144:09b}")
        i += 1
        while end - i >= 3:  # "repeat the last byte n times": 258 at once, or 3 to 10, which need no extra bits
            n = 258 if end - i >= 258 else min(end - i, 10)
            out.append(("11000101" if n == 258 else f"{n - 2:07b}") + "00000")
            i += n
    bits = "".join(out) + "0000000"
    return int(bits[::-1], 2).to_bytes((len(bits) + 7) // 8, "little")


def png_bytes(img: Image.Image) -> bytes:
    """``img`` (RGBA) as a PNG, each row stored as its difference from the row above."""
    raw, stride = img.tobytes(), img.width * 4
    above, rows = bytes(stride), bytearray()
    for top in range(0, len(raw), stride):
        row = raw[top:top + stride]
        rows += b"\x02" + bytes((a - b) & 255 for a, b in zip(row, above))
        above = row
    body = b"\x78\x01" + _deflate(bytes(rows)) + struct.pack(">I", zlib.adler32(rows))
    header = struct.pack(">IIBBBBB", img.width, img.height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + b"".join(
        struct.pack(">I", len(part)) + kind + part + struct.pack(">I", zlib.crc32(kind + part))
        for kind, part in ((b"IHDR", header), (b"IDAT", body), (b"IEND", b"")))


def pictures() -> dict[str, bytes]:
    """Each file's bytes, by its path under assets/."""
    return {"sprites/sproutling.png": png_bytes(sheet(sproutling, 7)),
            "sprites/shelltide.png": png_bytes(sheet(shelltide, 7)),
            "sprites/goblin.png": png_bytes(goblin()),
            "sprites/animated_player.png": png_bytes(sheet(player_tile, 4, 2)),
            "sprites/door.png": png_bytes(door()),
            "tilemaps/basic_tiles.png": png_bytes(sheet(map_tile, 4))}


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT
    for name, data in pictures().items():
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(data)
    print("wrote " + ", ".join(pictures()))


if __name__ == "__main__":
    main()
