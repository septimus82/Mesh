"""The HD-2D scene renderer: depth-tested 3D structures from GLB files and the scene's own 2D sprites as upright,
camera-facing billboards, drawn through the window's own ``arcade.gl`` context (no second engine or window).

The world renders into an off-screen framebuffer with a depth attachment, then is drawn into whatever framebuffer
was active (the screen, or the post-processing target). Structures are batched statically: each instance's parts
are transformed once at load and merged into one vertex and index buffer per texture, so a village costs a few draw
calls. Sprites are batched per texture every frame. Pixel art's binary alpha is alpha-tested, so the depth buffer
alone gives correct occlusion, with no sorting.

Every surface is lit per fragment where it is in the world (``engine.hd2d.lighting``: ambient, the sun, lamps,
shadow maps); a frame is the sun's shadow pass (and, once, the lamps'), then the scene.
"""

from __future__ import annotations

import math
import weakref
from array import array
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from PIL import Image

from engine import surface_fx
from engine.environment import environment_of
from engine.gl_checks import ASK_EVERY, Drawing
from engine.hd2d.backdrop import BACKDROP_FS
from engine.hd2d.backdrop import layout as backdrop_layout
from engine.hd2d.below_feet import Ahead, BelowFeetPass
from engine.hd2d.below_feet import quad as below_quad
from engine.hd2d.bloom import BASE_HEIGHT as BLOOM_BASE_HEIGHT
from engine.hd2d.bloom import OUTPUTS, BloomPass
from engine.hd2d.camera import (  # noqa: F401  # (re-exported: the camera's old path, the same objects through TD4)
    HORIZON_MARGIN,
    KEEP_MARGIN,
    ROOM_FIT_MARGIN,
    VIEW_SCALE_ASPECT,
    VIEW_SCALE_LINES,
    Camera,
    _fit_floor,
    _look_at,
    _mul,
    _orthographic,
    _perspective,
    _shows,
    body_corners,
    fit_view,
    keep_shown,
    room_fit_fov,
    window_fov,
)
from engine.hd2d.composite import FinalComposite, final_stage, overlay_after
from engine.hd2d.dof import DofPass, blur_radius, character_band, dof_unavailable_reason, taps_for, view_depth
from engine.hd2d.glb import Model, load_glb, model_bytes
from engine.hd2d.haze import light_of
from engine.hd2d.haze import onset as haze_onset
from engine.hd2d.haze import uniforms as haze_uniforms
from engine.hd2d.lighting import LIGHTING_GLSL, Box, Lighting, lamp_head
from engine.hd2d.placement import PIXELS_PER_METRE, billboard_stretch, elevation_px, placement
from engine.hd2d.precipitation import PrecipitationMaps, key_for
from engine.hd2d.settings import MAX_LIGHTS, Hd2dSettings
from engine.hd2d.telegraph import TelegraphPass, ring_of
from engine.logging_tools import get_logger
from engine.physics_model import feet_line, feet_y
from engine.player_identity import find_player_sprite, player_tagged
from engine.sprite_shadow_model import cast_shadow_setting

logger = get_logger(__name__)

MESH_VS = """
#version 330
uniform mat4 u_vp; uniform mat4 u_model;
in vec3 in_pos; in vec3 in_nrm; in vec2 in_uv;
out vec3 v_nrm; out vec2 v_uv; out vec3 v_world;
void main() {
    vec4 w = u_model * vec4(in_pos, 1.0);
    v_nrm = mat3(u_model) * in_nrm; v_uv = in_uv; v_world = w.xyz; gl_Position = u_vp * w;
}
"""
MESH_FS = """
#version 330
uniform sampler2D u_tex;
// A glTF material's emission (engine.hd2d.glb.Material.emissive, linear; 0: none): unlit, so lamps, the sun and the
// shadows don't change it; times u_emissive_map (its emissiveTexture) when u_emissive_tex is 1 (sampled Nearest: its
// sRGB texel decoded here) or 2 (sampled Linear from an sRGB texture: decoded before filtering, as glTF means it).
uniform vec3 u_emissive; uniform int u_emissive_tex; uniform sampler2D u_emissive_map;
// A lamp's own lamp head (engine.hd2d.lighting.lamp_head, drawn on its own): its lamp's colour x intensity (linear),
// times the head's own texture (so its glass glows and its frame stays dark), added with the emission. 0: no lamp.
uniform vec3 u_glow;
// Cutaway (structures marked "cutaway", in play; u_cut_at.w > 0): not drawn when in front of the followed character
// (more than 0.2 m nearer the camera than its middle, u_cut_at.xyz) and above u_cut_floor, inside the cone from the
// camera (u_cut_eye) through the character's box: offsets across (u_cut_right) and up from the line of sight, scaled to
// the character's distance (what the picture shows; an orthographic camera, u_cut_fwd.w > 0, looks along u_cut_fwd.xyz
// and scales nothing), within u_cut_half with corners rounded by u_cut_round. The CPU twin: renderer.cutaway_cuts.
uniform int u_cut; uniform vec4 u_cut_at; uniform vec3 u_cut_eye; uniform float u_cut_floor;
uniform vec3 u_cut_right; uniform vec2 u_cut_half; uniform float u_cut_round; uniform vec4 u_cut_fwd;
in vec3 v_nrm; in vec2 v_uv; in vec3 v_world;
""" + OUTPUTS + LIGHTING_GLSL + """
void main() {
    if (u_cut == 1 && u_cut_at.w > 0.0 && v_world.z > u_cut_floor) {
        vec3 sight = u_cut_at.xyz - u_cut_eye;
        float reach = length(sight);
        bool ortho = u_cut_fwd.w > 0.0;
        vec3 dir = ortho ? u_cut_fwd.xyz : sight / reach;
        vec3 rel = v_world - u_cut_at.xyz;
        float behind = dot(rel, dir);
        if (behind < -0.2 && (ortho || reach + behind > 0.0)) {
            vec3 off = rel - dir * behind;
            vec3 up = cross(u_cut_right, dir);
            float scale = ortho ? 1.0 : reach / (reach + behind);
            vec2 q = abs(vec2(dot(off, u_cut_right), dot(off, up)) * scale) - u_cut_half + u_cut_round;
            if (length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - u_cut_round < 0.0) discard;
        }
    }
    vec4 c = texture(u_tex, v_uv);
    vec3 lit = c.rgb * light_at(v_world, normalize(v_nrm), false);
    vec3 e = vec3(0.0);  // (bloom reads it: engine.hd2d.bloom)
    if (u_emissive != vec3(0.0) || u_glow != vec3(0.0)) {  // added in linear light (the frame holds sRGB)
        e = u_emissive;
        if (u_emissive_tex == 1) {
            vec3 t = texture(u_emissive_map, v_uv).rgb;
            e *= mix(t / 12.92, pow((t + 0.055) / 1.055, vec3(2.4)), step(0.04045, t));
        } else if (u_emissive_tex == 2) {
            e *= texture(u_emissive_map, v_uv).rgb;
        }
        e += mix(c.rgb / 12.92, pow((c.rgb + 0.055) / 1.055, vec3(2.4)), step(0.04045, c.rgb)) * u_glow;
        vec3 l = clamp(lit, 0.0, 1.0);
        l = mix(l / 12.92, pow((l + 0.055) / 1.055, vec3(2.4)), step(0.04045, l)) + e;
        lit = mix(l * 12.92, 1.055 * pow(l, vec3(1.0 / 2.4)) - 0.055, step(0.0031308, l));
    }
    f_color = vec4(lit, 1.0);
    f_emit = vec4(e, 1.0);
}
"""
EMISSIVE_UNIT = 3  # the emission texture's unit (MESH_FS; the sculpted ground binds its own before its draws)
GL_SRGB8_ALPHA8 = 0x8C43
GROUND_FS = """
#version 330
// Sculpted ground (Milestone 20C): one material a texel (32 a metre), the one whose painted weight at the texel's
// centre is greatest, each weight nudged by a fixed noise of that texel's own: borders are crisp pixels along curves
// that wander a little (u_wobble; 0, hard edges, exactly along the paint), never a blend or a repeating dither.
uniform sampler2D u_tex;    // unpainted: the ground's own texture (gentle faces) or earth (steep faces)
uniform sampler2D u_mats;   // the painted materials' tiles side by side: earth, stone, mud, sand on top, then sides
uniform sampler2D u_paint;  // per corner: earth, stone, mud and sand's weights (RGBA); the rest is unpainted
uniform vec4 u_paint_at;    // the ground's origin (m), corners per metre, and 1 if any of it is painted
uniform vec4 u_paint_edge;  // the last cell's first corner (i, j) and its width (cells: the ground's edge may cut it)
uniform int u_side;         // a steep face (its uv box-mapped onto its side)
uniform float u_wobble;
in vec3 v_nrm; in vec2 v_uv; in vec3 v_world;
""" + OUTPUTS + LIGHTING_GLSL + """
float hash(ivec2 p, int m) {
    uint h = uint(p.x) * 374761393u + uint(p.y) * 668265263u + uint(m) * 2246822519u;
    h = (h ^ (h >> 13u)) * 1274126177u;
    return float(h ^ (h >> 16u)) / 4294967295.0;
}
float value(vec2 t, float across, int m) {  // smooth value noise, ``across`` texels between its points
    vec2 c = t / across;
    ivec2 i = ivec2(floor(c));
    vec2 f = fract(c);
    f = f * f * (3.0 - 2.0 * f);
    float a = mix(hash(i, m), hash(i + ivec2(1, 0), m), f.x);
    float b = mix(hash(i + ivec2(0, 1), m), hash(i + ivec2(1, 1), m), f.x);
    return mix(a, b, f.y);
}
float noise(vec2 t, int m) {  // broad bays and points, smaller bumps on them (no texel's own: stray pixels)
    return 0.65 * value(t, 9.0, m) + 0.35 * value(t, 3.0, m + 16);
}
void main() {
    vec2 texel = floor(v_uv * 32.0);
    vec4 w = vec4(0.0);
    if (u_paint_at.w > 0.5) {
        vec2 at = u_side == 1 ? v_world.xy : (texel + 0.5) / 32.0;  // (gentle: the texel's centre, so it is one)
        vec2 g = (at - u_paint_at.xy) * u_paint_at.z;  // in corners
        g = mix(g, u_paint_edge.xy + (g - u_paint_edge.xy) / u_paint_edge.zw, step(u_paint_edge.xy, g));
        w = texture(u_paint, (g + 0.5) / vec2(textureSize(u_paint, 0)));
    }
    if (u_side == 0 && u_wobble > 0.0)  // bare earth for grass along cliff tops and where gentle ground is steepest
        w.r += clamp((0.93 - normalize(v_nrm).z) * 6.0, 0.0, 1.0) * max(0.0, 1.0 - (w.r + w.g + w.b + w.a));
    float v[5] = float[5](1.0 - (w.r + w.g + w.b + w.a), w.r, w.g, w.b, w.a);
    int pick = 0;
    float best = v[0], second = -1.0;
    for (int m = 1; m <= 4; m++) {
        if (v[m] > best) { second = best; best = v[m]; pick = m; } else { second = max(second, v[m]); }
    }
    if (best - second <= u_wobble) {  // (a lead the noise can't overturn needs none worked out: most texels)
        best = v[0] + u_wobble * (noise(texel, 0) - 0.5);
        pick = 0;
        for (int m = 1; m <= 4; m++) {
            float s = v[m] + u_wobble * (noise(texel, m) - 0.5);
            if (s > best) { best = s; pick = m; }
        }
    }
    vec4 own = texture(u_tex, v_uv);
    vec4 mat = textureLod(u_mats, vec2((float(pick - 1 + 4 * u_side) + fract(v_uv.x)) / 8.0, fract(v_uv.y)), 0.0);
    vec4 c = pick == 0 ? own : mat;
    f_color = vec4(c.rgb * light_at(v_world, normalize(v_nrm), false), 1.0);
    f_emit = vec4(0.0, 0.0, 0.0, 1.0);
}
"""
SPRITE_VS = """
#version 330
uniform mat4 u_vp;
in vec3 in_pos; in vec2 in_uv; in vec4 in_flash; out vec2 v_uv; out vec3 v_world; out vec4 v_flash;
void main() { v_uv = in_uv; v_world = in_pos; v_flash = in_flash; gl_Position = u_vp * vec4(in_pos, 1.0); }
"""
SPRITE_FS = """
#version 330
uniform sampler2D u_tex; uniform int u_solid;
in vec2 v_uv; in vec3 v_world; in vec4 v_flash;  // v_flash: a hit flash's colour and amount (E27; 0 = none)
""" + OUTPUTS + LIGHTING_GLSL + """
void main() {
    vec4 c = texture(u_tex, v_uv);
    if (c.a < 0.5) discard;  // binary alpha: discard, write depth for the rest; no sorting needed
    vec3 lit = c.rgb * light_at(v_world, vec3(0.0, -1.0, 0.0), true);
    f_color = u_solid == 1 ? vec4(1.0, 0.0, 0.0, 1.0) : vec4(mix(lit, v_flash.rgb, v_flash.a), 1.0);
    f_emit = vec4(0.0, 0.0, 0.0, 1.0);
}
"""
SHADOW_FS = """
#version 330
in vec2 v_uv;
""" + OUTPUTS + """
void main() {
    float d = length(v_uv - 0.5) * 2.0; if (d > 1.0) discard;
    f_color = vec4(0.0, 0.0, 0.0, 0.35 * (1.0 - d * d)); f_emit = vec4(0.0, 0.0, 0.0, f_color.a);
}
"""
# #780: the room's effect particles (engine.particles): translucent (each its own fade), lit as the characters are,
# glowing only if asked (ParticleData.glow: a negative vertex alpha; a 2D room's never do); depth-tested, written
# without depth (Hd2dRenderer._draw_effect_particles)
PARTICLE_VS = """
#version 330
uniform mat4 u_vp;
in vec3 in_pos; in vec2 in_uv; in float in_alpha; out vec2 v_uv; out vec3 v_world; out float v_alpha;
void main() { v_uv = in_uv; v_world = in_pos; v_alpha = in_alpha; gl_Position = u_vp * vec4(in_pos, 1.0); }
"""
PARTICLE_FS = """
#version 330
uniform sampler2D u_tex;
uniform float u_additive;  // 1 while drawing additive particles (ONE, ONE: alpha is not applied by the blend)
in vec2 v_uv; in vec3 v_world; in float v_alpha;
""" + OUTPUTS + LIGHTING_GLSL + """
void main() {
    vec4 c = texture(u_tex, v_uv);
    float a = c.a * abs(v_alpha);
    if (a < 0.004) discard;
    if (v_alpha < 0.0) {  // a glowing particle (ParticleEmitter glow): unlit, and emitting as a campfire's embers do
        float fade = mix(1.0, a, u_additive);  // (an additive glow fades with its alpha too)
        f_color = vec4(c.rgb * fade, a);
        f_emit = vec4(mix(c.rgb / 12.92, pow((c.rgb + 0.055) / 1.055, vec3(2.4)), step(0.04045, c.rgb)) * fade, a);
        return;
    }
    f_color = vec4(c.rgb * light_at(v_world, vec3(0.0, -1.0, 0.0), true), a);
    f_emit = vec4(0.0, 0.0, 0.0, a);
}
"""
BLIT_VS = """
#version 330
in vec2 in_pos; out vec2 v_uv;
void main() { v_uv = in_pos * 0.5 + 0.5; gl_Position = vec4(in_pos, 0.0, 1.0); }
"""
BLIT_FS = """
#version 330
uniform sampler2D u_tex; in vec2 v_uv; out vec4 f_color;
void main() { f_color = texture(u_tex, v_uv); }
"""
LINE_VS = """
#version 330
uniform mat4 u_vp; in vec3 in_pos;
void main() { gl_Position = u_vp * vec4(in_pos, 1.0); }
"""
LINE_FS = """
#version 330
uniform vec4 u_colour; out vec4 f_color;
void main() { f_color = u_colour; }
"""
MIRRORED_CORNERS = (1, 0, 3, 2)  # an arcade Texture's _vertex_order after flip_left_right
IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
STEEP_TEXTURE = "assets/hd2d_starter/textures/dirt.png"  # sculpted ground's steep faces (Milestone 20A), if present
# What sculpted ground may be painted (Milestone 20C; engine.hd2d.terrain.MATERIALS past grass): its tile on gentle
# ground and on steep faces, and its colour should the file be missing
MATERIAL_TEXTURES = (("dirt", "dirt", (150, 116, 78)), ("stone", "stone", (124, 120, 112)),
                     ("mud", "mud", (92, 70, 50)), ("sand", "sand", (212, 188, 138)))
WOBBLE = 0.6  # soft edges: how far the noise moves a border (a share of a material's weight)
CASTER_SLOT = 16 * 16 * 6 + 4 * 16 * 6  # vertices a chunk's slot in the casters' buffer holds (cells; four skirt
# sides: a ground 16 cells across is one chunk touching both edges)


def _material_tiles(resolve: Callable[[str], Path]) -> Image.Image:
    """The painted materials' tiles side by side (32 x 32 each, one a metre): their tops, then their sides. Each from
    the project's starter kit, else (a project made before Milestone 20C) Mesh's own copy, read where it is and never
    copied into the project, else its plain colour."""
    from engine.repo_root import bundled_file  # noqa: PLC0415

    atlas = Image.new("RGBA", (32 * 2 * len(MATERIAL_TEXTURES), 32))
    for side in (0, 1):
        for k, (top, steep, colour) in enumerate(MATERIAL_TEXTURES):
            rel = f"assets/hd2d_starter/textures/{(top, steep)[side]}.png"
            tile = Image.new("RGBA", (32, 32), (*colour, 255))
            for find in (resolve, bundled_file):
                try:
                    path = find(rel)
                    if path is not None and Path(path).is_file():
                        with Image.open(path) as img:
                            tile = img.convert("RGBA").resize((32, 32), Image.Resampling.NEAREST)
                        break
                except (OSError, ValueError):  # (refused or unreadable: the next place, or its colour)
                    continue
            atlas.paste(tile, ((side * len(MATERIAL_TEXTURES) + k) * 32, 0))
    return atlas


