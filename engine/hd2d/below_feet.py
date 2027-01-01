"""The part of a character's picture below its feet (``feet_up``, engine.physics_model.feet_line): a club swung down in front.

The renderer stands the part above the feet up as ever. An upright rest would be in the ground, so it is laid on the floor
towards the camera: each point of it moved along its own line of sight to just over the floor. In the picture nothing moves
(the rows go on straight down, pixel for pixel: a corner carries its weight, so the perspective doesn't bend them); only the
depth is the floor's, so what stands nearer hides it, a wall, a person, grass, and it reaches out over a terrace's edge. It
rises with a floor that rises towards the camera, a step at a time, and ends at the first wall or block (``World.ahead``,
asked every frame on the line from the feet's middle: floors and walls as they are now). In the air it lies level at the
feet's height. It casts no shadow and is lit as the feet are. Everything here is made in the first frame that has such a part.
"""

from __future__ import annotations

import math
from array import array
from typing import TYPE_CHECKING, Any, Callable

from engine.hd2d.placement import PIXELS_PER_METRE
from engine.physics_model import FeetLine

if TYPE_CHECKING:  # pragma: no cover - typing only
    from engine.hd2d.camera import Camera

LIFT = 0.06  # m over the floor, along the line of sight: over footprints and telegraphs
SEAM = 0.01  # m of the part above drawn again, so no row is missed between the two
Ahead = Callable[[float, float, float, float, float, float], tuple[float, float]]
FLOATS = 13
BELOW_VS = """
#version 330
uniform mat4 u_vp;
in vec4 in_pos; in vec2 in_uv; in vec4 in_flash; in vec3 in_lit; out vec2 v_uv; out vec3 v_world; out vec4 v_flash;
void main() { v_uv = in_uv; v_world = in_lit; v_flash = in_flash; gl_Position = u_vp * in_pos; }
"""


def quad(at: tuple[float, float, float], half: float, line: FeetLine, height: float, u: tuple[float, float],
         flash: tuple[float, ...], cam: Camera, stretch: float, ahead: Ahead | None) -> list[float]:
    """The part's four corners (FLOATS each; top left, top right, bottom left, bottom right), or none: nothing to be seen of
    it. ``at``: the feet (m); ``half``: half the picture's width (m); ``height``: the picture's (px); ``ahead``: World.ahead."""
    low, right, (fx, fy) = line.below / PIXELS_PER_METRE * stretch, cam.right(), cam.forward()
    x, y, z = at
    if cam.ortho:  # (every line of sight the same: a metre of it, back towards the camera)
        pitch = math.radians(cam.pitch)
        out, rise, grows = math.cos(pitch), math.sin(pitch), 0.0
    else:  # (the whole way to the eye)
        eye = cam.eye()
        out, rise, grows = (x - eye[0]) * fx + (y - eye[1]) * fy, eye[2] - z, 1.0
    if low <= 0.0 or out <= 0.0 or rise <= LIFT:  # (a camera under the floor)
        return []

    def along(down: float, tilt: float) -> float:
        """How far along its line of sight a point ``down`` m under the feet meets the floor, laid with ``tilt``."""
        return (down + LIFT) / (rise - tilt * out + down * grows)

    tilt, shown = 0.0, low
    if ahead is not None:
        reach = along(low, 0.0) * out
        tilt, wall = ahead(x, y, z, -fx, -fy, reach)
        tilt = min(tilt, 0.8 * rise / out)  # (a floor as steep as the line of sight: no further)
        if wall < reach:
            k = wall / out
            shown = min(low, (k * (rise - tilt * out) - LIFT) / (1.0 - k * grows))
            if shown <= 0.0:
                return []
    corners: list[float] = []
    share = line.below / height / low  # (of the picture, for a metre down)
    for down in (-SEAM, shown):
        k = along(down, tilt)
        weight = 1.0 / (1.0 - k * grows)
        for side, across in zip(u, (-half, half)):
            cx, cy = x + right[0] * across, y + right[1] * across
            ex, ey, ez = (eye[0] - cx, eye[1] - cy, rise + down) if grows else (-fx * out, -fy * out, rise)
            corners += ((cx + ex * k) * weight, (cy + ey * k) * weight, (z - down + ez * k) * weight, weight,
                        side, 1.0 - line.below / height + down * share, *flash, cx, cy, z + SEAM)
    return corners


class BelowFeetPass:
    """Draws a frame's parts below the feet: one program, one buffer grown as needed, a draw a picture."""

    def __init__(self, ctx: Any, arcade: Any, fragment_shader: str) -> None:
        self.ctx, self.arcade = ctx, arcade
        self.prog = ctx.program(vertex_shader=BELOW_VS, fragment_shader=fragment_shader)
        self.buffer: Any = None
        self.geometry: Any = None

    def draw(self, quads: list[tuple[Any, list[float]]], vp: tuple[float, ...], solid: bool, bind: Callable[[Any], Any]) -> int:
        """``quads``: (texture, ``quad``'s corners). ``bind``: gives a program the room's light. How many draws it was."""
        data = array("f")
        for _texture, c in quads:
            for corner in (0, 1, 2, 2, 1, 3):
                data.extend(c[corner * FLOATS:(corner + 1) * FLOATS])
        if self.buffer is None or self.buffer.size < len(data) * 4:
            if self.buffer is not None:
                self.buffer.delete()
            self.buffer = self.ctx.buffer(reserve=max(24 * FLOATS, 2 * len(data)) * 4)
            self.geometry = self.ctx.geometry([self.arcade.gl.BufferDescription(
                self.buffer, "4f 2f 4f 3f", ["in_pos", "in_uv", "in_flash", "in_lit"])])
        self.buffer.write(data.tobytes())
        self.prog["u_vp"], self.prog["u_tex"], self.prog["u_solid"] = vp, 0, int(solid)
        bind(self.prog)
        for i, (texture, _c) in enumerate(quads):
            texture.use(0)
            self.geometry.render(self.prog, first=i * 6, vertices=6)
        return len(quads)

    def gl_objects(self) -> list[Any]:
        return [o for o in (self.prog, self.buffer) if o is not None]

    def release(self) -> None:
        for obj in self.gl_objects():
            obj.delete()
        self.prog = self.buffer = self.geometry = None
