"""Ground telegraphs: where an enemy's attack is about to land, drawn on the floor of an HD-2D room (prototype C1).

An entity that is winding up an attack carries ``mesh_telegraph`` (engine.behaviours.pattern_attacker sets it): a
dict with the attack area (engine.combat_phases.Area: ``shape`` "circle" or "box", ``reach`` and ``radius`` m), its
origin ``x``, ``y`` and facing ``fx``, ``fy`` (m), the attacker's floor ``z`` (m), ``progress`` through the windup
(0..1), and whether it has ``locked`` (committed) or ``landed``. The renderer draws each one as a mesh laid on the
floor under it (each vertex at the floor nearest ``z`` there, ``floor_at``: a slope or steps keep the shape on the
ground), blended over the ground and under the characters:

- the whole area, faint, from the windup's first tick;
- a brighter fill growing across it with the windup's progress (from the attacker outward), so how soon it lands
  reads at a glance;
- a solid rim, turning from red to amber once the attack has committed (it will land there now);
- once landed, the whole area flashes for a few ticks.

A character the player has targeted (``mesh_target_mark``, set by AutoAttack) gets a gold ring on the ground under it.
"""

from __future__ import annotations

import math
from array import array
from collections.abc import Callable
from typing import Any

from .bloom import OUTPUTS

LIFT = 0.04  # m over the floor (no fighting with the ground's depth)
RINGS, SEGMENTS = 4, 28  # a circle: rings out from its centre, segments round it
ALONG, ACROSS = 8, 4  # a box: cells along its reach and across its width

TELEGRAPH_VS = """
#version 330
uniform mat4 u_vp;
in vec3 in_pos; in vec2 in_param; out vec2 v_param;
void main() { v_param = in_param; gl_Position = u_vp * vec4(in_pos, 1.0); }
"""
TELEGRAPH_FS = """
#version 330
uniform float u_progress; uniform int u_locked; uniform int u_landed; uniform int u_ring;
in vec2 v_param;
""" + OUTPUTS + """
void main() {
    float fill = v_param.x, edge = v_param.y;
    if (edge > 1.0) discard;
    vec3 red = vec3(0.95, 0.22, 0.12), amber = vec3(1.0, 0.78, 0.25);
    vec3 c = red; float a = 0.16;
    if (fill <= u_progress) { a = 0.34; }
    if (edge > 0.86) { c = u_locked == 1 ? amber : red; a = 0.9; }
    if (u_ring == 1) { c = vec3(1.0, 0.82, 0.36); a = edge > 0.8 || edge < 0.2 ? 0.45 : 0.95; }
    if (u_landed == 1) { c = vec3(1.0, 0.92, 0.75); a = edge > 0.86 ? 0.95 : 0.55; }
    f_color = vec4(c, a); f_emit = vec4(0.0, 0.0, 0.0, 0.0);
}
"""


def _floor(floor_at: Callable[[float, float, float], float] | None, x: float, y: float, z: float) -> float:
    return (floor_at(x, y, z) if floor_at is not None else z) + LIFT


def telegraph_vertices(t: dict[str, Any], floor_at: Callable[[float, float, float], float] | None = None) -> array:
    """Triangles for one telegraph (``t``: see the module docstring): x, y, z, fill, edge per vertex (fill 0 at the
    attacker's side to 1 at the far side; edge 0 inside to 1 on the rim). Empty for a malformed one."""
    try:
        shape, reach, radius = str(t["shape"]), float(t["reach"]), float(t["radius"])
        ox, oy, z = float(t["x"]), float(t["y"]), float(t.get("z", 0.0))
        fx, fy = float(t["fx"]), float(t["fy"])
    except (KeyError, TypeError, ValueError):
        return array("f")
    length = math.hypot(fx, fy)
    if not all(math.isfinite(v) for v in (reach, radius, ox, oy, z, fx, fy)) or radius <= 0 or length < 1e-9:
        return array("f")
    fx, fy = fx / length, fy / length
    sx, sy = fy, -fx  # across (to the right of the facing)
    out = array("f")
    grid: list[list[tuple[float, float, float, float, float]]] = []
    if shape == "circle":
        cx, cy = ox + fx * reach, oy + fy * reach
        for i in range(RINGS + 1):
            r = radius * i / RINGS
            row = []
            for j in range(SEGMENTS + 1):
                angle = 2 * math.pi * j / SEGMENTS
                x, y = cx + math.cos(angle) * r, cy + math.sin(angle) * r
                row.append((x, y, 0.0, r / radius, r / radius))
            grid.append(row)
    elif shape == "box":
        for i in range(ALONG + 1):
            along = reach * i / ALONG
            row = []
            for j in range(ACROSS + 1):
                across = radius * (2 * j / ACROSS - 1)
                x, y = ox + fx * along + sx * across, oy + fy * along + sy * across
                row.append((x, y, 0.0, along / reach if reach > 0 else 1.0,
                            max(abs(across) / radius, abs(2 * along / reach - 1) if reach > 0 else 1.0)))
            grid.append(row)
    else:
        return out
    grid = [[(x, y, _floor(floor_at, x, y, z), f, e) for x, y, _z, f, e in row] for row in grid]
    for i in range(len(grid) - 1):
        for j in range(len(grid[i]) - 1):
            a, b, c, d = grid[i][j], grid[i][j + 1], grid[i + 1][j], grid[i + 1][j + 1]
            for corner in (a, b, d, a, d, c):
                out.extend(corner)
    return out