def _gpu_refused() -> tuple[type[BaseException], ...]:
    """What the GPU raises when it refuses a program or a buffer (a campfire's: Milestone 23B)."""
    from pyglet.gl import GLException  # noqa: PLC0415

    import engine.optional_arcade as optional_arcade  # noqa: PLC0415  # the engine's one arcade import route

    return (optional_arcade.arcade.gl.ShaderException, GLException)


def _in_view(vp: list[list[float]]) -> Callable[[tuple[float, ...], tuple[float, ...]], bool]:
    """Whether a box (lo, hi: m) may be in the picture ``vp`` draws: its corners' clip-space box overlaps the screen (one
    behind the camera: maybe, drawn). A frame asks it of hundreds of boxes, so what the matrix gives is worked out once."""
    x, y, w = vp[0], vp[1], vp[3]
    # each a sum over the box's axes and a constant; its greatest over the box (or its least, for the first) is at the
    # corner its signs name: behind the camera, then past the screen's left, right, bottom and top
    behind = tuple(w)
    edges = [tuple(w[k] + s * row[k] for k in range(4)) for row in (x, y) for s in (1.0, -1.0)]

    def box_in_view(lo: tuple[float, ...], hi: tuple[float, ...]) -> bool:
        (x0, y0, z0), (x1, y1, z1) = lo, hi
        a, b, c, d = behind
        if a * (x0 if a > 0 else x1) + b * (y0 if b > 0 else y1) + c * (z0 if c > 0 else z1) + d <= 1e-6:
            return True
        for a, b, c, d in edges:
            if a * (x1 if a > 0 else x0) + b * (y1 if b > 0 else y0) + c * (z1 if c > 0 else z0) + d < 0:
                return False
        return True

    return box_in_view


def _column_major(m: list[list[float]]) -> tuple[float, ...]:
    return tuple(float(m[r][c]) for c in range(4) for r in range(4))


def _placed_box(model: Model, matrix: tuple[float, ...]) -> Box:
    """The box (m) round ``model`` placed by ``matrix`` (column-major)."""
    lo, hi = model.bounds()
    ends = [[sorted((matrix[4 * c + r] * lo[c], matrix[4 * c + r] * hi[c])) for c in range(3)] for r in range(3)]
    (x0, x1), (y0, y1), (z0, z1) = ((matrix[12 + r] + sum(e[0] for e in ends[r]), matrix[12 + r] + sum(e[1] for e in ends[r]))
                                    for r in range(3))
    return (x0, y0, z0), (x1, y1, z1)


def _linear(c: float) -> float:
    """An sRGB colour channel (0-1, as a lamp's colour is written) in linear light."""
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _is_drawn(sprite: Any) -> bool:
    """Whether a frame shows this sprite's picture at all."""
    if not getattr(sprite, "visible", True) or not getattr(sprite, "mesh_drawn", True):
        return False
    texture = getattr(sprite, "texture", None)
    return not (texture is None or getattr(texture, "image", None) is None or getattr(sprite, "alpha", 255) == 0)


def _flash_of(sprite: Any) -> tuple[float, float, float, float]:
    """The sprite's hit flash (its ``mesh_flash``: r, g, b of 0-255 and an amount of 0-1) as a vertex attribute."""
    flash = getattr(sprite, "mesh_flash", None)
    if not flash:
        return NO_FLASH
    r, g, b, k = flash
    return r / 255.0, g / 255.0, b / 255.0, max(0.0, min(1.0, float(k)))  # (the picture isn't gamma-encoded)


_placement = placement  # (the old private name: tooling and tests import it; engine.hd2d.placement owns it)


# Cutaway (structures marked "cutaway", in play): a fragment of one is not drawn when it is in front of the followed
# character and inside the cone from the camera through that character's own picture, its box grown by
# CUTAWAY_MARGIN with corners rounded by CUTAWAY_CORNER, so a roof is only opened where it would hide the character.
CUTAWAY_MARGIN = 0.25  # m round the character's box
CUTAWAY_CORNER = 0.3  # m: the opening's corner radius
CUTAWAY_FRONT = 0.2  # m: only what is at least this much nearer the camera than the character's middle is cut
CUTAWAY_FLOOR = 0.05  # m: only what is at least this much above the character's floor is cut


def _across(sprite: Any) -> tuple[float, float]:
    """The picture's u at its left and right. Mirrored by a negative width, or by its Texture (arcade's flip_left_right keeps
    the picture as it is and only notes the turned corners: a flip_x clip or object, #881); both is the picture as it is."""
    mirrored = getattr(sprite.texture, "_vertex_order", None) == MIRRORED_CORNERS
    return (1.0, 0.0) if (getattr(sprite, "scale_x", 1.0) < 0) != mirrored else (0.0, 1.0)


def _above_feet(sprite: Any) -> float:
    """How much (px) of the picture shown stands up from the feet: all of it but what is below its feet line."""
    line = feet_line(sprite)
    shown: float = abs(sprite.height)
    return shown if line is None else shown - line.below


def cutaway_box(sprite: Any, floor_m: float, pitch: float) -> tuple[tuple[float, float, float], tuple[float, float]]:
    """The followed character's box as the picture shows it: its middle (m; the upright billboard ``_sprite_quads``
    stands at its feet, stretched by 1 / cos(pitch)) and the half width and half height of the opening (m, the margin
    included). Seen along the camera's line of sight, the stretched billboard is exactly the sprite's own height."""
    stretch = billboard_stretch(pitch)
    w, h = abs(sprite.width) / PIXELS_PER_METRE, _above_feet(sprite) / PIXELS_PER_METRE
    middle = (sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE, floor_m + h * stretch / 2)
    return middle, (w / 2 + CUTAWAY_MARGIN, h / 2 + CUTAWAY_MARGIN)


def cutaway_cuts(point: tuple[float, float, float], *, eye: tuple[float, float, float],
                 middle: tuple[float, float, float], right: tuple[float, float, float], half: tuple[float, float],
                 floor_m: float, ortho: bool = False, forward: tuple[float, float, float] | None = None) -> bool:
    """Whether MESH_FS leaves the fragment at ``point`` (m) of a cutaway structure undrawn: the CPU twin of its rule
    (tests check the shader against it). ``eye`` and ``right`` (unit, horizontal): the camera's; ``middle`` and
    ``half``: cutaway_box's; ``forward`` (unit): the orthographic camera's view direction."""
    if point[2] <= floor_m + CUTAWAY_FLOOR:
        return False
    sight = [middle[i] - eye[i] for i in range(3)]
    reach = math.sqrt(sum(v * v for v in sight))
    if reach <= 0.0:
        return False
    d = list(forward) if ortho and forward is not None else [v / reach for v in sight]
    rel = [point[i] - middle[i] for i in range(3)]
    behind = sum(rel[i] * d[i] for i in range(3))  # (along the line of sight from the character's middle)
    if behind >= -CUTAWAY_FRONT or (not ortho and reach + behind <= 0.0):
        return False
    off = [rel[i] - d[i] * behind for i in range(3)]
    up = (right[1] * d[2] - right[2] * d[1], right[2] * d[0] - right[0] * d[2], right[0] * d[1] - right[1] * d[0])
    scale = 1.0 if ortho else reach / (reach + behind)  # (to the character's distance: what the picture shows)
    qx = abs(sum(off[i] * right[i] for i in range(3)) * scale) - half[0] + CUTAWAY_CORNER
    qy = abs(sum(off[i] * up[i] for i in range(3)) * scale) - half[1] + CUTAWAY_CORNER
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0)) + min(max(qx, qy), 0.0) - CUTAWAY_CORNER
    return outside < 0.0


NO_FLASH = (0.0, 0.0, 0.0, 0.0)  # (a billboard's vertex flash when it isn't flashing)
PARTICLE_NUDGE = 0.1  # m: an effect particle stands this much nearer the game's camera than its emitter's billboard


def particle_point(particle: Any, stretch: float, ground: float, floor_px: Callable[[float, float], float],
                   lift: float) -> tuple[float, float, float]:
    """Where an effect particle (engine.particles_core.ParticleData: 2D px) is drawn in the 3D world: the centre (m)
    of its picture, ``lift`` m half its height. It is a pixel of its emitter's billboard (#780): above the emitter's
    feet line (``base_y``) it rises from the emitter's floor (``base_z``), stretched as the billboard is
    (``stretch``: 1 / cos(pitch)); below it, it lies on that floor towards the camera, ``ground`` (1 / sin(pitch))
    times as far, so the game's camera shows it where the 2D map does and it never sinks into the floor. One with no
    emitter (``base_y`` None) stands on the floor where it is (``floor_px``: px from px). The game's camera looks
    north, so 2D x is the world's x. An anchored one stands PARTICLE_NUDGE m nearer the camera than its emitter's
    billboard: in it, the billboard's depth would hide it."""
    x = particle.x / PIXELS_PER_METRE
    if particle.base_y is None:
        return x, particle.y / PIXELS_PER_METRE, floor_px(particle.x, particle.y) / PIXELS_PER_METRE + lift
    dy = particle.y - particle.base_y
    floor = particle.base_z / PIXELS_PER_METRE
    if dy >= 0.0:
        return x, particle.base_y / PIXELS_PER_METRE - PARTICLE_NUDGE, floor + max(lift, dy * stretch / PIXELS_PER_METRE)
    return x, (particle.base_y + dy * ground) / PIXELS_PER_METRE - PARTICLE_NUDGE, floor + lift


@dataclass(frozen=True)
class _Batch:
    """One draw's data, ready for the GPU (immutable: shared by every load of the room)."""

    texture: tuple[str, str]  # (model, material name)
    cutaway: bool
    vertices: bytes
    indices: bytes
    spans: tuple[tuple[str, int, int], ...]  # (structure id, first index, count)
    glow: tuple[float, float, float] | None


@dataclass(frozen=True)
class _Baked:
    materials: tuple[tuple[str, int], ...]  # (model, part) of each texture, in the order they are first needed
    batches: tuple[_Batch, ...]
    triangles: int
    standing: tuple[bytes, bytes]  # every batch in one: its points (x, y, z) and indices, for the sun's shadow map


# The static batches of the rooms played last (the data, never a GPU object), least recently used out first: at most
# this much, the models they were made from included; a room over half of it isn't kept.
# (The largest known room, of 563 structures, is 40.2 MB and took 1.4 s to bake: half of this has to hold one like it.)
BAKED_BYTES = 96 * 1024 * 1024
_baked_rooms: OrderedDict[str, tuple[tuple[Model, ...], _Baked, int]] = OrderedDict()


def _baked_batches(structures: tuple[Any, ...], models: dict[str, Model],
                   heads: dict[tuple[str, int], tuple[float, float, float]]) -> _Baked:
    """``_bake``, or what it made before of the same input. All it reads is the key: every field of every structure in
    order (model, place, elevation, rotation, scale, id, cutaway), the lamp heads (their lamps' colour x intensity),
    written out (so 0.0 and -0.0 differ), and the models themselves (the same objects, kept alive here: a changed file
    is another Model, and a Model never changes)."""
    used = tuple(models[name] for name in dict.fromkeys(st.model for st in structures))
    key = repr((structures, sorted(heads.items())))
    kept = _baked_rooms.pop(key, None)
    if kept is not None and all(a is b for a, b in zip(kept[0], used)):
        _baked_rooms[key] = kept  # (used last)
        return kept[1]
    baked = _bake(structures, models, heads)
    size = (len(key) + sum(map(model_bytes, used))  # (and what Python adds for each batch and span)
            + sum(len(b.vertices) + len(b.indices) + 512 + 160 * len(b.spans) for b in baked.batches) + sum(map(len, baked.standing)))
    if size <= BAKED_BYTES // 2:
        _baked_rooms[key] = (used, baked, size)
        while sum(entry[2] for entry in _baked_rooms.values()) > BAKED_BYTES:
            _baked_rooms.popitem(last=False)
    return baked


def _bake(structures: tuple[Any, ...], models: dict[str, Model],
          heads: dict[tuple[str, int], tuple[float, float, float]]) -> _Baked:
    """Every structure's parts placed and merged, a batch per (texture, cutaway, lamp head's structure id or ""): a lamp
    head's glowing parts are drawn on their own (their glow is a uniform)."""
    merged: dict[tuple[tuple[str, str], bool, str], tuple[array, array, list[tuple[str, int, int]]]] = {}
    glows: dict[tuple[tuple[str, str], bool, str], tuple[float, float, float]] = {}
    materials: dict[tuple[str, str], tuple[str, int]] = {}
    # A part turned and scaled (not yet moved): its points' columns, and its vertices with their normals turned. Made
    # once per rotation and scale: most structures stand turned as another of their model does.
    turned: dict[tuple[str, int, str], tuple[list[list[float]], array]] = {}
    triangles = 0
    for st in structures:
        m = _placement(st.x / PIXELS_PER_METRE, st.y / PIXELS_PER_METRE, st.elevation / PIXELS_PER_METRE,
                       st.rotation, st.scale)
        turn = repr((st.rotation, st.scale))
        for number, part in enumerate(models[st.model].parts):
            texture = (st.model, part.material.name)
            materials.setdefault(texture, (st.model, number))
            key = (texture, st.cutaway, st.id if (st.id, number) in heads else "")
            if key[2]:
                glows[key] = heads[(st.id, number)]
            verts, idx, spans = merged.setdefault(key, (array("f"), array("I"), []))
            if spans and spans[-1][0] == st.id:  # (this structure's earlier part with this texture)
                spans[-1] = (st.id, spans[-1][1], spans[-1][2] + len(part.indices))
            else:
                spans.append((st.id, len(idx), len(part.indices)))
            base = len(verts) // 8
            at = (st.model, number, turn)
            if at not in turned:
                turned[at] = _turned(part.vertices, m)
            columns, vertices = turned[at]  # (its positions are written over each time; extend copies them)
            for k in range(3):
                move = m[k][3]
                vertices[k::8] = array("f", [v + move for v in columns[k]])
            verts.extend(vertices)
            idx.extend([j + base for j in part.indices])
            triangles += len(part.indices) // 3
    points, order = array("f"), array("I")
    for verts, idx, _spans in merged.values():
        base = len(points) // 3
        own = array("f", bytes(len(verts) // 8 * 12))
        for k in range(3):
            own[k::3] = verts[k::8]
        points.extend(own)
        order.extend([j + base for j in idx])
    return _Baked(tuple(materials.values()),
                  tuple(_Batch(key[0], key[1], verts.tobytes(), idx.tobytes(), tuple(spans), glows.get(key))
                        for key, (verts, idx, spans) in merged.items()), triangles, (points.tobytes(), order.tobytes()))


def _turned(v: array, m: list[list[float]]) -> tuple[list[list[float]], array]:
    """A part's points' columns (x, y, z), turned and scaled by ``m``, and its vertices with their normals turned."""
    px, py, pz, nx, ny, nz = (v[k::8] for k in range(6))
    columns = [[row[0] * x + row[1] * y + row[2] * z for x, y, z in zip(px, py, pz)] for row in m[:3]]
    a = array("f", [m[0][0] * x + m[0][1] * y for x, y in zip(nx, ny)])
    b = array("f", [m[1][0] * x + m[1][1] * y for x, y in zip(nx, ny)])
    c = array("f", [m[2][2] * z for z in nz])
    # normals were rotated (and scaled uniformly): renormalise
    lengths = [math.sqrt(x ** 2 + y ** 2 + z ** 2) or 1.0 for x, y, z in zip(a, b, c)]
    out = v[:]
    for k, normal in enumerate((a, b, c)):
        out[3 + k::8] = array("f", [n / length for n, length in zip(normal, lengths)])
    return columns, out


_Chunk = tuple[bytes, bytes, bytes, tuple[tuple[float, ...], tuple[float, ...]]]
# Sculpted grounds' chunk data (never a GPU object) of the rooms played last, least recently used out first: at most
# this much; a ground over half of it isn't kept.
TERRAIN_BYTES = 32 * 1024 * 1024
_kept_grounds: OrderedDict[tuple[str, bytes], tuple[dict[tuple[int, int], _Chunk], int]] = OrderedDict()


def _baked_chunk(terrain: Any, key: tuple[int, int]) -> _Chunk:
    """A chunk's gentle and steep faces (vertices), its shape for the casters (positions, CASTER_SLOT of them, zero past
    its own) and its box (m). Live sculpting makes its chunks here too, and the terrain gate
    (#422, CI-422A) compares its frames with recorded ones: what it costs is part of what it does."""
    gentle, steep = terrain.chunk_mesh(*key)
    points = [(d[k], d[k + 1], d[k + 2]) for d in (gentle, steep) for k in range(0, len(d), 8)]
    shape = array("f", [c for p in points[:CASTER_SLOT] for c in p])
    shape.extend([0.0] * (CASTER_SLOT * 3 - len(shape)))
    box = ((min(p[0] for p in points), min(p[1] for p in points), min(p[2] for p in points)),
           (max(p[0] for p in points), max(p[1] for p in points), max(p[2] for p in points))) \
        if points else ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0))
    return gentle.tobytes(), steep.tobytes(), shape.tobytes(), box


