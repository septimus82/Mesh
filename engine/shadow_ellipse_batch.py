"""The 2D blob, contact and AO shadow ellipses of a frame in one instanced draw (R-P2).

``arcade.draw_ellipse_filled`` costs one draw call per ellipse (1-3 per visible entity). Here every ellipse is one
instance of a triangle fan built in the vertex shader with Arcade's own maths (resources/system/shaders/shapes/ellipse/
filled_unbuffered_vs.glsl) and its own segment rule (``draw_ellipse_filled``: 6 up to 12 px, then size // 2), so the
pixels are the ones Arcade draws. Instances draw in list order, so blending composes in the same order too. The blend
state is Arcade's: BLEND on for the draw, off after, the blend function untouched.

If the GPU refuses the program or the draw, it warns once (per GL context) and draws the ellipses one by one as before,
for the rest of that context's life.
"""

from __future__ import annotations

from array import array
from typing import Any, Sequence

import engine.optional_arcade as optional_arcade
from engine.logging_tools import get_logger
from engine.swallowed_exceptions import _log_swallow

_VS = """
#version 330
uniform WindowBlock { mat4 projection; mat4 view; } window;
in vec4 in_shape;  // centre x, y; half width, half height
in vec4 in_color;  // 0-1
in float in_segments;
flat out vec4 v_color;
const float PI = 3.141592;
void main() {
    int segments = int(in_segments);
    int triangle_id = gl_VertexID / 3;
    int vertex_id = gl_VertexID % 3;
    v_color = in_color;
    if (triangle_id >= segments) {  // a smaller ellipse than the call's largest: the spare triangles collapse
        gl_Position = vec4(-2.0, -2.0, 0.0, 1.0);
        return;
    }
    vec2 positions[3] = vec2[3](
        vec2(0.0, 0.0),
        vec2(sin((float(triangle_id) + 1.0) * (PI * 2.0 / float(segments))),
             cos((float(triangle_id) + 1.0) * (PI * 2.0 / float(segments)))) * in_shape.zw,
        vec2(sin(float(triangle_id) * (PI * 2.0 / float(segments))),
             cos(float(triangle_id) * (PI * 2.0 / float(segments)))) * in_shape.zw
    );
    mat4 mvp = window.projection * window.view;
    vec4 pos = vec4(positions[vertex_id] + in_shape.xy, 0.0, 1.0);
    gl_Position = mvp * pos;
}
"""

_FS = """
#version 330
flat in vec4 v_color;
out vec4 f_color;
void main() { f_color = v_color; }
"""

_FLOATS = 9  # 4 shape, 4 colour, 1 segment count


def segments_for(width: float, height: float) -> int:
    """Arcade's segment count for an ellipse (``draw_ellipse_filled`` with num_segments=-1)."""
    size = max(width, height)
    return max(3, 6 if size <= 12 else int(size) // 2)


def _gpu_refused() -> tuple[type[BaseException], ...]:
    """What the GPU raises when it refuses a program or a buffer (a draw only with MESH_GL_CHECK=1: engine.gl_checks; as engine.surface_fx's)."""
    from pyglet.gl import GLException  # noqa: PLC0415  # only reached when GL draws

    return (optional_arcade.arcade.gl.ShaderException, GLException)


class ShadowEllipseBatch:
    """One context's program, instance buffer and geometry: built once, the buffer grown by orphaning."""

    def __init__(self, ctx: Any) -> None:
        gl = optional_arcade.arcade.gl
        self.ctx = ctx
        self.program = ctx.program(vertex_shader=_VS, fragment_shader=_FS)
        self.instances = ctx.buffer(reserve=_FLOATS * 4 * 256)
        self.geometry = ctx.geometry([gl.BufferDescription(self.instances, "4f 4f 1f",
                                                           ["in_shape", "in_color", "in_segments"], instanced=True)])

    def release(self) -> None:
        self.geometry.flush()
        self.instances.delete()
        self.program.delete()

    def draw(self, ops: Sequence[Any]) -> None:
        """Draw ``ops`` (cx, cy, width, height, 0-255 RGBA colour) under the current camera, in order."""
        data = array("f")
        most = 3
        for op in ops:
            segments = segments_for(op.width, op.height)
            most = max(most, segments)
            r, g, b, a = op.color
            data.extend((op.cx, op.cy, op.width / 2, op.height / 2, r / 255, g / 255, b / 255, a / 255, segments))
        nbytes = len(data) * 4
        while self.instances.size < nbytes:
            self.instances.orphan(size=self.instances.size * 2)
        self.instances.write(data)
        ctx = self.ctx
        ctx.enable(ctx.BLEND)
        # ponytail: every instance runs the largest ellipse's vertex count; one huge shadow makes the call pay for
        # its spare triangles on all the others. Split the call by segment count if that ever shows up.
        self.geometry.render(self.program, mode=ctx.TRIANGLES, vertices=most * 3, instances=len(ops))
        ctx.disable(ctx.BLEND)


def release(ctx: Any) -> None:
    """Free the context's batch while the context still exists (GameWindow.close, C-12); it is made again if drawn."""
    batch = getattr(ctx, "_mesh_shadow_ellipse_batch", None)
    if isinstance(batch, ShadowEllipseBatch):
        batch.release()
        ctx._mesh_shadow_ellipse_batch = False


def draw_shadow_ellipses(ops: Sequence[Any]) -> None:
    """Draw the frame's shadow ellipses: one instanced call, or one ``draw_ellipse_filled`` each where the GPU refused
    the batch."""
    if not ops:
        return
    arcade = optional_arcade.arcade
    get_window = getattr(arcade, "get_window", None)
    if getattr(arcade, "gl", None) is not None and callable(get_window):
        ctx = get_window().ctx
        # (kept on the context it belongs to: closing the window lets both go; None: the GPU refused it)
        batch = getattr(ctx, "_mesh_shadow_ellipse_batch", False)
        try:
            if batch is False:
                batch = ctx._mesh_shadow_ellipse_batch = ShadowEllipseBatch(ctx)
            if isinstance(batch, ShadowEllipseBatch):
                batch.draw(ops)
                return
        except _gpu_refused() as exc:
            # Off for this context for good (no retry on the next room load: a driver that refused the program or the
            # draw refuses it again); said once per context, as the state is set to None just below.
            _log_swallow("SHDB-001", f"engine/shadow_ellipse_batch.py: {exc}", once=True)
            get_logger(__name__).warning("[Mesh][Shadows] batched 2D shadows are off: the GPU refused them (%s: %s); "
                                         "each shadow ellipse is drawn on its own (1-3 draw calls per entity)",
                                         type(exc).__name__, exc)
            ctx._mesh_shadow_ellipse_batch = None
    draw_ellipse_filled = getattr(arcade, "draw_ellipse_filled", None)
    if draw_ellipse_filled:
        for op in ops:
            draw_ellipse_filled(op.cx, op.cy, op.width, op.height, op.color)