RING_WIDTH = 0.09  # m
RING_FLOORS = 8  # floor lookups round a ring (it follows a walking character: between them it is interpolated)


def ring_of(sprite: Any, z: float) -> dict[str, Any]:
    """A target's ring on the ground (drawn with the telegraphs): round ``sprite``'s body (its collider: where it
    stands) on floor ``z`` m. Its place moves in small steps, so a standing target's ring is laid once."""
    from engine.physics_model import entity_aabb  # noqa: PLC0415

    box = entity_aabb(sprite)
    return {"shape": "ring", "x": round(box.x / 2) / 16, "y": round(box.y / 2) / 16, "z": z, "fx": 0.0, "fy": -1.0,
            "reach": 0.0, "radius": max(0.2, float(box.w) / 64) + 0.2}


def ring_vertices(t: dict[str, Any], floor_at: Callable[[float, float, float], float] | None = None) -> array:
    """Triangles for a ring_of: as telegraph_vertices' (its edge runs 0 inside to 1 outside)."""
    out = array("f")
    ox, oy, z, outer = float(t["x"]), float(t["y"]), float(t["z"]), float(t["radius"])
    if not all(math.isfinite(v) for v in (ox, oy, z, outer)) or outer <= RING_WIDTH:
        return out
    floors = [_floor(floor_at, ox + math.cos(2 * math.pi * i / RING_FLOORS) * outer,
                     oy + math.sin(2 * math.pi * i / RING_FLOORS) * outer, z) for i in range(RING_FLOORS)]
    grid = []
    for j in range(SEGMENTS + 1):
        angle, at = 2 * math.pi * j / SEGMENTS, RING_FLOORS * j / SEGMENTS
        i = int(at) % RING_FLOORS
        h = floors[i] + (floors[(i + 1) % RING_FLOORS] - floors[i]) * (at - int(at))
        grid.append([(ox + math.cos(angle) * r, oy + math.sin(angle) * r, h, 1.0, e)
                     for r, e in ((outer - RING_WIDTH, 0.0), (outer, 1.0))])
    for a, b in zip(grid, grid[1:], strict=False):
        for corner in (a[0], a[1], b[0], b[0], a[1], b[1]):
            out.extend(corner)
    return out


def place_key(t: dict[str, Any]) -> tuple | None:
    """What a telegraph's mesh depends on (not its progress or state): None for a malformed one."""
    try:
        return tuple(round(float(t[k]), 4) for k in ("x", "y", "z", "fx", "fy", "reach", "radius")) + (str(t["shape"]),)
    except (KeyError, TypeError, ValueError):
        return None


class TelegraphPass:
    """Draws a frame's telegraphs: one program, one buffer grown as needed."""

    def __init__(self, ctx: Any, arcade: Any) -> None:
        self.ctx, self.arcade = ctx, arcade
        self.prog = ctx.program(vertex_shader=TELEGRAPH_VS, fragment_shader=TELEGRAPH_FS)
        self.buffer: Any = None
        self.geometry: Any = None
        self.draw_calls = 0
        self._meshes: dict[tuple, array] = {}  # a telegraph's place -> its vertices (floors looked up once)

    def draw(self, vp: tuple[float, ...], telegraphs: list[dict[str, Any]],
             floor_at: Callable[[float, float, float], float] | None) -> None:
        """Blended over what is drawn, depth-tested, writing no depth (the characters drawn after stand over it)."""
        self.draw_calls = 0
        parts, data = [], array("f")
        meshes = {}
        for t in telegraphs:
            key = place_key(t)
            verts = self._meshes.get(key) if key is not None else None
            if verts is None:
                verts = ring_vertices(t, floor_at) if t.get("shape") == "ring" else telegraph_vertices(t, floor_at)
            if key is not None:
                meshes[key] = verts  # (kept while it is drawn: it moves only on a combat tick, then stays)
            if verts:
                parts.append((t, len(data) // 5, len(verts) // 5))
                data.extend(verts)
        self._meshes = meshes
        if not parts:
            return
        ctx = self.ctx
        if self.buffer is None or self.buffer.size < len(data) * 4:
            if self.buffer is not None:
                self.buffer.delete()
            self.buffer = ctx.buffer(reserve=max(4096, len(data) * 8))
            self.geometry = ctx.geometry([self.arcade.gl.BufferDescription(self.buffer, "3f 2f", ["in_pos", "in_param"])])
        self.buffer.write(data.tobytes())
        self.prog["u_vp"] = vp
        fbo = ctx.active_framebuffer
        with ctx.enabled(ctx.BLEND):
            fbo.depth_mask = False
            for t, first, count in parts:
                self.prog["u_progress"] = float(t.get("progress", 1.0))
                self.prog["u_locked"] = 1 if t.get("locked") else 0
                self.prog["u_ring"] = 1 if t.get("shape") == "ring" else 0
                self.prog["u_landed"] = 1 if t.get("landed") else 0
                self.geometry.render(self.prog, first=first, vertices=count)
                self.draw_calls += 1
            fbo.depth_mask = True

    def gl_objects(self) -> list[Any]:
        return [o for o in (self.prog, self.buffer) if o is not None]

    def release(self) -> None:
        for obj in self.gl_objects():
            obj.delete()
        self.prog = self.buffer = self.geometry = None