def _baked_chunks(terrain: Any) -> Iterator[tuple[tuple[int, int], _Chunk]]:
    """Every chunk of a ground as it is now, in order: ``_baked_chunk``'s, or what it made before of the same ground. All
    it reads is the key: the ground's place, size, base and cell (written out), the water over its border (E14a) and
    every height. (Its paint is a texture, its surfaces none of these.) Sculpting changes heights, and draws its chunks
    by ``_baked_chunk`` alone."""
    key = (repr((terrain.origin, terrain.size, terrain.base, terrain.cell, terrain.nx, terrain.ny,
                 sorted(terrain.edge_water.items()))),
           array("d", terrain.heights).tobytes())
    kept = _kept_grounds.pop(key, None)
    if kept is not None:
        _kept_grounds[key] = kept  # (used last)
        yield from kept[0].items()
        return
    cx_n, cy_n = terrain.chunk_count()
    made: dict[tuple[int, int], _Chunk] = {}
    size = len(key[1])
    for cj in range(cy_n):
        for ci in range(cx_n):
            chunk = _baked_chunk(terrain, (ci, cj))
            size += len(chunk[0]) + len(chunk[1]) + len(chunk[2])
            if size <= TERRAIN_BYTES // 2:
                made[ci, cj] = chunk
            else:
                made.clear()
            yield (ci, cj), chunk
    if size <= TERRAIN_BYTES // 2:
        _kept_grounds[key] = (made, size)
        while sum(entry[1] for entry in _kept_grounds.values()) > TERRAIN_BYTES:
            _kept_grounds.popitem(last=False)


