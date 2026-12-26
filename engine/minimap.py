"""The minimap's picture: one small image per room baked from its collision data (not its art).

HD-2D rooms read the collision World (floors, walls, ponds, rivers; ``World.set_hidden`` changes them, so the overlay
bakes again then); 2D rooms read the tile map's collision layer as the nav grid does. Pure PIL: drawn by
engine.ui_overlays.minimap. Limit: it shows where one can stand, not what the room looks like.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from PIL import Image

from engine.hd2d.placement import PIXELS_PER_METRE
from engine.hd2d.world import body_of, step_of

KEY = "minimap"
MAX_PX = 96  # an HD-2D bake's longest side, in image pixels
MAX_GRID_PX = 256  # a 2D bake's longest side (a bigger map is sampled)
MIN_CELL = 0.5  # m: the smallest an HD-2D cell is (a small room is a small image)
FLOOR, WALL, WATER = (150, 160, 140, 255), (30, 30, 40, 255), (70, 120, 200, 255)  # (anything else: transparent)


@dataclass(frozen=True)
class Bake:
    image: Image.Image
    bounds: tuple[float, float, float, float]  # world px: left, bottom, right, top (y up; the image's top row is `top`)

    def to_image(self, x: float, y: float) -> tuple[float, float]:
        """World px (x, y) as (0..1, 0..1) across the image, y down (outside the room: outside 0..1)."""
        left, bottom, right, top = self.bounds
        return (x - left) / (right - left), (top - y) / (top - bottom)


def bake_hd2d(world: Any) -> Bake | None:
    """The room's floors, walls and water as seen from above, from its collision ``World`` (None: it has none): the part
    its camera is kept to (``settings.hd2d.camera.bounds``: ground laid past it is scenery), or all of it without."""
    x0, y0, x1, y1 = world.bounds
    edges = getattr(world, "camera_bounds", None)
    if edges is not None:
        ex0, ey0, ex1, ey1 = (v / PIXELS_PER_METRE for v in edges)
        ex0, ey0, ex1, ey1 = max(x0, ex0), max(y0, ey0), min(x1, ex1), min(y1, ey1)
        if ex1 > ex0 and ey1 > ey0:  # (edges wholly off the ground: all of it)
            x0, y0, x1, y1 = ex0, ey0, ex1, ey1
    body, step = body_of(world), step_of(world)
    if not x1 > x0 or not y1 > y0:
        return None
    cell = max(max(x1 - x0, y1 - y0) / MAX_PX, MIN_CELL)
    w, h = math.ceil((x1 - x0) / cell), math.ceil((y1 - y0) / cell)
    pixels: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (w * h)
    tops: dict[int, float] = {}
    for j in range(h):
        y = y1 - (j + 0.5) * cell
        for i in range(w):
            x = x0 + (i + 0.5) * cell
            heights = [height for height, _surface in world.heights_at(x, y)]
            if not heights:
                continue
            top = max(heights)
            tops[j * w + i] = top
            level = world.rivers.level_at(x, y) if world.rivers else None
            wet = level is not None and level[0] > top or any(
                b[0] <= x <= b[2] and b[1] <= y <= b[3] for _pond, b in world.ponds)
            pixels[j * w + i] = WATER if wet else FLOOR
    for wall in world.walls:
        for j in range(max(0, math.floor((y1 - wall.hi[1]) / cell)), min(h, math.floor((y1 - wall.lo[1]) / cell) + 1)):
            for i in range(max(0, math.floor((wall.lo[0] - x0) / cell)), min(w, math.floor((wall.hi[0] - x0) / cell) + 1)):
                top = tops.get(j * w + i)  # (a wall high over a floor, or low under it, is not in its way)
                if top is None or wall.lo[2] < top + body and wall.hi[2] > top + step:
                    if wall.overlaps(x0 + (i + 0.5) * cell, y1 - (j + 0.5) * cell, cell / 2, cell / 2):
                        pixels[j * w + i] = WALL
    image = Image.new("RGBA", (w, h))
    image.putdata(pixels)
    ppm = PIXELS_PER_METRE
    return Bake(image, (x0 * ppm, y1 * ppm - h * cell * ppm, (x0 + w * cell) * ppm, y1 * ppm))


def bake_grid(grid: Any) -> Bake | None:
    """A 2D room's collision layer (a ``NavGrid``: blocked tiles) as walls over floor, one pixel a tile, pooled down to
    ``MAX_GRID_PX`` on its long side (a cell with any wall is wall) (None: no tiles)."""
    if grid is None or grid.width <= 0 or grid.height <= 0:
        return None
    w, h = grid.width, grid.height
    mask = bytearray(w * h)
    for index in grid.blocked:
        y, x = divmod(index, w)  # (tile rows count up from the bottom: the image's top row is the last)
        mask[(h - 1 - y) * w + x] = 255
    layer = Image.frombytes("L", (w, h), bytes(mask))
    if max(w, h) > MAX_GRID_PX:
        k = MAX_GRID_PX / max(w, h)
        layer = layer.resize((max(1, round(w * k)), max(1, round(h * k))), Image.Resampling.BOX).point(
            lambda v: 255 if v else 0)  # (a max-pool: any wall in a cell keeps it, a 1-tile wall too)
    image = Image.composite(Image.new("RGBA", layer.size, WALL), Image.new("RGBA", layer.size, FLOOR), layer)
    return Bake(image, (0.0, 0.0, float(w * grid.tile_w), float(h * grid.tile_h)))
