"""Where a structure stands and how tall a character's picture is drawn, in one place (TD3-T3b).

A structure is placed by scaling it uniformly, turning it ``rotation`` degrees anticlockwise about the vertical (+Z)
axis, then moving it to (x, y, elevation) px, 32 px to the metre. Drawing (``renderer``), picking (``picking``),
collision (``world``) and lamp fixtures (``lighting``) all use these forms, so what is drawn is what is clicked
and walked on.

A character's picture stands upright at its feet and is stretched by 1 / cos(pitch), never more than 2x (the cosine
is clamped at 0.5, from a 60 degree pitch up), so it keeps its drawn proportions on screen.

Pure maths: no GL, no window, no module state.
"""

from __future__ import annotations

import math
from typing import Any

# A leaf: it imports nothing from engine, so the renderer, picking, the world and lighting can all import it without
# joining an import cycle (engine.hd2d.settings re-exports the scale from here).
PIXELS_PER_METRE = 32.0  # px per metre: the room's px coordinates over its metres

Vec3 = tuple[float, float, float]


def matmul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    """The product of two 4x4 matrices (rows of columns)."""
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def placement(x: float, y: float, z: float, rotation_deg: float, scale: float) -> list[list[float]]:
    """A structure's model matrix: scale, turn about the vertical axis, move (metres)."""
    c, s = math.cos(math.radians(rotation_deg)), math.sin(math.radians(rotation_deg))
    return [[c * scale, -s * scale, 0.0, x], [s * scale, c * scale, 0.0, y], [0.0, 0.0, scale, z], [0.0, 0.0, 0.0, 1.0]]


def structure_placement(st: Any) -> list[list[float]]:
    """``placement`` of a placed structure (its x, y, elevation in px)."""
    return placement(st.x / PIXELS_PER_METRE, st.y / PIXELS_PER_METRE, st.elevation / PIXELS_PER_METRE, st.rotation,
                     st.scale)


def place_point(p: Vec3, at: Vec3, turn: float, scale: float) -> Vec3:
    """One model-space point (m) placed in the room: the same placement as the matrix, for colliders."""
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    return (at[0] + (c * p[0] - s * p[1]) * scale, at[1] + (s * p[0] + c * p[1]) * scale, at[2] + p[2] * scale)


def model_space(p: Vec3, st: Any) -> Vec3:
    """A world point (m) in a structure's model's own space: its placement undone (move, turn about Z, scale)."""
    dx, dy, dz = p[0] - st.x / PIXELS_PER_METRE, p[1] - st.y / PIXELS_PER_METRE, p[2] - st.elevation / PIXELS_PER_METRE
    c, s = math.cos(math.radians(st.rotation)), math.sin(math.radians(st.rotation))
    return (c * dx + s * dy) / st.scale, (-s * dx + c * dy) / st.scale, dz / st.scale


def billboard_cos(pitch_deg: float) -> float:
    """The cosine a character's picture is stretched by (divided by), clamped at 0.5."""
    return max(0.5, math.cos(math.radians(pitch_deg)))


def billboard_stretch(pitch_deg: float) -> float:
    """How much taller than drawn a character's upright picture is made at this camera pitch: 1 / cos, at most 2."""
    return 1.0 / billboard_cos(pitch_deg)


def elevation_px(sprite: Any) -> float:
    """A character's authored elevation (px): a number, else 0 (a bool, a string or nothing is ground level)."""
    data = getattr(sprite, "mesh_entity_data", None) or {}
    value = data.get("elevation", 0.0) if isinstance(data, dict) else 0.0
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0