class Hd2dRenderer:
    movers: frozenset[str] = frozenset()  # (engine.hd2d.movers: the structures that are away from their place or going)

    def __init__(self, window: Any, settings: Hd2dSettings, resolve: Callable[[str], Path], *, batched: bool = True,
                 models: dict[str, Model] | None = None, ponds: tuple[Any, ...] = ()) -> None:
        """``models``: already-read models to reuse (engine.hd2d.world.build_world's), kept as the same dict: what is
        read later (scatter models) is added to it, so the collision world reading it sees them too. ``ponds``: the
        room's ponds (engine.hd2d.river.ponds_of): the sculpted ground's skirt stops at their surface, and its rivers' (E14a)."""
        self._ponds = ponds
        import engine.optional_arcade as optional_arcade  # noqa: PLC0415  # the engine's one arcade import route

        self.models: dict[str, Model] = {} if models is None else models  # read (and validated) first: a bad file fails before GL work
        for structure in settings.structures:
            if structure.model not in self.models:
                self.models[structure.model] = load_glb(resolve(structure.model))
        self.window, self.settings, self.batched = window, settings, batched
        self._resolve = resolve
        self.arcade = optional_arcade.arcade
        self.ctx = window.ctx
        try:
            self._build(settings, resolve)
        except BaseException:  # (a texture missing, the driver refusing a buffer: free what was made, then fail)
            self._release_partial()
            raise

    def _release_partial(self) -> None:
        """Free what a construction that failed part-way made (any of it may not exist yet)."""
        for name in ("mesh_prog", "sprite_prog", "shadow_prog", "blit_prog", "line_prog", "ground_prog"):
            program = getattr(self, name, None)
            if program is not None:
                program.delete()
        made = [*getattr(self, "_buffers", []), *getattr(self, "_textures", []),
                *getattr(self, "_sprite_textures", {}).values(),
                *(b for buffers in getattr(self, "_terrain_buffers", {}).values() for b in buffers)]
        if getattr(self, "_caster_buffer", None) is not None:
            made.append(self._caster_buffer)
        for obj in made:
            obj.delete()
        for name in ("scatter", "precipitation", "water", "particles", "fire_sprites", "fire_particles",
                     "spray_particles", "_dof_pass", "telegraphs"):
            part = getattr(self, name, None)
            if part is not None:
                part.release()

    def _build(self, settings: Hd2dSettings, resolve: Callable[[str], Path]) -> None:
        """Every GPU object of the room (``__init__``'s second half: on failure, ``_release_partial``)."""
        ctx = self.ctx
        self.mesh_prog = ctx.program(vertex_shader=MESH_VS, fragment_shader=MESH_FS)
        self.sprite_prog = ctx.program(vertex_shader=SPRITE_VS, fragment_shader=SPRITE_FS)
        self.shadow_prog = ctx.program(vertex_shader=SPRITE_VS, fragment_shader=SHADOW_FS)
        self.blit_prog = ctx.program(vertex_shader=BLIT_VS, fragment_shader=BLIT_FS)
        self.line_prog = ctx.program(vertex_shader=LINE_VS, fragment_shader=LINE_FS)
        self.telegraphs: TelegraphPass | None = TelegraphPass(ctx, self.arcade)  # attack areas (engine.hd2d.telegraph)
        self.below_feet: BelowFeetPass | None = None  # what of a picture lies below its feet, once one does
        self.below_feet_error: str | None = None  # why it's off in this room, if the GPU refused it
        self.ahead: Ahead | None = None  # World.ahead (runtime)
        self.floor_at: Callable[[float, float, float], float] | None = None  # (x, y, z) m -> the floor there (runtime)
        self._lines: dict[str, list[Any]] = {}  # Mesh Studio's overlay lines: slot -> [geometry, buffer, kept data]
        self.last_vp: list[list[float]] | None = None
        self._buffers: list[Any] = []
        self._textures: list[Any] = []
        self._fbo: Any = None
        self._fbo_parts: list[Any] = []
        # A sprite picture's GL copy, held as long as its arcade Texture lives (see _sprite_texture)
        self._sprite_textures: weakref.WeakKeyDictionary[Any, Any] = weakref.WeakKeyDictionary()
        self._dynamic: tuple[Any, Any, Any] | None = None  # (geometry, vertex buffer, index buffer)
        self.triangles = 0
        self._blit = self._geometry(array("f", [-1, -1, 1, -1, -1, 1, 1, 1]), "2f", ["in_pos"], mode=ctx.TRIANGLE_STRIP)
        cam = settings.camera
        self.camera = Camera(cam.pitch, cam.fov, cam.distance, cam.ortho)
        self._aspect = 16 / 9  # the game picture's, from the last frame drawn with the game's camera
        self._camera_ready = False
        self.camera_target: Any | None = None  # followed instead of the tag's sprite when set (a net client's own avatar)
        # A cutscene's camera_focus or camera_pan (engine.cutscene_controller), over any following until it ends: the
        # spot looked at (x, y, elevation px) and the size (px) of what stood there, if a character did (a bounded room's
        # picture holds that much of the spot)
        self.look: tuple[float, float, float, tuple[float, float] | None] | None = None
        self._coming_back = False  # (from there: gliding to the followed character, not yet in the picture)
        self.draw_calls = 0
        self.static: list[tuple[Any, Any, tuple[float, ...]]] = []  # (geometry, texture, model matrix)
        # id(static draw) -> its structures' index spans (structure id, first, count), in index order: what lets a
        # lamp's shadow map leave out that lamp's own fixture (engine.hd2d.lighting.lamp_fixtures)
        self.static_spans: dict[int, list[tuple[str, int, int]]] = {}
        self.standing: tuple[Any, Any, tuple[float, ...]] | None = None  # all the batches in one draw, for the sun's shadow map
        self._cutaway: set[int] = set()  # ids of the static draws drawn with the cutaway (_build_batches)
        self._parts: dict[tuple[str, int], Any] = {}  # (model, part) -> its geometry in its own space (live drawing)
        self._materials: dict[tuple[str, str], Any] = {}
        # id(a material's texture) -> (its emission, its emission texture or None, MESH_FS's u_emissive_tex): only
        # materials that glow
        self._emission: dict[int, tuple[tuple[float, float, float], Any, int]] = {}
        self._heads: dict[tuple[str, int], tuple[float, float, float]] | None = None  # (_lamp_heads)
        self._glow: dict[int, tuple[float, float, float]] = {}  # id(static draw) -> its lamp-driven glow (lamp heads)
        self.live: dict[str, tuple[str, tuple[float, ...]]] = {}  # id -> (model, matrix)
        self._left_out: dict[str, list[tuple[Any, int, bytes]]] = {}  # a live one's (index buffer, offset, indices) in the batches
        self._live_glow: dict[int, tuple[float, float, float]] = {}  # (live_draws) id(a live draw) -> its lamp head's glow
        self._live_cutaway: set[int] = set()  # (live_draws) ids of the live draws drawn with the cutaway
        self._authored_boxes: dict[str, Box] | None = None  # (_structure_boxes)
        self.particles: Any = None  # the room's environmental particles (engine.scene_particles), if it has any
        self.fire_sprites: Any = None  # its campfires' logs and flames (engine.fire: a scatter layer, always moving)
        self.fire_particles: Any = None  # ... and their embers and smoke (engine.scene_particles.FireParticles)
        self.spray_particles: Any = None  # M17-W1: its waterfalls' spray (the same particles; made when one sprays)
        self.fire_error: str | None = None  # why they're off in this room, if the GPU refused them
        # #780: the room's effect particles (engine.particles: hit, pickup and death bursts, ParticleEmitter). Their
        # program and buffers are made the first frame that has any; why they're off, if the GPU refused them.
        self.particle_prog: Any = None
        self._particle_dynamic: tuple[Any, Any, Any] | None = None
        self.particle_draws = 0
        self.particle_error: str | None = None
        self._fire_rows: Any = None
        self._fire_z: dict[tuple[int, int], float] = {}  # (x, y) px -> the height (px) a campfire's logs stand at
        self.precipitation = PrecipitationMaps(ctx)  # where they meet the world (Milestone 18B; made when needed)
        self.weather_preview = False  # Mesh Studio's "Preview weather": draw them in its editing view too
        # The room's depth of field (engine.hd2d.dof, #460): drawn in place of the final blit when on. Its program is
        # made the first time a frame needs it. Mesh Studio's editing view shows it only while previewing
        # (``dof_preview``). A software rasteriser can't afford it: bypassed, ``dof_unavailable`` says why (a test
        # of the pass itself may set ``dof_allow_software``).
        self._dof_pass: Any = None
        self.dof_preview = False
        self.dof_allow_software = False
        self.dof_unavailable = dof_unavailable_reason(ctx)
        self.last_dof: dict[str, Any] | None = None  # the last frame's focus, band and blur (None: not drawn)
        # The final composite (engine.hd2d.composite, M17-L4-1): a pass in the blit's place reading the world's colour
        # and depth, shared by the game and Studio. It runs for the room's colour grade and vignette (settings.post,
        # engine.hd2d.post, L4-2) and its haze (settings.haze, engine.hd2d.haze, L4-3), in Studio's editing view too,
        # or its identity (``force_identity_composite``: a test/diagnostic switch, not a setting). Off (neither block,
        # or strength 0), the picture is made exactly as before and nothing is allocated; its program (and, after the
        # depth of field, its one colour target) is made the first time a frame needs it.
        self._composite: FinalComposite | None = None
        self.force_identity_composite = False
        self.composite_unavailable: str | None = None  # why it's off, if the driver refused its program or its drawing
        # The composite's and the depth of field's draws: refused, the plain blit makes the picture (_draw_final). Asked now
        # and then: 0.12 ms, at the end of a 3D frame's calls.
        self._final_drawing = Drawing(ASK_EVERY)
        self.last_stage = "blit"  # how the last frame's picture was made (engine.hd2d.composite.final_stage)
        self.last_haze: dict[str, float] | None = None  # the last frame's haze (onset, falloff, strength); None: none
        self._haze_values: tuple[Any, Any, dict[str, Any]] | None = None  # (haze, its light, its uniforms), cached
        # Bloom (settings.bloom, engine.hd2d.bloom, M17-L4-4): the world's emission, spread and added in the composite.
        # Off, nothing of it exists; its pass is made the first frame it's on and freed the first frame it's off.
        self._bloom: BloomPass | None = None
        self.bloom_unavailable: str | None = None  # why it's off on this computer (the driver refused it)
        self.last_bloom: dict[str, Any] | None = None  # the last frame's (passes, levels, base size); None: none
        # The room's backdrop (settings.backdrop, engine.hd2d.backdrop, E42): its program and picture are made the first
        # frame that has it (and again when it changes), freed when it goes. A picture that can't be read leaves the
        # sky colour, the reason kept (``backdrop_error``) and logged once.
        self._backdrop_for: Any = None  # the settings.backdrop the program and texture below were made for
        self._backdrop_gl: tuple[Any, Any] | None = None  # (program, texture)
        self.backdrop_error: str | None = None
        self.water: Any = None  # the room's puddles and ponds on the GPU (engine.water; made when it has any)
        self.water_error: str | None = None  # why they're off in this room, if the GPU refused them
        self.preview: tuple[str, tuple[float, ...]] | None = None  # a model about to be placed (Mesh Studio)
        # (engine.hd2d.movers: a structure that is away from its place is live, for as long as it is: a matrix a frame)
        self.movers = frozenset()
        # the flags any structure's show_when reads (none: the room pays nothing per frame), and the values last read
        self.gate_flags: tuple[str, ...] = tuple(sorted({n for st in settings.structures for part in st.show_when
                                                         for n in part}))
        self.gate_seen: tuple[bool, ...] | None = None
        self.hidden: frozenset[str] = self.hidden_now()  # structures whose show_when the flags don't meet: not built
        self._static_buffers: list[Any] = []
        self._build_structures(skip=self.hidden)
        self.terrain: Any = None  # the ground's sculpted heights (engine.hd2d.terrain, Milestone 20A), if it has any
        self.terrain_version = 0  # edits since loading (update_terrain): what the water's copy of the heights follows
        self._terrain_draws: dict[tuple[int, int], list[tuple[Any, Any, tuple[float, ...]]]] = {}  # chunk -> draws
        self._terrain_buffers: dict[tuple[int, int], list[Any]] = {}
        self._terrain_boxes: dict[tuple[int, int], tuple[tuple[float, ...], tuple[float, ...]]] = {}  # (lo, hi) m
        self._caster_buffer: Any = None  # the ground's shape for shadows and rain: a slot per chunk (Milestone 20B)
        self._caster_geometry: Any = None
        self.ground_prog: Any = None  # the sculpted ground's materials (Milestone 20C; made with it)
        self._paint_texture: Any = None
        self.ground = None
        if settings.ground is not None and settings.ground.terrain is not None:
            self._build_terrain(resolve)
        elif settings.ground is not None:
            self.ground = self._build_ground(resolve)
        self.scatter: Any = None  # the room's scattered decoration (engine.hd2d.scatter_layer, Milestone 20D)
        if settings.scatter:
            self.ensure_scatter(settings.scatter)
        self.lighting = Lighting(ctx, self.arcade, settings, *self.world_box())
        self.light_ease: dict[str, tuple[Any, Any, float, float]] = {}  # key: (from, to, s, s run) (set_hd2d_light)
        self.room_settings = settings  # as built: the light set_hd2d_light(reset=True) goes back to, whatever replaces .settings
        self.lighting.set_fixtures(settings.structures, self.models)  # each lamp's own lantern (lamp_fixtures)

    def world_box(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        """The room's extent in metres (structures and ground, with headroom for characters): what the sun's
        shadow map and the precipitation maps cover. Worked out once (the room's structures as loaded)."""
        if getattr(self, "_world_box", None) is None:
            self._world_box = self._measure_world_box()
        return self._world_box

    def _measure_world_box(self) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        corners: list[tuple[float, float, float]] = []
        for st in self.settings.structures:
            m = _placement(st.x / PIXELS_PER_METRE, st.y / PIXELS_PER_METRE, st.elevation / PIXELS_PER_METRE,
                           st.rotation, st.scale)
            lo, hi = self.models[st.model].bounds()
            for x in (lo[0], hi[0]):
                for y in (lo[1], hi[1]):
                    for z in (lo[2], hi[2]):
                        corners.append((m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
                                        m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
                                        m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3]))
        g = self.settings.ground
        if g is not None:
            z = g.elevation / PIXELS_PER_METRE
            corners += [(g.lo[0] / PIXELS_PER_METRE, g.lo[1] / PIXELS_PER_METRE, z),
                        (g.hi[0] / PIXELS_PER_METRE, g.hi[1] / PIXELS_PER_METRE, z)]
            if getattr(self, "terrain", None) is not None:  # its hills and hollows
                low, high = self.terrain.range_z()
                corners += [(g.lo[0] / PIXELS_PER_METRE, g.lo[1] / PIXELS_PER_METRE, low),
                            (g.hi[0] / PIXELS_PER_METRE, g.hi[1] / PIXELS_PER_METRE, high)]
        if not corners:
            corners = [(0.0, 0.0, 0.0), (1.0, 1.0, 0.0)]
        lo3 = (min(c[0] for c in corners), min(c[1] for c in corners), min(c[2] for c in corners))
        hi3 = (max(c[0] for c in corners), max(c[1] for c in corners), max(c[2] for c in corners) + 2.5)
        return lo3, hi3

    # ------------------------------------------------------------------ resources
    def _buffer(self, data: bytes) -> Any:
        buffer = self.ctx.buffer(data=data)
        self._buffers.append(buffer)
        return buffer

    def _geometry(self, data: array | bytes, fmt: str, names: list[str], indices: array | bytes | None = None,
                  mode: int | None = None) -> Any:
        ctx = self.ctx
        kwargs: dict[str, Any] = {}
        if indices is not None:
            kwargs.update(index_buffer=self._buffer(bytes(indices)), index_element_size=4)
        if mode is not None:
            kwargs["mode"] = mode
        return ctx.geometry([self.arcade.gl.BufferDescription(self._buffer(bytes(data)), fmt, names)], **kwargs)

    def _texture(self, image: Image.Image, *, nearest: bool = True, repeat: bool = False) -> Any:
        ctx = self.ctx
        filt = ctx.NEAREST if nearest else ctx.LINEAR
        texture = ctx.texture(image.size, components=4, data=image.convert("RGBA").tobytes(), filter=(filt, filt))
        texture.wrap_x = texture.wrap_y = ctx.REPEAT if repeat else ctx.CLAMP_TO_EDGE
        self._textures.append(texture)
        return texture

    def _material_texture(self, model: str, part: Any, cache: dict[tuple[str, str], Any]) -> Any:
        key = (model, part.material.name)
        if key not in cache:
            image = part.material.image or Image.new("RGBA", (1, 1), (200, 200, 200, 255))
            cache[key] = self._texture(image, nearest=part.material.nearest, repeat=part.material.repeat)
            mat = part.material
            if mat.glows:
                self._emission[id(cache[key])] = self._emission_texture(mat)
        return cache[key]

    def _emission_texture(self, mat: Any) -> tuple[tuple[float, float, float], Any, int]:
        """A glowing material's emission for the draw loop: its factor, its emission texture (each axis wrapped as its
        sampler says) and how MESH_FS reads it: Nearest as stored (decoded in the shader, 1); Linear from an sRGB
        texture, so texels are decoded before they are blended (2); no texture (0)."""
        image = mat.emissive_image
        if image is None:
            return mat.emissive, None, 0
        ctx = self.ctx
        filt = ctx.NEAREST if mat.emissive_nearest else ctx.LINEAR
        texture = ctx.texture(image.size, components=4, data=image.convert("RGBA").tobytes(), filter=(filt, filt),
                              internal_format=None if mat.emissive_nearest else GL_SRGB8_ALPHA8)
        texture.wrap_x, texture.wrap_y = mat.emissive_wrap
        self._textures.append(texture)
        return mat.emissive, texture, 1 if mat.emissive_nearest else 2

    def _build_structures(self, skip: Iterable[str] = ()) -> None:
        first = len(self._buffers)
        try:
            self._build_batches(set(skip))
        finally:  # the buffers made here are the static batch's (_rebuild_static frees and remakes them; batched only)
            self._static_buffers = self._buffers[first:] if self.batched else []
        self._left_out = {}
        self._leave_out_live()

    def _leave_out_live(self) -> None:
        """The live structures' triangles out of the batches (every index 0: nothing is drawn), and those of the ones that are
        live no more back in. Baking the room again without them stopped the picture (0.28 s with 117 structures)."""
        for sid in self._left_out.keys() - self.live.keys():
            for buffer, at, indices in self._left_out.pop(sid):
                buffer.write(indices, at)
        gone, standing = self.live.keys() - self._left_out.keys(), self.standing
        if not gone or standing is None:
            return
        base = 0  # (where this batch's indices start in ``standing``: every batch one after the other)
        for draw in self.static:
            spans = self.static_spans[id(draw)]
            for sid, first, count in spans:
                if sid in gone:
                    for buffer, at in ((draw[0].index_buffer, 4 * first), (standing[0].index_buffer, 4 * (base + first))):
                        self._left_out.setdefault(sid, []).append((buffer, at, buffer.read(4 * count, at)))
                        buffer.write(bytes(4 * count), at)
            base += sum(count for _sid, _first, count in spans)

    def _lamp_heads(self) -> dict[tuple[str, int], tuple[float, float, float]]:
        """(structure id, part index) -> the lamp-driven glow (linear RGB) of each lamp's own lamp head
        (lighting.lamp_head): its lamp's colour x intensity, summed if two lamps share a head. Only the lamps the
        room draws (settings.lights: its first MAX_LIGHTS enabled ones), with an intensity above 0. Lamps don't move
        in a renderer's life (a change of lights builds a new one): worked out once."""
        if self._heads is None:
            heads: dict[tuple[str, int], tuple[float, float, float]] = {}
            for lamp in self.settings.lights[:MAX_LIGHTS]:
                if lamp.intensity <= 0:
                    continue
                head = lamp_head((lamp.x / PIXELS_PER_METRE, lamp.y / PIXELS_PER_METRE, lamp.elevation / PIXELS_PER_METRE),
                                 self.settings.structures, self.models)
                if head is None:
                    continue
                glow = tuple(_linear(c) * lamp.intensity for c in lamp.color)
                for i in head[1]:
                    was = heads.get((head[0], i), (0.0, 0.0, 0.0))
                    heads[(head[0], i)] = (was[0] + glow[0], was[1] + glow[1], was[2] + glow[2])
            self._heads = heads
        return self._heads

    def _build_batches(self, skip: set[str] | None) -> None:
        textures = self._materials
        structures = [st for st in self.settings.structures if st.id not in (skip or set())]
        self._cutaway = set()
        self._glow = {}
        self.standing = None
        heads = self._lamp_heads()
        if not self.batched:  # one shared buffer per model part, drawn once per instance with its placement
            shared = self._parts
            for st in structures:
                matrix = _column_major(_placement(st.x / PIXELS_PER_METRE, st.y / PIXELS_PER_METRE,
                                                  st.elevation / PIXELS_PER_METRE, st.rotation, st.scale))
                for i, part in enumerate(self.models[st.model].parts):
                    if (st.model, i) not in shared:
                        shared[(st.model, i)] = self._geometry(part.vertices, "3f 3f 2f", ["in_pos", "in_nrm", "in_uv"],
                                                               part.indices)
                    self.static.append((shared[(st.model, i)], self._material_texture(st.model, part, textures), matrix))
                    self.static_spans[id(self.static[-1])] = [(st.id, 0, len(part.indices))]
                    if (st.id, i) in heads:
                        self._glow[id(self.static[-1])] = heads[(st.id, i)]
                    if st.cutaway:
                        self._cutaway.add(id(self.static[-1]))
                    self.triangles += len(part.indices) // 3
            return
        baked = _baked_batches(tuple(structures), self.models, heads)  # (the live ones too: _leave_out_live)
        for model, number in baked.materials:
            self._material_texture(model, self.models[model].parts[number], textures)
        for batch in baked.batches:
            self.static.append((self._geometry(batch.vertices, "3f 3f 2f", ["in_pos", "in_nrm", "in_uv"], batch.indices),
                                textures[batch.texture], IDENTITY))
            self.static_spans[id(self.static[-1])] = list(batch.spans)
            if batch.cutaway:
                self._cutaway.add(id(self.static[-1]))
            if batch.glow is not None:
                self._glow[id(self.static[-1])] = batch.glow
        if baked.batches:
            self.standing = (self._geometry(baked.standing[0], "3f", ["in_pos"], baked.standing[1]), None, IDENTITY)
        self.triangles += baked.triangles

    def _build_ground(self, resolve: Callable[[str], Path]) -> tuple[Any, Any]:
        g = self.settings.ground
        assert g is not None
        if g.texture:
            with Image.open(resolve(g.texture)) as img:
                texture = self._texture(img, repeat=True)
        else:
            texture = self._texture(Image.new("RGBA", (1, 1), (86, 132, 72, 255)), repeat=True)
        x0, y0 = g.lo[0] / PIXELS_PER_METRE, g.lo[1] / PIXELS_PER_METRE
        x1, y1 = g.hi[0] / PIXELS_PER_METRE, g.hi[1] / PIXELS_PER_METRE
        z = g.elevation / PIXELS_PER_METRE
        quad = array("f", [x0, y0, z, 0, 0, 1, x0, y0, x1, y0, z, 0, 0, 1, x1, y0,
                           x1, y1, z, 0, 0, 1, x1, y1, x0, y1, z, 0, 0, 1, x0, y1])
        return self._geometry(quad, "3f 3f 2f", ["in_pos", "in_nrm", "in_uv"], array("I", [0, 1, 2, 0, 2, 3])), texture

    # ------------------------------------------------------------------ sculpted ground (Milestone 20A)
    def _build_terrain(self, resolve: Callable[[str], Path]) -> None:
        from engine.hd2d.river import water_level  # noqa: PLC0415
        from engine.hd2d.terrain import Terrain  # noqa: PLC0415

        g = self.settings.ground
        assert g is not None
        self.terrain = Terrain.from_ground(g)
        self.terrain.set_edge_water(water_level(self.settings.rivers, self._ponds))
        if g.texture:
            with Image.open(resolve(g.texture)) as img:
                self._ground_texture = self._texture(img, repeat=True)
        else:
            self._ground_texture = self._texture(Image.new("RGBA", (1, 1), (86, 132, 72, 255)), repeat=True)
        try:
            with Image.open(resolve(STEEP_TEXTURE)) as img:
                dirt = img.convert("RGBA")
        except (OSError, ValueError):  # a project without the starter kit (or its path refused): plain earth
            dirt = Image.new("RGBA", (1, 1), (112, 84, 58, 255))
        self._steep_texture = self._texture(dirt, repeat=True)
        self._material_atlas = self._texture(_material_tiles(resolve))
        self._paint_texture = None  # the paint's weights, made when the ground has any (update_paint)
        if self.ground_prog is None:
            self.ground_prog = self.ctx.program(vertex_shader=MESH_VS, fragment_shader=GROUND_FS)
        cx_n, cy_n = self.terrain.chunk_count()
        # Milestone 20B: every chunk's shape in one buffer (a slot each), so the sun's shadow pass, the lamps' and the
        # rain's precipitation maps draw the whole ground in one call however many chunks it has
        self._caster_buffer = self.ctx.buffer(data=bytes(cx_n * cy_n * CASTER_SLOT * 12))
        self._caster_geometry = self.ctx.geometry([self.arcade.gl.BufferDescription(self._caster_buffer, "3f", ["in_pos"])])
        for key, baked in _baked_chunks(self.terrain):
            self._terrain_chunk(key, baked)
        if self.terrain.paint is not None:
            self.update_paint(self.terrain, (0, 0, self.terrain.nx, self.terrain.ny))

    def update_paint(self, terrain: Any, corners: tuple[int, int, int, int]) -> None:
        """The ground was painted (``Terrain.paint_dab``): the corners (i0, j0, i1, j1) are sent to the GPU again,
        only those (the ground's meshes, shadows and everything else stay as they are: paint changes no height)."""
        self.terrain = terrain
        if terrain.paint is None:
            return
        w, h = terrain.nx + 1, terrain.ny + 1
        if self._paint_texture is None:
            ctx = self.ctx
            self._paint_texture = ctx.texture((w, h), components=4, filter=(ctx.LINEAR, ctx.LINEAR))
            self._paint_texture.wrap_x = self._paint_texture.wrap_y = ctx.CLAMP_TO_EDGE
            self._textures.append(self._paint_texture)
            corners = (0, 0, w - 1, h - 1)
        i0, j0, i1, j1 = corners
        row = 4 * w
        data = b"".join(terrain.paint[j * row + 4 * i0:j * row + 4 * (i1 + 1)] for j in range(j0, j1 + 1))
        self._paint_texture.write(data, viewport=(i0, j0, i1 - i0 + 1, j1 - j0 + 1))

    def ground_height(self, x: float, y: float) -> float:
        """The ground's height (px) at (x, y) px as drawn now: the sculpted ground's, else the plain ground's."""
        if self.terrain is not None:
            h = self.terrain.height(x, y)
            if h is not None:
                return float(h)
        return float(self.settings.ground.elevation) if self.settings.ground is not None else 0.0

    def floor_px(self, x: float, y: float, z: float) -> float:
        """The floor (px) at (x, y) px nearest the level ``z`` px: the collision world's, else the ground's."""
        if self.floor_at is None:
            return self.ground_height(x, y)
        return self.floor_at(x / PIXELS_PER_METRE, y / PIXELS_PER_METRE, z / PIXELS_PER_METRE) * PIXELS_PER_METRE

    def ensure_scatter(self, scatter: dict[str, Any] | None = None) -> Any:
        """The room's scatter layer (made if it has none yet; the models it uses are read as it needs them, so a
        room of grass alone reads none: nothing of it collides)."""
        if self.scatter is None:
            from engine.hd2d.scatter_layer import ScatterLayer  # noqa: PLC0415

            self.scatter = ScatterLayer(self, scatter or {}, self.ground_height)
            self.scatter.set_motion(self.motion, self.wind)
        return self.scatter

    @property
    def motion(self) -> Any:
        from engine.hd2d.motion import OFF  # noqa: PLC0415

        return self.settings.motion or OFF

    @property
    def wind(self) -> Any:
        from engine.wind import CALM  # noqa: PLC0415

        return self.settings.wind or CALM

    @property
    def motion_time(self) -> float:
        """s: the decoration's clock (Milestone 20E): the window's presentation clock (engine.environment ``time``),
        so it runs on across a room's reloads (Studio reloads on every edit: nothing jumps)."""
        return environment_of(self.window).time

    def ensure_terrain(self) -> Any:
        """The ground's heights to sculpt live (Mesh Studio, Milestone 20B): a flat room's plain ground becomes
        sculpted ground in place, level, so a stroke can start on it. None if the room has no ground."""
        if self.terrain is None and self.settings.ground is not None:
            self._build_terrain(self._resolve)
            self.ground = None  # (its quad's buffers stay with the renderer's until it's released)
            self.terrain_version += 1
            self.lighting.invalidate()  # (sculpted ground casts, all of it; the flat ground never did)
        return self.terrain

    def _terrain_casters(self) -> list[tuple[Any, Any, tuple[float, ...]]]:
        """The sculpted ground as shadow and rain casters: one draw (positions only)."""
        return [(self._caster_geometry, None, IDENTITY)] if self._caster_geometry is not None else []

    def _terrain_chunk(self, key: tuple[int, int], baked: _Chunk | None = None) -> None:
        """(Re)make one chunk's drawing: its gentle faces (unpainted: the ground's texture) and its steep ones
        (unpainted: earth). The new buffers are made first: if the driver refuses one, the chunk keeps its old drawing
        (and nothing leaks)."""
        gentle, steep, shape, box = baked or _baked_chunk(self.terrain, key)
        draws: list[tuple[Any, Any, tuple[float, ...]]] = []
        buffers: list[Any] = []
        gl = self.arcade.gl
        try:
            for data, texture in ((gentle, self._ground_texture), (steep, self._steep_texture)):
                if not data:
                    continue
                buffer = self.ctx.buffer(data=data)
                buffers.append(buffer)
                geometry = self.ctx.geometry([gl.BufferDescription(buffer, "3f 3f 2f", ["in_pos", "in_nrm", "in_uv"])])
                draws.append((geometry, texture, IDENTITY))
        except BaseException:
            for geometry, _texture, _matrix in draws:
                geometry.flush()
            for buffer in buffers:
                buffer.delete()
            raise
        if self._caster_buffer is not None:  # its slot in the casters' buffer (unused vertices: zero, drawn as nothing)
            try:
                self._caster_buffer.write(shape, offset=self._caster_slot(key) * CASTER_SLOT * 12)
            except BaseException:
                for geometry, _texture, _matrix in draws:
                    geometry.flush()
                for buffer in buffers:
                    buffer.delete()
                raise
        self._free_terrain_chunk(key)
        self._terrain_draws[key], self._terrain_buffers[key] = draws, buffers
        self._terrain_boxes[key] = box

    def _caster_slot(self, key: tuple[int, int]) -> int:
        return int(key[1] * self.terrain.chunk_count()[0] + key[0])

    def _free_terrain_chunk(self, key: tuple[int, int]) -> None:
        for geometry, _texture, _matrix in self._terrain_draws.pop(key, []):
            geometry.flush()
        for buffer in self._terrain_buffers.pop(key, []):
            buffer.delete()

    def update_terrain(self, terrain: Any, chunks: Iterable[tuple[int, int]]) -> None:
        """The ground was sculpted (``Terrain.sculpt``): only ``chunks`` are drawn anew (and their slots in the
        casters' buffer), the rain's precipitation maps are made again when next needed, the water's copy of the
        heights follows (``terrain_version``), the room's box grows if the ground rose above it or sank below (the
        sun's shadow box with it), and lamps whose light reaches a changed chunk draw their shadow maps again."""
        self.terrain = terrain
        self.terrain_version += 1
        chunks = list(chunks)
        before = [self._terrain_boxes[k] for k in chunks if k in self._terrain_boxes]
        try:
            for key in chunks:
                self._terrain_chunk(key)
        finally:  # (a refused upload stops here: what was rebuilt stands, and rain looks at the ground afresh)
            self.precipitation.invalidate()
            self._follow_terrain(chunks, before)
            for layer in (self.scatter, self.fire_sprites):  # scatter (and campfires) stand on the ground as it is now
                if layer is None or not chunks:
                    continue
                from engine.hd2d.terrain import CHUNK  # noqa: PLC0415

                span = CHUNK * terrain.cell
                ox, oy = terrain.origin
                layer.follow_ground(ox + min(c[0] for c in chunks) * span, oy + min(c[1] for c in chunks) * span,
                                    ox + (max(c[0] for c in chunks) + 1) * span, oy + (max(c[1] for c in chunks) + 1) * span)

    def _follow_terrain(self, chunks: list[tuple[int, int]], before: list[Any]) -> None:
        """The room's box and the lamps' shadow maps after an in-place edit of the ground (``before``: the chunks'
        boxes until then: a hill gone casts no more)."""
        box = self._measure_world_box()  # (as a fresh load measures it: it grows and shrinks with the ground)
        if box != self.world_box():
            self._world_box = box
            self.lighting.set_world_box(*box)
        self.lighting.invalidate(before + [self._terrain_boxes[k] for k in chunks if k in self._terrain_boxes])

    def _ground_draws(self, vp: list[list[float]] | None = None) -> list[tuple[Any, Any, tuple[float, ...]]]:
        """The ground: the flat quad, or the sculpted ground's chunks (with ``vp``, only those in the picture)."""
        if self.terrain is not None:
            shown = _in_view(vp) if vp is not None else None
            return [d for key, draws in self._terrain_draws.items()
                    if shown is None or shown(*self._terrain_boxes[key]) for d in draws]
        return [(self.ground[0], self.ground[1], IDENTITY)] if self.ground else []

    def _target_fbo(self, size: tuple[int, int]) -> Any:
        if self._fbo is not None and tuple(self._fbo.size) == tuple(size):
            return self._fbo
        self._release_fbo()
        ctx = self.ctx
        colour, depth = ctx.texture(size, components=4), ctx.depth_texture(size)
        depth.compare_func = None  # the depth of field reads it as depth (arcade turns comparison on); tests unchanged
        self._fbo_parts = [colour, depth]
        self._fbo = ctx.framebuffer(color_attachments=[colour], depth_attachment=depth)
        return self._fbo

    def _release_fbo(self) -> None:
        if self._bloom is not None:  # (its framebuffer draws into these textures)
            self._bloom._free_world()
        if self._fbo is not None:
            self._fbo.delete()
        for part in self._fbo_parts:
            part.delete()
        self._fbo, self._fbo_parts = None, []

    def gl_objects(self) -> list[Any]:
        """Every GPU object this renderer holds right now (to check that ``release`` freed them all)."""
        light = self.lighting
        terrain = [b for bufs in self._terrain_buffers.values() for b in bufs] + [self._caster_buffer]
        objects = (list(self._buffers) + terrain + list(self._textures) + list(self._sprite_textures.values()) + list(self._fbo_parts)
                   + [self._fbo] + list(self._dynamic[1:] if self._dynamic else []) + [part[1] for part in self._lines.values()]
                   + list(self._particle_dynamic[1:] if self._particle_dynamic else []) + [self.particle_prog]
                   + [self.mesh_prog, self.sprite_prog, self.shadow_prog, self.blit_prog, self.line_prog, self.ground_prog]
                   + (self.scatter.gl_objects() if self.scatter is not None else [])
                   + (tele.gl_objects() if (tele := getattr(self, "telegraphs", None)) is not None else [])
                   + (self.below_feet.gl_objects() if self.below_feet is not None else [])
                   + list(light._targets) + [light.caster, light.lamp_caster, light.sprite_caster, light.probe_prog]
                   + (self.particles.gl_objects() if self.particles is not None else [])
                   + (self.fire_sprites.gl_objects() if self.fire_sprites is not None else [])
                   + (self.fire_particles.gl_objects() if self.fire_particles is not None else [])
                   + (self.spray_particles.gl_objects() if self.spray_particles is not None else [])
                   + self.precipitation.gl_objects() + (self.water.gl_objects() if self.water is not None else [])
                   + (self._dof_pass.gl_objects() if self._dof_pass is not None else [])
                   + (self._composite.gl_objects() if self._composite is not None else [])
                   + (self._bloom.gl_objects() if self._bloom is not None else [])
                   + list(self._backdrop_gl or ()))
        return [o for o in objects if o is not None]

    def release(self) -> None:
        """Free every GPU object this renderer made (scene change, window close)."""
        self._release_fbo()
        for slot in ("_dynamic", "_particle_dynamic"):
            dynamic = getattr(self, slot)
            if dynamic is not None:
                for buffer in dynamic[1:]:
                    buffer.delete()
                setattr(self, slot, None)
        if self.particle_prog is not None:
            self.particle_prog.delete()
            self.particle_prog = None
        for part in self._lines.values():
            part[1].delete()
        self._lines = {}
        for texture in list(self._sprite_textures.values()) + self._textures:
            texture.delete()
        for buffer in self._buffers:
            buffer.delete()
        self._buffers, self._textures, self.static, self.standing, self._left_out = [], [], [], None, {}
        self._sprite_textures = weakref.WeakKeyDictionary()
        self.static_spans, self._emission, self._glow = {}, {}, {}
        for key in list(self._terrain_draws):
            self._free_terrain_chunk(key)
        if self._caster_geometry is not None:
            self._caster_geometry.flush()
            self._caster_buffer.delete()
        self._caster_geometry = self._caster_buffer = None
        self.ground = None
        for program in (self.mesh_prog, self.sprite_prog, self.shadow_prog, self.blit_prog, self.line_prog):
            program.delete()
        if (telegraphs := getattr(self, "telegraphs", None)) is not None:
            telegraphs.release()
            self.telegraphs = None
        if self.below_feet is not None:
            self.below_feet.release()
            self.below_feet = None
        if self._dof_pass is not None:
            self._dof_pass.release()
            self._dof_pass = None
        if self._composite is not None:
            self._composite.release()
            self._composite = None
        self._free_bloom()
        self._free_backdrop()
        if self.ground_prog is not None:
            self.ground_prog.delete()
            self.ground_prog = None
        self._paint_texture = None  # (deleted with the other textures)
        for name in ("scatter", "fire_sprites", "fire_particles", "spray_particles"):
            part = getattr(self, name)
            if part is not None:
                part.release()
                setattr(self, name, None)
        self.lighting.release()
        self.set_particles(())
        self.precipitation.release()
        if self.water is not None:
            self.water.release()
            self.water = None

    def set_particles(self, effects: tuple[Any, ...],
                      bounds: tuple[float, float, float, float] | None = None) -> None:
        """The room's environmental particles (engine.scene_particles.ParticleEffect), drawn in its 3D world; none frees
        them. ``bounds``: the room's rectangle (m) they're kept inside; without one, what the room is built of (its
        structures and ground), or nowhere if it has neither."""
        if self.particles is not None:
            self.particles.release()
            self.particles = None
        self.precipitation.retain(set())  # the next frame makes the maps the new effects need
        if effects:
            from engine.scene_particles import ParticleLayer  # noqa: PLC0415

            if bounds is None and (self.settings.structures or self.settings.ground is not None):
                lo, hi = self.world_box()  # no room size given: what it's built of
                bounds = (lo[0], lo[1], hi[0], hi[1])
            self.particles = ParticleLayer(self.ctx, tuple(effects), gl=self.arcade.gl, bounds=bounds)

    def precipitation_maps(self) -> list[Any]:
        """Per particle effect, the precipitation map its fall needs (engine.hd2d.precipitation), made from the
        ground and every structure (dragged ones included; not a model being placed) if it isn't cached; None for one
        that doesn't fall or is switched off, or if the map can't be made (it falls as in Stage 18A)."""
        if self.particles is None:
            return []
        from engine.scene_particles import fall_of  # noqa: PLC0415

        every = [fall_of(e) for e in self.particles.effects]
        self.precipitation.retain({key_for(f) for f in every if f is not None})  # an effect switched off keeps its map
        falls = [f if on else None for f, on in zip(every, self.particles.enabled)]
        if not any(falls):
            return [None] * len(falls)
        lo, hi = self.world_box()
        return [self.precipitation.get(f, self._precipitation_draws, lo, hi) if f is not None else None for f in falls]

    def _precipitation_draws(self) -> list[tuple[Any, Any, tuple[float, ...]]]:
        """What a precipitation map is drawn from (only when one is made): the ground and every structure."""
        return ((self._terrain_casters() if self.terrain is not None else self._ground_draws()) + self.static
                + self._live_structure_draws())

    # ------------------------------------------------------------------ the scene's sprites
    def _sprites(self) -> list[Any]:
        scene = getattr(self.window, "scene_controller", None)
        out = []
        for sprite in list(getattr(scene, "all_sprites", None) or []):
            if _is_drawn(sprite):
                out.append(sprite)
        return out

    @staticmethod
    def elevation_of(sprite: Any) -> float:
        return elevation_px(sprite)  # (picking reads the same rule: engine.hd2d.placement)

    def sun_light(self) -> tuple[float, ...]:
        """The light (RGB, up to 1.2) the room's unlit effects take: its ambient and a share of its sun (rain, embers,
        water, footstep marks)."""
        st = self.settings
        return tuple(min(1.2, st.ambient * a + st.sun_intensity * 0.55 * max(0.0, st.sun[2]) * c)
                     for a, c in zip(st.ambient_color, st.sun_color))

    def _sprite_texture(self, texture: Any) -> Any:
        """The GL copy of an arcade Texture's picture, made once per Texture object. Keyed on the object itself, held
        weakly: a Texture that dies (a blended animation frame, a game's short-lived picture) takes its entry with it,
        so a new Texture at the same address can't be handed the dead one's picture, and the cache holds no more than
        the live Textures. The dropped GL texture is freed by arcade's context_gc queue at the next frame's flip (on
        the GL thread, never while this frame still draws it); release() frees the rest at room unload."""
        gl_texture = self._sprite_textures.get(texture)
        if gl_texture is None:
            gl_texture = self._sprite_textures[texture] = self.ctx.texture(
                texture.image.size, components=4, data=texture.image.convert("RGBA").tobytes(),
                filter=(self.ctx.NEAREST, self.ctx.NEAREST))
        return gl_texture

    @staticmethod
    def _quad(verts: array, idx: array, corners: tuple[float, ...]) -> None:
        base = len(verts) // 9
        verts.extend(corners)
        idx.extend((base, base + 1, base + 2, base + 2, base + 1, base + 3))

    def _sprite_quads(self, sprites: list[Any], shadows: bool, right: tuple[float, float, float] = (1.0, 0.0, 0.0),
                      *, stretch: float) -> tuple[array, array, list[tuple[Any, int, int]]]:
        """This frame's sprite geometry: ground shadows first (texture None), then upright billboards at each
        sprite's feet (its bottom edge on the map), facing the camera drawing the frame (``right``) and stretched
        by its 1 / cos(pitch) (``stretch``) so they keep their drawn proportions; grouped by texture as
        (texture, first index, index count) ranges."""
        verts, idx, ranges = array("f"), array("I"), []
        if shadows:
            for sprite in sprites:
                x, y = sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE
                z = self.elevation_of(sprite) / PIXELS_PER_METRE + 0.01
                r = max(0.3, abs(sprite.width) / PIXELS_PER_METRE * 0.45)
                self._quad(verts, idx, (x - r, y - r * 0.6, z, 0, 0, *NO_FLASH, x + r, y - r * 0.6, z, 1, 0, *NO_FLASH,
                                        x - r, y + r * 0.6, z, 0, 1, *NO_FLASH, x + r, y + r * 0.6, z, 1, 1, *NO_FLASH))
            ranges.append((None, 0, len(idx)))
        groups: dict[int, tuple[Any, list[Any]]] = {}
        for sprite in sprites:
            tex = self._sprite_texture(sprite.texture)
            groups.setdefault(id(tex), (tex, []))[1].append(sprite)
        for tex, members in groups.values():
            first = len(idx)
            for sprite in members:
                half = abs(sprite.width) / PIXELS_PER_METRE / 2
                up = _above_feet(sprite)
                h, foot = up / PIXELS_PER_METRE * stretch, up / abs(sprite.height) if up else 1.0
                x, y = sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE
                z = self.elevation_of(sprite) / PIXELS_PER_METRE
                u0, u1 = _across(sprite)
                rx, ry = right[0] * half, right[1] * half  # across the picture, facing the camera
                f = _flash_of(sprite)
                self._quad(verts, idx, (x - rx, y - ry, z, u0, foot, *f, x + rx, y + ry, z, u1, foot, *f,
                                        x - rx, y - ry, z + h, u0, 0.0, *f, x + rx, y + ry, z + h, u1, 0.0, *f))
            ranges.append((tex, first, len(idx) - first))
        return verts, idx, ranges

    def _draw_below_feet(self, sprites: list[Any], vp: tuple[float, ...], cam: Camera, stretch: float, solid: bool) -> None:
        """The parts of these pictures below their feet (engine.hd2d.below_feet)."""
        quads = []
        for sprite in sprites:
            line = feet_line(sprite)
            if line is None or line.below <= 0.0:
                continue
            at = (sprite.center_x / PIXELS_PER_METRE, line.stands / PIXELS_PER_METRE, self.elevation_of(sprite) / PIXELS_PER_METRE)
            corners = below_quad(at, abs(sprite.width) / PIXELS_PER_METRE / 2, line, abs(sprite.height), _across(sprite),
                                 _flash_of(sprite), cam, stretch, self.ahead)
            if corners:
                quads.append((self._sprite_texture(sprite.texture), corners))
        if not quads or self.below_feet_error:
            return
        try:
            if self.below_feet is None:
                self.below_feet = BelowFeetPass(self.ctx, self.arcade, SPRITE_FS)
            self.draw_calls += self.below_feet.draw(quads, vp, solid, self.lighting.bind)
        except _gpu_refused() as exc:
            self.below_feet_error = f"what is drawn below a character's feet: {exc}"
            logger.error("[Mesh][HD-2D] %s (it's off in this room)", self.below_feet_error)

    def _upload_dynamic(self, verts: array, idx: array, *, particles: bool = False) -> Any:
        """One reused vertex + index buffer for the moving sprites (``particles``: another for the effect particles,
        whose vertices carry their alpha too), grown (doubled) only when a frame needs more, so a frame allocates
        nothing on the GPU."""
        slot, floats = ("_particle_dynamic", 6) if particles else ("_dynamic", 9)
        dynamic = getattr(self, slot)
        need_v, need_i = len(verts) * 4, len(idx) * 4
        if dynamic is None or dynamic[1].size < need_v or dynamic[2].size < need_i:
            if dynamic is not None:
                for buffer in dynamic[1:]:
                    buffer.delete()
            vbo = self.ctx.buffer(reserve=4 * floats * max(256, len(verts) // floats * 2))  # whole vertices
            ibo = self.ctx.buffer(reserve=4 * max(384, len(idx) * 2))
            layout = (("3f 2f 1f", ["in_pos", "in_uv", "in_alpha"]) if particles
                      else ("3f 2f 4f", ["in_pos", "in_uv", "in_flash"]))
            geometry = self.ctx.geometry([self.arcade.gl.BufferDescription(vbo, *layout)],
                                         index_buffer=ibo, index_element_size=4)
            dynamic = (geometry, vbo, ibo)
            setattr(self, slot, dynamic)
        dynamic[1].write(verts.tobytes())
        dynamic[2].write(idx.tobytes())
        return dynamic[0]

    # ------------------------------------------------------------------ the room's effect particles (#780)
    def _particle_quads(self, live: list[tuple[Any, Any]], right: tuple[float, float, float], stretch: float,
                        ground: float) -> tuple[array, array, list[tuple[Any, bool, int, int]]]:
        """This frame's effect particles' geometry (engine.particles.ParticleManager.live: each with the sprite a 2D
        room draws it as, for its texture, size and alpha): a picture facing the camera at each one's
        ``particle_point``, as tall as a billboard's pixels are (``stretch``); grouped as (texture, additive, first
        index, index count), the normal ones first, then the additive (in the order a 2D room draws them)."""
        verts, idx = array("f"), array("I")
        groups: dict[tuple[int, bool], tuple[Any, bool, list[tuple[Any, Any, float]]]] = {}
        for particle, sprite in live:
            texture = getattr(sprite, "texture", None)
            alpha = float(getattr(sprite, "alpha", 255)) / 255.0
            if texture is None or getattr(texture, "image", None) is None or alpha <= 0.0 or not sprite.width:
                continue
            tex, additive = self._sprite_texture(texture), bool(particle.additive)
            groups.setdefault((id(tex), additive), (tex, additive, []))[2].append((particle, sprite, alpha))
        ranges: list[tuple[Any, bool, int, int]] = []
        for tex, additive, members in sorted(groups.values(), key=lambda group: group[1]):
            first = len(idx)
            for particle, sprite, alpha in members:
                alpha = -alpha if particle.glow else alpha  # (a negative alpha: glows; PARTICLE_FS)
                half = abs(sprite.width) / PIXELS_PER_METRE / 2
                h = abs(sprite.height) / PIXELS_PER_METRE * stretch / 2
                x, y, z = particle_point(particle, stretch, ground, self.ground_height, h)
                rx, ry = right[0] * half, right[1] * half
                base = len(verts) // 6
                verts.extend((x - rx, y - ry, z - h, 0.0, 1.0, alpha, x + rx, y + ry, z - h, 1.0, 1.0, alpha,
                              x - rx, y - ry, z + h, 0.0, 0.0, alpha, x + rx, y + ry, z + h, 1.0, 0.0, alpha))
                idx.extend((base, base + 1, base + 2, base + 2, base + 1, base + 3))
            ranges.append((tex, additive, first, len(idx) - first))
        return verts, idx, ranges

    def _draw_effect_particles(self, vp: tuple[float, ...], cam: Camera, stretch: float, fbo: Any) -> None:
        """The room's effect particles (engine.particles: hit, pickup and death bursts, ParticleEmitter's), where
        their emitters stand (particle_point): depth-tested against the world (what stands in front hides them),
        writing no depth, blended as a 2D room blends them (additive ones additively), lit as the characters are,
        before the post-processing. A draw per texture and blend."""
        self.particle_draws = 0
        manager = getattr(self.window, "particle_manager", None)
        live = manager.live() if manager is not None and self.particle_error is None else []
        if not live:
            return
        ground = 1.0 / max(0.25, math.sin(math.radians(cam.pitch)))
        verts, idx, ranges = self._particle_quads(live, cam.right(), stretch, ground)
        if not ranges:
            return
        ctx = self.ctx
        try:
            if self.particle_prog is None:
                self.particle_prog = ctx.program(vertex_shader=PARTICLE_VS, fragment_shader=PARTICLE_FS)
            prog = self.particle_prog
            prog["u_vp"], prog["u_tex"] = vp, 0
            self.lighting.bind(prog)
            geometry = self._upload_dynamic(verts, idx, particles=True)
        except _gpu_refused() as exc:
            self.particle_error = f"effect particles: {exc}"
            logger.error("[Mesh][Particles] %s (they're off in this room)", self.particle_error)
            return
        saved = ctx.blend_func
        fbo.depth_mask = False
        try:
            with ctx.enabled(ctx.BLEND):
                for texture, additive, first, count in ranges:
                    ctx.blend_func = ctx.BLEND_ADDITIVE if additive else ctx.BLEND_DEFAULT
                    prog["u_additive"] = 1.0 if additive else 0.0
                    texture.use(0)
                    geometry.render(prog, first=first, vertices=count)
                    self.particle_draws += 1
        finally:
            ctx.blend_func = saved
            fbo.depth_mask = True
        self.draw_calls += self.particle_draws

    # ------------------------------------------------------------------ structures being edited (Mesh Studio)
    def _model_draws(self, model: str, matrix: tuple[float, ...]) -> list[tuple[Any, Any, tuple[float, ...]]]:
        out = []
        for i, part in enumerate(self.models[model].parts):
            if (model, i) not in self._parts:
                self._parts[(model, i)] = self._geometry(part.vertices, "3f 3f 2f", ["in_pos", "in_nrm", "in_uv"],
                                                         part.indices)
            out.append((self._parts[(model, i)], self._material_texture(model, part, self._materials), matrix))
        return out

    def _live_structure_draws(self, owners: dict[int, tuple[str, int]] | None = None) -> list[tuple[Any, Any, tuple[float, ...]]]:
        """The live structures' draws, but for those the flags hide (``show_when``). ``owners``: id(draw) -> (structure, part)."""
        out = []
        for sid, (model, matrix) in self.live.items():
            if sid not in self.hidden:
                for i, draw in enumerate(self._model_draws(model, matrix)):
                    out.append(draw)
                    if owners is not None:
                        owners[id(draw)] = (sid, i)
        return out

    def live_draws(self) -> list[tuple[Any, Any, tuple[float, ...]]]:
        """This frame's live draws; what a lamp's own fixture, its lamp head's glow, or the cutaway's is among them (as batched ones)."""
        owners: dict[int, tuple[str, int]] = {}
        draws = self._live_structure_draws(owners)
        heads = self._lamp_heads()
        self.lighting.live_owners, self._live_glow = owners, {k: heads[v] for k, v in owners.items() if v in heads}
        cutaway = {st.id for st in self.settings.structures if st.cutaway} if owners else set()
        self._live_cutaway = {k for k, (sid, _part) in owners.items() if sid in cutaway}
        if self.preview is not None:
            draws += self._model_draws(*self.preview)
        return draws

    def set_live_ids(self, ids: Iterable[str]) -> None:
        """Make these structures live: drawn on their own, movable, left out of the batches. Mesh Studio calls it
        when a drag starts; the next load of the room (the edit committed) has them all batched."""
        ids = set(ids) | self.movers  # (a game's own live ones, and those that are moving by a ``move``)
        if ids == set(self.live) or not self.batched:
            return
        changed = ids | set(self.live)
        boxes = self._boxes_now(changed)
        kept = self.live  # (a structure that is live stays where it was put: a gate that is open, a game's own cart)
        self.live = {st.id: kept.get(st.id) or (st.model, _column_major(_placement(
            st.x / PIXELS_PER_METRE, st.y / PIXELS_PER_METRE, st.elevation / PIXELS_PER_METRE, st.rotation, st.scale)))
                     for st in self.settings.structures if st.id in ids}
        self._leave_out_live()
        self.lighting.invalidate(boxes + self._boxes_now(changed))
        self.precipitation.invalidate()

    def gate_snapshot(self) -> tuple[bool, ...] | None:
        """The flags the structures' ``show_when`` read, as they are now (None: no flags to read, all shown)."""
        from engine.hd2d.runtime import flag_reader  # noqa: PLC0415

        get_flag = flag_reader(self.window)
        return None if get_flag is None else tuple(bool(get_flag(name, False)) for name in self.gate_flags)

    def hidden_now(self) -> frozenset[str]:
        """The structures whose ``show_when`` the flags don't meet now (none where none has one); notes the flags it
        read (``gate_seen``), so a tick where they are the same need not ask again."""
        if not self.gate_flags:
            return frozenset()
        self.gate_seen = self.gate_snapshot()
        from engine.hd2d.runtime import flag_reader  # noqa: PLC0415

        get_flag = flag_reader(self.window)
        return frozenset(st.id for st in self.settings.structures if not st.shown(get_flag))

    def set_hidden_ids(self, ids: frozenset[str]) -> None:
        """Draw without these structures (batched again, from what an earlier room state baked if it is the same)."""
        if ids != self.hidden:
            changed, self.hidden = ids ^ self.hidden, ids
            self._rebuild_static(self._boxes_now(changed))

    def _structure_boxes(self) -> dict[str, Box]:
        """Each structure's box (m) where the room has it (worked out once)."""
        if self._authored_boxes is None:
            self._authored_boxes = {st.id: _placed_box(self.models[st.model], _column_major(_placement(
                st.x / PIXELS_PER_METRE, st.y / PIXELS_PER_METRE, st.elevation / PIXELS_PER_METRE, st.rotation, st.scale)))
                for st in self.settings.structures}
        return self._authored_boxes

    def _standing_in_view(self, vp: list[list[float]]) -> list[tuple[Any, Any, tuple[float, ...]]]:
        """The static batches with a structure in the picture ``vp`` draws. (For the picture only: a lamp or the sun sees others.)
        Unbatched, all of them: that renderer is what the batches' picture is compared with."""
        if not self.batched:
            return self.static
        shown = _in_view(vp)
        seen = {sid for sid, box in self._structure_boxes().items() if sid not in self.live and shown(*box)}
        return [draw for draw in self.static if any(sid in seen for sid, _first, _count in self.static_spans[id(draw)])]

    def _boxes_now(self, ids: Iterable[str]) -> list[Box]:
        """The boxes (m) of these structures where they are now: a live one's, where it was moved."""
        placed = self._structure_boxes()
        return [_placed_box(self.models[self.live[sid][0]], self.live[sid][1]) if sid in self.live else placed[sid]
                for sid in ids if sid in self.live or sid in placed]

    def _caster_boxes(self, live: list[tuple[Any, Any, tuple[float, ...]]],
                      scatter: list[tuple[Any, Any, tuple[float, ...]]]) -> dict[Any, Box]:
        """``Lighting.render_shadows``'s boxes: the structures' by id, and by id(draw) those of this frame's ``live``
        draws and ``scatter`` casters. (The sculpted ground has none: it is one draw, under every lamp.)"""
        boxes: dict[Any, Box] = dict(self._structure_boxes())
        at = {id(matrix): _placed_box(self.models[model], matrix)  # (a live draw holds its structure's matrix itself)
              for model, matrix in [*self.live.values(), *([self.preview] if self.preview is not None else [])]}
        boxes.update((id(draw), at[id(draw[2])]) for draw in live)
        if self.scatter is not None:
            boxes.update((id(draw), box) for draw, box in zip(scatter, self.scatter.caster_boxes()))
        return boxes

    def _rebuild_static(self, boxes: Iterable[Box]) -> None:
        """Batch the structures again; ``boxes`` (m): of those that come or go, before and now."""
        for buffer in self._static_buffers:
            buffer.delete()
        gone = {id(b) for b in self._static_buffers}
        self._buffers = [b for b in self._buffers if id(b) not in gone]
        self.static, self.static_spans, self.triangles = [], {}, 0
        self._build_structures(skip=self.hidden)
        self.lighting.invalidate(boxes)
        self.precipitation.invalidate()

    def set_live(self, structure_id: str, x: float, y: float, elevation: float, rotation: float, scale: float) -> None:
        """Move a live structure (px, degrees) for this and later frames; its shadows follow."""
        model, was = self.live[structure_id]
        matrix = _column_major(_placement(x / PIXELS_PER_METRE, y / PIXELS_PER_METRE, elevation / PIXELS_PER_METRE,
                                          rotation, scale))
        if matrix == was:  # (a game may say so every frame of something at rest: every shadow stands)
            return
        self.live[structure_id] = (model, matrix)
        self.lighting.invalidate(_placed_box(self.models[model], m) for m in (was, matrix))
        self.precipitation.invalidate()  # rain falls on it where it is now

    def set_preview(self, model: str | None, x: float = 0.0, y: float = 0.0, elevation: float = 0.0,
                    rotation: float = 0.0, scale: float = 1.0) -> None:
        """Show ``model`` (already read into ``models``) where it would be placed, or nothing (None)."""
        was, self.preview = self.preview, None if model is None else (model, _column_major(_placement(
            x / PIXELS_PER_METRE, y / PIXELS_PER_METRE, elevation / PIXELS_PER_METRE, rotation, scale)))
        if self.preview != was:
            self.lighting.invalidate(_placed_box(self.models[p[0]], p[1]) for p in (was, self.preview) if p is not None)

    # ------------------------------------------------------------------ overlay lines (Mesh Studio)
    def draw_lines(self, vp: tuple[float, ...], points: list[tuple[float, float, float]],
                   colour: tuple[float, float, float, float], *, through: bool = False, packed: Any = None) -> None:
        """Line segments (pairs of world points, metres) in one colour, depth-tested unless ``through``. ``packed``:
        the points already as an ``array("f")`` (x, y, z each), for a caller that keeps them between frames."""
        data = packed if packed is not None else array("f", [c for p in points for c in p])
        if not data:
            return
        ctx = self.ctx
        slot = "packed" if packed is not None else "points"  # (a kept grid has its own buffer: uploaded once)
        part = self._lines.get(slot)
        if part is None or part[1].size < len(data) * 4:
            if part is not None:
                part[1].delete()
            buffer = ctx.buffer(reserve=12 * max(256, len(data) // 3 * 2))
            part = self._lines[slot] = [
                ctx.geometry([self.arcade.gl.BufferDescription(buffer, "3f", ["in_pos"])], mode=ctx.LINES), buffer, None]
        if part[2] is not data:
            part[1].write(data.tobytes())
            part[2] = packed
        self.line_prog["u_vp"] = vp
        self.line_prog["u_colour"] = colour
        if through:
            ctx.disable(ctx.DEPTH_TEST)
        with ctx.enabled(ctx.BLEND):  # faint lines are see-through
            part[0].render(self.line_prog, vertices=len(data) // 3)
        if through:
            ctx.enable(ctx.DEPTH_TEST)

    # ------------------------------------------------------------------ per frame
    def followed(self) -> Any | None:
        target = self.camera_target
        if target is not None:
            scene = getattr(self.window, "scene_controller", None)
            if any(s is target for s in getattr(scene, "all_sprites", None) or ()):  # (gone from the scene: the tag's)
                return target
        tag = self.settings.camera.follow
        if player_tagged(tag):  # (the default "player": the game's player, never a peer's avatar; drawn, as any tag's)
            player = find_player_sprite(getattr(self.window, "scene_controller", None))
            return player if player is not None and any(s is player for s in self._sprites()) else None
        for sprite in self._sprites():
            if getattr(sprite, "mesh_tag", None) == tag:
                return sprite
        return None

    def _bind_cutaway(self, program: Any, game_camera: Camera | None) -> None:
        """The cutaway's line of sight: the game's camera to its followed character (none in Mesh Studio, or when no
        structure is marked cutaway), if that is drawn: a camera_target nobody sees (a story scene's mark) opens nothing."""
        sprite = self.followed() if game_camera is not None and (self._cutaway or self._live_cutaway) else None
        if sprite is None or game_camera is None or not _is_drawn(sprite):
            program["u_cut_at"] = (0.0, 0.0, 0.0, 0.0)
            return
        floor = self.elevation_of(sprite) / PIXELS_PER_METRE
        middle, half = cutaway_box(sprite, floor, game_camera.pitch)
        eye = game_camera.eye()
        program["u_cut_at"] = (*middle, 1.0)  # (w: on)
        program["u_cut_eye"] = eye
        program["u_cut_floor"] = floor + CUTAWAY_FLOOR
        program["u_cut_right"] = game_camera.right()
        program["u_cut_half"] = half
        program["u_cut_round"] = CUTAWAY_CORNER
        if game_camera.ortho:  # (looking along the line from its eye to its target, every ray parallel)
            look = [game_camera.target[i] - eye[i] for i in range(3)]
            n = math.sqrt(sum(v * v for v in look)) or 1.0
            program["u_cut_fwd"] = (look[0] / n, look[1] / n, look[2] / n, 1.0)
        else:
            program["u_cut_fwd"] = (0.0, 0.0, 0.0, 0.0)

    def _body(self, sprite: Any) -> list[tuple[float, float, float]]:
        """``sprite``'s billboard corners (m) as the game's camera draws it: feet and head (body_corners)."""
        line = feet_line(sprite)  # (one with a feet line: its resting picture, so no blow moves the camera)
        width, height = (line.rest[0], line.rest[1] - line.rest_below) if line else (abs(sprite.width), abs(sprite.height))
        return body_corners(sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE,
                            self.elevation_of(sprite) / PIXELS_PER_METRE, width / PIXELS_PER_METRE,
                            height / PIXELS_PER_METRE, self.camera)

    def looking_at(self) -> tuple[float, float, float]:
        """The spot (x, y, elevation px) the game's camera looks at now: where a character it followed would stand."""
        x, y, z = self.camera.target
        return x * PIXELS_PER_METRE, y * PIXELS_PER_METRE, (z - self.settings.camera.height) * PIXELS_PER_METRE

    def update(self, delta_time: float) -> None:
        look = getattr(self, "look", None)
        sprite = self.followed() if look is None else None
        if look is not None:
            at = look[:3]
        elif sprite is not None:
            at = (sprite.center_x, feet_y(sprite), self.elevation_of(sprite))
        else:
            return
        cam = self.settings.camera
        goal = (at[0] / PIXELS_PER_METRE, at[1] / PIXELS_PER_METRE, at[2] / PIXELS_PER_METRE + cam.height)
        body: list[tuple[float, float, float]] = []  # what of the character must stay in the picture (bounded rooms)
        if cam.bounds is not None:
            if sprite is not None:
                body = self._body(sprite)
            elif look is not None and look[3] is not None:
                (x, y, z), (width, height) = at, look[3]
                body = body_corners(x / PIXELS_PER_METRE, y / PIXELS_PER_METRE, z / PIXELS_PER_METRE,
                                    width / PIXELS_PER_METRE, height / PIXELS_PER_METRE, self.camera)
            ground = self.settings.ground
            floor = ground.elevation / PIXELS_PER_METRE if ground is not None else goal[2] - cam.height
            x0, y0, x1, y1 = (v / PIXELS_PER_METRE for v in cam.bounds)
            goal = fit_view(self.camera, goal, floor, (x0, y0, x1, y1), self._aspect, keep=body,
                            room_fov=self.camera.fit_fov)
        if look is not None or not self._camera_ready:  # (a cutscene times its own moves)
            self.camera.target, self._camera_ready, self._coming_back = goal, True, look is not None
            return
        k = 1.0 - math.exp(-8.0 * max(0.0, delta_time))  # smooth follow, frame-rate independent
        t = self.camera.target
        smooth = (t[0] + (goal[0] - t[0]) * k, t[1] + (goal[1] - t[1]) * k, t[2] + (goal[2] - t[2]) * k)
        # A bounded room's lagging follow keeps the character in the picture too; an unbounded room's simply follows
        shown = keep_shown(self.camera, smooth, goal, body, self._aspect)
        self._coming_back = getattr(self, "_coming_back", False) and shown != smooth  # (after a cutscene: glides back, no jump to them)
        self.camera.target = smooth if self._coming_back else shown

    def draw(self, *, solid: Any | None = None, read: bool = False, camera: Camera | None = None,
             viewport: tuple[int, int, int, int] | None = None, overlay: Callable[[tuple[float, ...]], None] | None = None,
             read_final: bool = False) -> Any:
        """Draw the world into the active framebuffer. ``solid``: draw only that sprite, flat red, against the
        world's depth (for measuring what of it is visible); ``read``: return the rendered pixels (RGB bytes).
        Mesh Studio's editing view passes its own ``camera``, the ``viewport`` (x, y, w, h) of its canvas, and an
        ``overlay`` drawn in the world with its depth (selection boxes, the grid); the game's camera is untouched.
        (``read`` returns the world as drawn, before the room's depth of field and the final composite.)
        ``read_final``: return instead the picture as it landed in the active framebuffer (its ``viewport``): the
        world after the blit, the depth of field or the composite (engine.hd2d.composite), RGB bytes, rows bottom-up,
        read before Studio's lines are drawn over it when they are drawn after it (the depth of field, the composite;
        with the plain blit they're drawn into the world first). Nothing drawn after this call (Mesh's HUD, Studio's
        panels) can be in it. For tests and captures."""
        if read and read_final:
            raise ValueError("draw(): read (the world before the composite) or read_final (the picture), not both")
        ctx = self.ctx
        self.last_dof = None
        previous = ctx.active_framebuffer
        size = (int(viewport[2]), int(viewport[3])) if viewport else (int(previous.size[0]), int(previous.size[1]))
        fbo = self._target_fbo(size)
        if camera is None:
            self._set_game_lens(size[1])
        if camera is None and not self._camera_ready:
            self.update(0.0)
        cam = camera or self.camera
        if camera is None:
            self._aspect = size[0] / max(1, size[1])
        self.last_vp = cam.view_projection(size[0] / max(1, size[1]))
        vp = _column_major(self.last_vp)
        self.draw_calls = 0
        ctx.disable(ctx.CULL_FACE)
        lighting = self.lighting
        # This frame's characters first: the sun's shadow pass needs them before the scene is drawn. With real
        # shadows on, no painted blob under them (their shadows fall from the sun); off, Stage 2's soft blob.
        sprites = [solid] if solid is not None else self._sprites()
        # billboards stand up for the camera drawing this frame: its right, and its pitch's stretch (#485)
        stretch = billboard_stretch(cam.pitch)
        # (last, out of the sun's shadow pass: what is set to cast no shadow, #375)
        silent = [s for s in sprites if lighting.enabled
                  and cast_shadow_setting(getattr(s, "mesh_entity_data", None)) is False]
        verts, idx, casting = self._sprite_quads([s for s in sprites if s not in silent] if silent else sprites,
                                                 shadows=solid is None and not lighting.enabled, right=cam.right(),
                                                 stretch=stretch)
        ranges = casting
        if silent:
            more_verts, more_idx, more = self._sprite_quads(silent, shadows=False, right=cam.right(), stretch=stretch)
            ranges = casting + [(texture, len(idx) + first, count) for texture, first, count in more]
            base = len(verts) // 9
            verts.extend(more_verts)
            idx.extend(base + i for i in more_idx)
        geometry_sprites = self._upload_dynamic(verts, idx) if sprites else None
        live = self.live_draws()
        if solid is None:  # the flat ground receives, never casts; sculpted ground's hills cast too
            strewn = self.scatter.casters() if self.scatter is not None else []
            casters = self.static + live + (self._terrain_casters() if self.terrain is not None else []) + strewn
            scatter = self.scatter
            extra = (None if scatter is None or not scatter.cast_quads else  # (trees' canopies, as they sway)
                     lambda sun_vp: scatter.draw_casters(sun_vp, self.motion_time, cam.right(), stretch))
            lighting.render_shadows(casters, geometry_sprites, casting, extra=extra, spans=self.static_spans,
                                    boxes=lambda: self._caster_boxes(live, strewn), standing=self.standing)
        weather = self.particles is not None and solid is None and (camera is None or self.weather_preview)
        maps = self.precipitation_maps() if weather else []  # before the frame's target is in use: cached, mostly
        bloom = self._bloom_frame() if solid is None else None  # (off: anything it held is freed)
        world = bloom[1] if bloom is not None else fbo  # with bloom: the same colour and depth, and the emission
        world.use()
        world.clear(color=(*(round(c * 255) for c in self.settings.sky), 255), depth=1.0)
        if bloom is not None:
            bloom[0].clear_emission()
        if solid is None:
            self._draw_backdrop(cam, size[0] / max(1, size[1]))
        ctx.enable(ctx.DEPTH_TEST)
        fires = self._fires(cam.target) if solid is None else []
        mp = self.mesh_prog
        mp["u_vp"] = vp
        mp["u_tex"] = 0
        lighting.bind(mp)
        ground_draws = self._ground_draws(self.last_vp)
        if self.terrain is not None:  # sculpted ground: its own program (its materials)
            self._draw_terrain(ground_draws, vp)
            ground_draws = []
        statics = ground_draws + self._standing_in_view(self.last_vp) + live + (
            self.scatter.statics(self.last_vp, _in_view) if self.scatter is not None else [])
        self._bind_cutaway(mp, cam if camera is None else None)
        mp["u_emissive"], mp["u_emissive_tex"], mp["u_emissive_map"] = (0.0, 0.0, 0.0), 0, EMISSIVE_UNIT
        mp["u_glow"] = (0.0, 0.0, 0.0)
        emission, glowing, lamp_glows, lamp_glowing = self._emission, None, self._glow, None
        for draw in statics:
            geometry, texture, matrix = draw
            mp["u_cut"] = 1 if id(draw) in self._cutaway or id(draw) in self._live_cutaway else 0
            mp["u_model"] = matrix
            glow = emission.get(id(texture))
            if glow is not glowing:  # (statics are batched per material: this changes a few times a frame)
                mp["u_emissive"] = glow[0] if glow else (0.0, 0.0, 0.0)
                mp["u_emissive_tex"] = glow[2] if glow else 0
                glowing = glow
            if glow and glow[1] is not None:
                glow[1].use(EMISSIVE_UNIT)
            lamp_glow = lamp_glows.get(id(draw)) or self._live_glow.get(id(draw))
            if lamp_glow is not lamp_glowing:  # (a lamp head: a draw of its own)
                mp["u_glow"] = lamp_glow or (0.0, 0.0, 0.0)
                lamp_glowing = lamp_glow
            texture.use(0)
            geometry.render(mp)
            self.draw_calls += 1
        if self.scatter is not None and solid is None:  # grass, flowers, bushes, reeds: billboards, a draw a chunk
            self.scatter.draw_sprites(vp, self.last_vp, cam.target, cam.right(), stretch, lighting, _in_view,
                                      self.motion_time)
            self.draw_calls += self.scatter.draw_calls
        if fires and self.fire_sprites is not None:  # campfires' logs and flames: depth-tested as the decoration
            self.fire_sprites.draw_sprites(vp, self.last_vp, cam.target, cam.right(), stretch, lighting, _in_view,
                                           self.motion_time)
            self.draw_calls += self.fire_sprites.draw_calls
        if solid is not None:  # keep the depth, clear the colour
            fbo.depth_mask = False
            fbo.clear(color=(0, 0, 0, 255))
            fbo.depth_mask = True
        sp = self.sprite_prog
        sp["u_vp"] = vp
        sp["u_tex"] = 0
        sp["u_solid"] = 1 if solid is not None else 0
        lighting.bind(sp)
        self.shadow_prog["u_vp"] = vp
        if solid is None:  # footprints (engine.surface_fx): on the floors, under the characters drawn next
            self.draw_calls += surface_fx.draw_3d(self.window, vp, "prints", right=cam.right(), light=self.sun_light())
        if solid is None and self.telegraphs is not None:  # attack areas on the ground (over prints), under the characters
            scene = getattr(self.window, "scene_controller", None)  # (every shown attacker: its picture may be hidden)
            shown = [s for s in list(getattr(scene, "all_sprites", None) or []) if getattr(s, "visible", True)]
            marks = [t for s in shown if isinstance(t := getattr(s, "mesh_telegraph", None), dict)]
            marks += [ring_of(s, self.elevation_of(s) / PIXELS_PER_METRE) for s in shown
                      if getattr(s, "mesh_target_mark", None) is True]  # the player's target (its picture may be hidden too)
            self.telegraphs.draw(vp, marks, self.floor_at)
            self.draw_calls += self.telegraphs.draw_calls
        if geometry_sprites is not None:
            geometry = geometry_sprites
            for texture, first, count in ranges:
                if texture is None:  # soft shadows: blended, no depth writes
                    with ctx.enabled(ctx.BLEND):
                        fbo.depth_mask = False
                        geometry.render(self.shadow_prog, first=first, vertices=count)
                        fbo.depth_mask = True
                else:
                    texture.use(0)
                    geometry.render(sp, first=first, vertices=count)
                self.draw_calls += 1
            self._draw_below_feet(sprites, vp, cam, stretch, solid is not None)
        if solid is None:  # ... and the dust they kick up, in front of and behind them
            self.draw_calls += surface_fx.draw_3d(self.window, vp, "puffs")
        self._draw_water(vp, cam, world, weather, maps, solid)
        if weather:  # the game's view (or Studio's, previewing): falling in its world, landing on it
            ground = self.settings.ground.elevation / PIXELS_PER_METRE if self.settings.ground is not None else 0.0
            light = self.sun_light()
            spread = (self.view_spread(camera is None, across=True), self.view_spread(camera is None))
            self.particles.draw_3d(vp, cam, ground, light, world, maps, spread=spread)
            self.draw_calls += self.particles.draw_calls
        elif self.particles is not None:
            self.particles.draw_calls = 0  # not drawn in this view (Studio, not previewing)
        if fires:  # their embers and smoke, in Studio's view too (a fire is part of the room, not its weather)
            self._draw_fire_particles(fires, vp, cam, world)
        if solid is None and camera is None:  # #780: hit, pickup and death bursts, emitters (Studio's editing view:
            self._draw_effect_particles(vp, cam, stretch, world)  # ... none, as its 2D view draws none)
        else:
            self.particle_draws = 0
        dof = self._dof_frame(cam, camera is None, size) if solid is None else None
        post = self.settings.post if solid is None else None
        grading = post is not None and post.active
        haze = self.settings.haze if solid is None else None
        hazing = haze is not None and haze.active
        self.last_haze = None
        self.last_bloom = None
        composite = (self._final_composite() if solid is None and (grading or hazing or bloom is not None
                                                                   or self.force_identity_composite) else None)
        if composite is not None and hazing:
            composite.frame(self._haze_onset(haze, cam, camera is None), cam.ortho)
        stage = self.last_stage = final_stage(dof=dof is not None, composite=composite is not None)
        lines_after = overlay is not None and solid is None and overlay_after(stage)
        if overlay is not None and solid is None and not lines_after:
            overlay(vp)
        ctx.disable(ctx.DEPTH_TEST)
        pixels = fbo.read(components=3) if read else None
        glow = self._bloom_render(bloom, cam, camera is None) if bloom is not None else None  # (None: refused now)
        if composite is not None:  # (its uniforms set only when the room's settings change)
            composite.configure(post if grading else None, self._haze_uniforms(haze) if hazing else None,
                                self.settings.bloom.values.strength if glow is not None else 0.0)
        previous.use()
        self._fbo_parts[0].use(0)
        if (composite is None and dof is None) or not self._draw_final(composite, dof, glow, cam, previous, viewport, size):
            with ctx.enabled_only():
                if viewport:
                    full = ctx.viewport
                    ctx.viewport = viewport
                    self._blit.render(self.blit_prog)
                    ctx.viewport = full
                else:
                    self._blit.render(self.blit_prog)
        if read_final:
            pixels = previous.read(viewport=tuple(int(v) for v in viewport) if viewport else (0, 0, *size), components=3)
        if lines_after and overlay is not None:  # Studio's lines over the picture, sharp (_overlay_after)
            self._overlay_after(fbo, previous, overlay, vp, viewport)
        return pixels

    def _draw_final(self, composite: FinalComposite | None, dof: dict[str, Any] | None, glow: Any, cam: Camera,
                    target: Any, viewport: tuple[int, int, int, int] | None, size: tuple[int, int]) -> bool:
        """The picture into ``target`` by the composite, after the depth of field when that runs (no copy between), or by
        the depth of field alone. False: the driver refused it, and the plain blit is to draw. The composite is off then
        (the depth of field too if it is refused by itself, asked in the next frame), said."""
        ctx, full = self.ctx, self.ctx.viewport
        try:
            with self._final_drawing:
                if composite is None:
                    assert dof is not None
                    self._composite_dof(dof, cam, viewport)
                    return True
                colour = self._fbo_parts[0]
                if dof is not None:
                    chain, colour = composite.chain_target(size)
                    chain.use()
                    self._composite_dof(dof, cam, None)
                    target.use()
                with ctx.enabled_only():
                    if viewport:
                        ctx.viewport = viewport
                    composite.render(self._blit, colour, self._fbo_parts[1], glow)
                    if viewport:
                        ctx.viewport = full
            return True
        except _gpu_refused() + (ValueError,) as exc:  # (ValueError: a framebuffer the driver won't complete)
            target.use()
            ctx.viewport = full
            self._fbo_parts[0].use(0)
            why = f"off on this computer: the graphics driver refused it ({exc})"
            if composite is not None:
                said = self.composite_unavailable = f"the final composite is {why}"
                self._composite = None
                composite.release()
            else:
                said = self.dof_unavailable = f"depth of field is {why}"
            logger.error("[Mesh][HD-2D] %s", said)
            self.last_dof, self.last_stage = None, "blit"
            return False

    def _backdrop_frame(self) -> tuple[Any, Any] | None:
        """The backdrop's (program, texture) for the room's settings now, made (or remade) when they changed; None: off,
        or its picture can't be used (the sky colour; ``backdrop_error`` says why)."""
        want = self.settings.backdrop
        if want == self._backdrop_for:
            return self._backdrop_gl
        self._free_backdrop()
        self._backdrop_for, self.backdrop_error = want, None
        if want is None:
            return None
        from engine.hd2d.settings import Hd2dSettingsError  # noqa: PLC0415

        ctx = self.ctx
        made: list[Any] = []  # (what a failure part-way frees: nothing is kept, the setting is not tried again)
        try:
            with Image.open(self._resolve(want.image)) as img:
                img.load()
                limit = int(ctx.info.MAX_TEXTURE_SIZE)
                if max(img.size) > limit:
                    raise ValueError(f"it is {img.size[0]} x {img.size[1]} pixels; this computer draws at most {limit}")
                rgba = img.convert("RGBA")
            made.append(ctx.program(vertex_shader=BLIT_VS, fragment_shader=BACKDROP_FS))
            made.append(ctx.texture(rgba.size, components=4, data=rgba.tobytes(), filter=(ctx.NEAREST, ctx.NEAREST)))
        except _gpu_refused() + (OSError, SyntaxError, ValueError, Hd2dSettingsError, Image.DecompressionBombError) as exc:
            for obj in made:
                obj.delete()
            self.backdrop_error = f"the backdrop '{want.image}' can't be drawn ({exc}): the sky colour shows instead"
            logger.error("[Mesh][HD-2D] %s", self.backdrop_error)
            return None
        program, texture = made
        texture.wrap_x, texture.wrap_y = ctx.REPEAT, ctx.CLAMP_TO_EDGE
        self._backdrop_gl = (program, texture)
        return self._backdrop_gl

    def _draw_backdrop(self, cam: Camera, aspect: float) -> None:
        """The room's backdrop into the world just cleared to its sky colour, without depth: behind everything."""
        made = self._backdrop_frame()
        if made is None:
            return
        program, texture = made
        b, game = self.settings.backdrop, self.settings.camera  # (placed by the room's game camera as authored: fixed
        # to the world; view_scale "window": by its lens at this window's height, so a default span fills the window)
        fov = self.camera.fov if game.view_scale == "window" else game.fov
        span, horizon = backdrop_layout(b, (texture.width, texture.height), game.pitch, fov)
        half_h = math.tan(math.radians(cam.fov) / 2)
        f, s, u = cam.basis()
        program["u_f"], program["u_s"], program["u_u"] = tuple(f), tuple(s), tuple(u)
        program["u_half"] = (half_h * aspect, half_h)
        program["u_span"], program["u_horizon"] = math.radians(span), horizon
        program["u_ratio"] = texture.width / texture.height
        program["u_tint"], program["u_sky"] = b.tint, tuple(self.settings.sky)
        program["u_tex"] = 0
        texture.use(0)
        with self.ctx.enabled_only():  # (no depth test: no depth written, the world's depth stays the far plane)
            self._blit.render(program)
        self.draw_calls += 1

    def _free_backdrop(self) -> None:
        if self._backdrop_gl is not None:
            for obj in self._backdrop_gl:
                obj.delete()
        self._backdrop_gl, self._backdrop_for = None, None

    def _haze_uniforms(self, haze: Any) -> dict[str, Any]:
        """The composite's haze values for ``haze``, lit as the room's open ground is (engine.hd2d.haze.light_of):
        worked out again only when the haze or the room's light changes."""
        s = self.lighting.settings
        light = light_of(s.ambient, s.ambient_color, self.lighting.sun, s.sun_intensity, s.sun_color)
        cached = self._haze_values
        if cached is None or cached[0] is not haze or cached[1] != light:
            cached = self._haze_values = (haze, light, haze_uniforms(haze, light))
        return cached[2]

    def _haze_onset(self, haze: Any, cam: Camera, game: bool) -> float:
        """Where this frame's haze begins (m along the view axis): ``start`` beyond the focus (the depth of field's:
        the followed character in play, else the view's target), never within the character's own depth in play."""
        focus, band = self.dof_focus(cam, game)
        v = haze.values
        followed = game and self.followed() is not None
        begin = haze_onset(focus, v.start, band if followed else None)
        self.last_haze = {"onset": begin, "falloff": v.falloff, "strength": v.strength, "focus": focus}
        return begin

    def _bloom_frame(self) -> tuple[BloomPass, Any] | None:
        """This frame's bloom pass and the framebuffer that draws the world with its emission, or None: bloom is off
        (whatever it held is freed), or off on this computer (the driver refused it, or the composite)."""
        bloom = self.settings.bloom
        if bloom is None or not bloom.active:
            self._free_bloom()
            return None
        if self.bloom_unavailable is not None or self._final_composite() is None:
            return None
        try:
            if self._bloom is None:
                self._bloom = BloomPass(self.ctx, BLIT_VS)
            return self._bloom, self._bloom.world_target(*self._fbo_parts)
        except _gpu_refused() + (ValueError,) as exc:  # (ValueError: a framebuffer the driver won't complete)
            self._bloom_refused(exc)
            return None

    def _bloom_render(self, bloom: tuple[BloomPass, Any], cam: Camera, game: bool) -> Any:
        """The frame's glow (engine.hd2d.bloom.BloomPass.render), dimmed by the room's haze; None if refused now. Its
        chain is as many texels to the metre as the authored view's (view_scale "window": a glow covers the same
        world in a bigger window)."""
        h = self.last_haze
        try:
            glow = bloom[0].render(self._blit, self._fbo_parts[1], self.settings.bloom,
                                   (h["strength"], h["onset"], h["falloff"]) if h else None, cam.ortho,
                                   base_height=round(BLOOM_BASE_HEIGHT * self.view_spread(game)))
        except _gpu_refused() + (ValueError,) as exc:
            self._bloom_refused(exc)
            return None
        self.last_bloom = {"passes": bloom[0].passes, "base": tuple(glow.size)}
        return glow

    def _set_game_lens(self, height: int) -> None:
        """The game camera's lens for a picture ``height`` lines tall (view_scale "window": window_fov; ray(), the
        follow's probes and last_vp, so picking and culling, all read it from the camera), and the lens its bounded
        room's follow fits the floor to (room_fit_fov; None: its own)."""
        authored = self.settings.camera
        window = authored.view_scale == "window"
        if window:
            self.camera.fov = window_fov(authored.fov, height, None if authored.ortho else authored.pitch)
        perspective = window and not authored.ortho
        self.camera.fit_fov = room_fit_fov(authored.fov, self.camera.fov, authored.pitch) if perspective else None

    def view_spread(self, game: bool, across: bool = False) -> float:
        """How many times the authored view (up) the game camera shows this frame: view_scale "window" widens its lens
        with the window's height (window_fov); 1 otherwise, and for Studio's camera (``game`` False). ``across``: how
        many times the authored view across instead: a picture wider than VIEW_SCALE_ASPECT (1280 x 720's) shows its
        aspect's share more again (32:9, twice)."""
        authored = self.settings.camera
        if not game or authored.view_scale != "window":
            return 1.0
        up = math.tan(math.radians(self.camera.fov) / 2) / math.tan(math.radians(authored.fov) / 2)
        # (across: self._aspect is this frame's: draw() sets it for the game camera before anything asks)
        return up * max(1.0, self._aspect / VIEW_SCALE_ASPECT) if across else up

    def _bloom_refused(self, exc: BaseException) -> None:
        self.bloom_unavailable = f"bloom is off on this computer: the graphics driver refused it ({exc})"
        logger.error("[Mesh][HD-2D] %s", self.bloom_unavailable)
        self._free_bloom()

    def _free_bloom(self) -> None:
        if self._bloom is not None:
            self._bloom.release()
            self._bloom = None

    def _final_composite(self) -> FinalComposite | None:
        """The composite pass, made the first time a frame needs it (None: the driver refused it; off here)."""
        if self._composite is None and self.composite_unavailable is None:
            try:
                self._composite = FinalComposite(self.ctx, BLIT_VS)
            except _gpu_refused() as exc:  # (a driver refusing the program: the original picture, said)
                self.composite_unavailable = f"the final composite is off on this computer: the graphics driver refused it ({exc})"
                logger.error("[Mesh][HD-2D] %s", self.composite_unavailable)
        return self._composite

    # ------------------------------------------------------------------ depth of field (#460)
    def dof_status(self) -> tuple[str, str | None]:
        """("off" | "on" | "unavailable", why): the room's depth of field in play on this machine."""
        dof = self.settings.depth_of_field
        if dof is None or not dof.active:
            return "off", None
        if self.dof_unavailable and not self.dof_allow_software:
            return "unavailable", self.dof_unavailable
        return "on", None

    def dof_focus(self, cam: Camera, game: bool) -> tuple[float, float]:
        """(focus distance, half the sharp band the focus itself needs), metres along the view axis. In play: the
        followed character, at the middle of its upright picture (as _sprite_quads stands it), the band covering
        that picture's own depth. Otherwise (Mesh Studio's view, a cutscene's camera, or nobody followed): the point the
        camera looks at."""
        eye, target = cam.eye(), cam.target
        sprite = self.followed() if game and getattr(self, "look", None) is None else None
        if sprite is None:
            return view_depth(eye, target, target), 0.0
        stretch = billboard_stretch(cam.pitch)
        h = _above_feet(sprite) / PIXELS_PER_METRE * stretch
        mid = (sprite.center_x / PIXELS_PER_METRE, feet_y(sprite) / PIXELS_PER_METRE,
               self.elevation_of(sprite) / PIXELS_PER_METRE + h / 2)
        return view_depth(eye, target, mid), character_band(h, cam.pitch)

    def _dof_frame(self, cam: Camera, game: bool, size: tuple[int, int]) -> dict[str, Any] | None:
        """This frame's depth of field (focus, band, blur radius), or None: the original blit."""
        dof = self.settings.depth_of_field
        if dof is None or not dof.active or (not game and not self.dof_preview) or self.dof_status()[0] != "on":
            return None
        # (view_scale "window": in the world's pixels, as many as the authored view's picture shows it)
        radius = blur_radius(dof, round(size[1] / self.view_spread(game)))
        if radius < 0.5:  # (too little to move a pixel)
            return None
        if self._dof_pass is None:
            try:
                self._dof_pass = DofPass(self.ctx, BLIT_VS)
            except _gpu_refused() as exc:  # (a driver refusing the program: off on this computer, said, the blit)
                self.dof_unavailable = f"depth of field is off on this computer: the graphics driver refused it ({exc})"
                logger.error("[Mesh][HD-2D] %s", self.dof_unavailable)
                return None
        focus, need = self.dof_focus(cam, game)
        self.last_dof = {"focus": focus, "band": max(dof.focus_range, need), "radius": radius,
                         "taps": taps_for(radius), "settings": dof}
        return self.last_dof

    def _composite_dof(self, frame: dict[str, Any], cam: Camera, viewport: tuple[int, int, int, int] | None) -> None:
        """The world's picture, blurred by depth, into the active framebuffer (the blit's place and viewport)."""
        ctx = self.ctx
        with ctx.enabled_only():
            full = ctx.viewport
            if viewport:
                ctx.viewport = viewport
            self._dof_pass.render(self._blit, self._fbo_parts[0], self._fbo_parts[1], ortho=cam.ortho,
                                  focus=frame["focus"], band=frame["band"], dof=frame["settings"],
                                  radius=frame["radius"])
            if viewport:
                ctx.viewport = full

    def _overlay_after(self, fbo: Any, previous: Any, overlay: Callable[[tuple[float, ...]], None],
                       vp: tuple[float, ...], viewport: tuple[int, int, int, int] | None) -> None:
        """Mesh Studio's lines (grid, selection, handles) over the blurred picture, sharp: drawn alone into the
        world's colour (cleared; its depth kept, so they hide behind things as ever), premultiplied, then laid over
        the picture: the same picture as drawing them into the world, as the plain view does."""
        ctx = self.ctx
        fbo.use()
        fbo.depth_mask = False
        fbo.clear(color=(0, 0, 0, 0))
        fbo.depth_mask = True
        saved = ctx.blend_func
        ctx.enable(ctx.DEPTH_TEST)
        ctx.blend_func = (ctx.SRC_ALPHA, ctx.ONE_MINUS_SRC_ALPHA, ctx.ONE, ctx.ONE_MINUS_SRC_ALPHA)
        try:
            overlay(vp)
        finally:
            ctx.disable(ctx.DEPTH_TEST)
            ctx.blend_func = saved
        previous.use()
        self._fbo_parts[0].use(0)
        with ctx.enabled_only(ctx.BLEND):
            full = ctx.viewport
            if viewport:
                ctx.viewport = viewport
            ctx.blend_func = (ctx.ONE, ctx.ONE_MINUS_SRC_ALPHA)
            self._blit.render(self.blit_prog)
            ctx.blend_func = saved
            if viewport:
                ctx.viewport = full

    def _draw_terrain(self, draws: list[tuple[Any, Any, tuple[float, ...]]], vp: tuple[float, ...]) -> None:
        """The sculpted ground's chunks in the picture, each texel the material painted there (GROUND_FS)."""
        gp, terrain = self.ground_prog, self.terrain
        gp["u_vp"] = vp
        gp["u_model"] = IDENTITY
        gp["u_tex"], gp["u_mats"], gp["u_paint"] = 0, 3, 4
        painted = self._paint_texture is not None
        gp["u_paint_at"] = (terrain.origin[0] / PIXELS_PER_METRE, terrain.origin[1] / PIXELS_PER_METRE,
                            PIXELS_PER_METRE / terrain.cell, 1.0 if painted else 0.0)
        gp["u_paint_edge"] = (terrain.nx - 1.0, terrain.ny - 1.0, terrain.size[0] / terrain.cell - (terrain.nx - 1),
                              terrain.size[1] / terrain.cell - (terrain.ny - 1))
        gp["u_wobble"] = WOBBLE if terrain.edges == "soft" else 0.0
        self.lighting.bind(gp)
        self._material_atlas.use(3)
        (self._paint_texture or self._material_atlas).use(4)  # (unpainted: never read)
        for geometry, texture, _matrix in draws:
            gp["u_side"] = 1 if texture is self._steep_texture else 0
            texture.use(0)
            geometry.render(gp)
            self.draw_calls += 1

    def _fires(self, focus: tuple[float, ...] = (0.0, 0.0)) -> list[Any]:
        """The room's campfires there now (engine.fire): their lights for this frame (``lighting.extra_lamps``: the
        nearest ``focus`` (m) first, as the lights a room can have run out) and their logs and flames placed (rebuilt
        only when one is moved, sized, lit or put out)."""
        from engine import fire as fire_mod  # noqa: PLC0415

        self.lighting.extra_lamps = []  # (a fire not drawn gives no light)
        hearths = fire_mod.fires_of(self.window)
        if not hearths or self.fire_error is not None:
            return []
        rows: dict[str, list[tuple[int, int, int, int]]] = {"campfire": [], "campfire_flame": []}
        heights: dict[tuple[int, int], float] = {}
        for h in hearths:
            x, y, _level = h.place()
            heights[(round(x), round(y))] = fire_mod.base(h, self.ground_height)  # (on a bridge: its deck)
            if h.fire.flame and h.fire.logs:
                rows["campfire"].append((round(x), round(y), 0, 100))
            if h.fire.enabled and h.fire.flame:
                rows["campfire_flame"].append((round(x), round(y), 0, round(h.fire.size * 100)))
        try:
            if self.fire_sprites is None:
                from engine.hd2d.motion import Motion  # noqa: PLC0415
                from engine.hd2d.scatter_layer import ScatterLayer  # noqa: PLC0415

                self.fire_sprites = ScatterLayer(self, {}, lambda x, y: self._fire_z.get(
                    (round(x), round(y)), self.ground_height(x, y)))
                self.fire_sprites.set_motion(Motion(enabled=True), self.wind)
            if self.fire_sprites.wind is not self.wind:  # (Studio changed the room's wind)
                self.fire_sprites.set_motion(self.fire_sprites.motion, self.wind)
            if rows != self._fire_rows or heights != self._fire_z:
                self._fire_z = heights
                self.fire_sprites.set_instances(rows)
                self._fire_rows = rows
        except _gpu_refused() as exc:  # the driver refused them: no fires drawn in this room (its next load tries again)
            self.fire_error = f"campfires: {exc}"
            logger.error("[Mesh][Fire] %s (fires are off in this room)", self.fire_error)
            return []
        fx, fy = focus[0] * PIXELS_PER_METRE, focus[1] * PIXELS_PER_METRE
        self.lighting.extra_lamps = sorted(fire_mod.lamps(hearths, self.motion_time, self.ground_height),
                                           key=lambda lamp: (lamp.x - fx) ** 2 + (lamp.y - fy) ** 2)
        return hearths

    def _draw_fire_particles(self, hearths: list[Any], vp: tuple[float, ...], cam: Camera, fbo: Any) -> None:
        from engine import fire as fire_mod  # noqa: PLC0415

        anchors = []
        for h in hearths:
            if not h.fire.enabled:
                continue
            x, y, _level = h.place()
            size = h.fire.size
            anchors.append((x / PIXELS_PER_METRE + h.fire.offset_x, y / PIXELS_PER_METRE + h.fire.offset_y,
                            fire_mod.base(h, self.ground_height) / PIXELS_PER_METRE + h.fire.offset_up,
                            size if h.fire.smoke else -size, h.fire.sparks, h.fire.smoke_amount))
        tx, ty = cam.target[0], cam.target[1]  # (more than the shader's anchors: the nearest the camera's)
        anchors.sort(key=lambda a: (a[0] - tx) ** 2 + (a[1] - ty) ** 2)
        if not anchors or self.fire_error is not None:
            return
        try:
            if self.fire_particles is None:
                from engine.scene_particles import FireParticles  # noqa: PLC0415

                self.fire_particles = FireParticles(self.ctx, gl=self.arcade.gl)
            wind = self.wind
            light = self.sun_light()
            self.fire_particles.draw(vp, cam, anchors, self.motion_time % 3600.0, wind.vector, wind.gust, light, fbo)
            self.draw_calls += self.fire_particles.draw_calls
        except _gpu_refused() as exc:
            self.fire_error = f"campfires: {exc}"
            logger.error("[Mesh][Fire] %s (fires are off in this room)", self.fire_error)

    def _draw_water(self, vp: tuple[float, ...], cam: Camera, fbo: Any, weather: bool, maps: list[Any],
                    solid: Any) -> None:
        """The room's puddles, ponds and rivers (engine.water), after its structures and characters: rippled by its rain
        when that is drawn (and not kept off them by something above: the rain's precipitation map)."""
        from engine import water as water_mod  # noqa: PLC0415

        bodies = water_mod.bodies_of(self.window)
        if not (bodies or self.settings.rivers) or solid is not None or self.water_error is not None:
            if self.water is not None:
                self.water.draw_calls = 0
                if not (bodies or self.settings.rivers):  # none there now (their "Show when" flags): no frame copy kept
                    self.water._free_copy()
            return
        try:
            self._draw_water_now(water_mod, bodies, vp, cam, fbo, weather, maps)
        except Exception as exc:  # the driver refused it: no water in this room (its next load tries again)
            self.water_error = f"water: {exc}"
            logger.error("[Mesh][Water] %s (water is off in this room)", self.water_error)
            if self.water is not None:
                self.water.release()
                self.water = None
            fbo.use(force=True)

    def _draw_water_now(self, water_mod: Any, bodies: list[Any], vp: tuple[float, ...], cam: Camera, fbo: Any,
                        weather: bool, maps: list[Any]) -> None:
        if self.water is None:
            self.water = water_mod.WaterLayer(self.ctx, gl=self.arcade.gl)
        self.water.set_bodies(bodies)
        self.water.set_rivers(self.settings.rivers)
        self.water.set_terrain(self.terrain, self.terrain_version)
        if self.last_vp is not None and not self.water.in_view(self.last_vp):
            self.water.draw_calls = 0
            if self.spray_particles is not None:  # (its waterfalls' spray isn't drawn either)
                self.spray_particles.draw_calls = 0
            return
        rain, shelter = 0.0, None
        if weather and self.particles is not None:
            rain = water_mod.rain_rate(self.particles.effects, self.particles.enabled)
            shelter = next((m for e, m in zip(self.particles.effects, maps) if e.preset == "rain" and m is not None), None)
        st = self.settings
        light = self.sun_light()
        env = environment_of(self.window)
        self.water.draw_3d(vp, cam.eye(), fbo, time=env.room_time, steps=list(env.room.water_steps), rain=rain,
                           shelter=shelter, light=light, sky=tuple(st.sky), reflections=st.water_reflections,
                           lighting=self.lighting)
        self.draw_calls += self.water.draw_calls
        self._draw_spray(vp, cam, fbo, light)

    def _draw_spray(self, vp: tuple[float, ...], cam: Camera, fbo: Any, light: tuple[float, ...]) -> None:
        """M17-W1: the room's waterfalls' spray (engine.scene_particles.FireParticles.draw_spray), drawn with its water
        (so not when the water is out of the picture); its particles made when a fall sprays, freed when none does."""
        feet = [f for f in self.water.feet if f[7] > 0.0] if self.water is not None else []
        if not feet:
            if self.spray_particles is not None:
                self.spray_particles.release()
                self.spray_particles = None
            return
        if self.spray_particles is None:
            from engine.scene_particles import FireParticles  # noqa: PLC0415

            self.spray_particles = FireParticles(self.ctx, gl=self.arcade.gl, max_fires=8)
        wind = self.wind
        self.spray_particles.draw_spray(vp, cam, feet, environment_of(self.window).room_time % 3600.0,
                                        wind.vector, wind.gust, light, fbo)
        self.draw_calls += self.spray_particles.draw_calls

    def depth_at(self, x: int, y: int) -> float | None:
        """The last frame's depth (0 near .. 1 far, what its depth test kept: everything drawn solid, not water) at
        pixel (x, y) of its picture (bottom-left origin), or None outside it or before a frame. One pixel read back (a
        click's worth: Mesh Studio's River tool, what the mouse points at as drawn)."""
        if self._fbo is None:
            return None
        w, h = (int(v) for v in self._fbo.size)
        if not (0 <= x < w and 0 <= y < h):
            return None
        from pyglet import gl as raw  # noqa: PLC0415  # (arcade reads colour only: the depth, one pixel, directly)

        previous = self.ctx.active_framebuffer
        value = (raw.GLfloat * 1)()
        raw.glBindFramebuffer(raw.GL_READ_FRAMEBUFFER, self._fbo.glo)
        raw.glReadPixels(x, y, 1, 1, raw.GL_DEPTH_COMPONENT, raw.GL_FLOAT, value)
        previous.use(force=True)  # (arcade's record of what is bound, made true again)
        return float(value[0])

    def visible_pixels(self, sprite: Any) -> int:
        """How many of ``sprite``'s pixels pass the depth test against the world (for tests and diagnostics)."""
        data = self.draw(solid=sprite, read=True)
        return sum(1 for i in range(0, len(data), 3) if data[i] > 200 and data[i + 1] < 60)

    def stats(self) -> dict[str, Any]:
        """Draw calls last frame, triangles and GPU memory this renderer holds (static buffers, textures, target)."""
        texture_bytes = sum(t.width * t.height * 4 for t in self._textures + list(self._sprite_textures.values()))
        target_bytes = sum(p.width * p.height * 4 for p in self._fbo_parts)
        bloom_bytes = self._bloom.memory_bytes() if self._bloom is not None else 0
        buffer_bytes = sum(b.size for b in self._buffers + list(self._dynamic[1:] if self._dynamic else []))
        terrain_bytes = (sum(b.size for bufs in self._terrain_buffers.values() for b in bufs)
                         + (self._caster_buffer.size if self._caster_buffer is not None else 0))
        return {"draw_calls": self.draw_calls, "static_draws": len(self.static) + len(self._ground_draws()),
                "terrain_bytes": terrain_bytes, "terrain_draws": len(self._ground_draws()) if self.terrain else 0,
                "triangles": self.triangles, "buffer_bytes": buffer_bytes,
                "texture_bytes": texture_bytes, "target_bytes": target_bytes, "bloom_bytes": bloom_bytes,
                "batched": self.batched,
                "shadows": self.lighting.enabled, "shadow_draws": self.lighting.shadow_draws,
                "shadow_map_bytes": self.lighting.memory_bytes(), "lamps": len(self.lighting.lamps),
                "lamp_head_draws": len(self._glow),
                "shadow_lamps": sum(1 for slot in self.lighting.lamp_slots if slot >= 0),
                "particles": sum(e.count for e, on in zip(self.particles.effects, self.particles.enabled) if on)
                if self.particles is not None else 0,
                "particle_bytes": self.particles.memory_bytes() if self.particles is not None else 0,
                "precipitation_maps": len(self.precipitation.maps),
                "precipitation_bytes": self.precipitation.memory_bytes(),
                "precipitation_builds": self.precipitation.builds,
                "precipitation_error": self.precipitation.error,
                "water_surfaces": self.water.count if self.water is not None else 0,
                "rivers": len(self.water.rivers) if self.water is not None else 0,
                "water_bytes": self.water.memory_bytes() if self.water is not None else 0,
                "scatter_instances": self.scatter.count() if self.scatter is not None else 0,
                "scatter_bytes": self.scatter.memory_bytes() if self.scatter is not None else 0,
                "scatter_sprite_draws": self.scatter.draw_calls if self.scatter is not None else 0,
                "water_error": self.water_error, "shadow_maps_error": self.lighting.maps_error}
