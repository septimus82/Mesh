"""The HD-2D camera's maths, with no GL: the projection and view matrices, the ``Camera`` (where it looks from, its
rays and view-projection), the lens a window or a bounded room is shown through (``window_fov``, ``room_fit_fov``),
and the follow's framing (``fit_view``, ``keep_shown``: the followed character's ``body_corners`` kept in the
picture). ``engine.hd2d.renderer`` draws through it and re-exports every name here under its old path (TD3-T3b)."""

from __future__ import annotations

import math
from typing import Iterable

from engine.hd2d.placement import billboard_cos


# ---------------------------------------------------------------------- small linear algebra (column-major out)
def _perspective(fov_deg: float, aspect: float, near: float, far: float) -> list[list[float]]:
    f = 1.0 / math.tan(math.radians(fov_deg) / 2)
    return [[f / aspect, 0, 0, 0], [0, f, 0, 0], [0, 0, (far + near) / (near - far), 2 * far * near / (near - far)],
            [0, 0, -1, 0]]


def _orthographic(half_h: float, aspect: float, near: float, far: float) -> list[list[float]]:
    half_w = half_h * aspect
    return [[1 / half_w, 0, 0, 0], [0, 1 / half_h, 0, 0], [0, 0, -2 / (far - near), -(far + near) / (far - near)],
            [0, 0, 0, 1]]


def _look_at(eye: tuple[float, float, float], target: tuple[float, float, float]) -> list[list[float]]:
    f = [target[i] - eye[i] for i in range(3)]
    n = math.sqrt(sum(v * v for v in f))
    f = [v / n for v in f]
    s = [f[1] * 1.0 - f[2] * 0.0, f[2] * 0.0 - f[0] * 1.0, 0.0]  # f x up(0,0,1)
    n = math.sqrt(sum(v * v for v in s)) or 1.0
    s = [v / n for v in s]
    u = [s[1] * f[2] - s[2] * f[1], s[2] * f[0] - s[0] * f[2], s[0] * f[1] - s[1] * f[0]]
    m = [[s[0], s[1], s[2], 0.0], [u[0], u[1], u[2], 0.0], [-f[0], -f[1], -f[2], 0.0], [0.0, 0.0, 0.0, 1.0]]
    for r in range(3):
        m[r][3] = -sum(m[r][c] * eye[c] for c in range(3))
    return m


def _mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


VIEW_SCALE_LINES = 720  # px: the window height that shows a view_scale "window" room's camera as authored
VIEW_SCALE_ASPECT = 16 / 9  # the reference window's (1280 x 720) width / height
HORIZON_MARGIN = 1.0  # degrees: a widened perspective lens's top edge stays at least this far below the horizon


def window_fov(fov: float, height_px: float, pitch: float | None = None) -> float:
    """The vertical field of view (degrees) that shows a picture ``height_px`` tall the world at the pixel density
    ``fov`` shows a VIEW_SCALE_LINES-tall one (settings.hd2d.camera.view_scale "window"): the tangent of its half
    scaled by the heights' ratio, so the picture's height at the camera's target scales by it, perspective or
    orthographic (whose half-height is distance * tan(fov / 2)). ``pitch``: a perspective camera's (degrees down):
    its lens widens only until its top edge is HORIZON_MARGIN below the horizon (past it the floor has no far edge
    and the room's camera bounds can't hold; a taller window then shows that view scaled up), never narrower than
    ``fov``. None (orthographic): no horizon, no limit."""
    if height_px == VIEW_SCALE_LINES:
        return fov
    half = math.atan(math.tan(math.radians(fov) / 2.0) * max(1.0, float(height_px)) / VIEW_SCALE_LINES)
    if pitch is not None:
        half = min(half, max(math.radians(fov) / 2.0, math.radians(pitch - HORIZON_MARGIN)))
    return math.degrees(2.0 * half)


ROOM_FIT_MARGIN = 12.0  # degrees: a bounded room's follow fits its floor to a lens whose top edge is this far down


def room_fit_fov(fov: float, lens: float, pitch: float) -> float:
    """The lens (degrees) a bounded room's follow fits the picture of its floor to (fit_view's ``room_fov``) when its
    view_scale "window" lens ``lens`` is widened from ``fov``: ``lens``, until its top edge comes within
    ROOM_FIT_MARGIN of the horizon (never narrower than ``fov``). Nearer the horizon the floor's far edge runs off
    hundreds of metres, so every room would read as smaller than the picture and be centred far up it, the followed
    character held at the picture's top edge; fitted to this lens a room keeps to the picture's lower part and the
    sky above it shows past the room's far edge."""
    return min(lens, max(fov, 2.0 * (pitch - ROOM_FIT_MARGIN)))


class Camera:
    """A camera looking down at a point (metres) from ``pitch`` degrees above the horizon. The game's looks north
    (yaw 0); Mesh Studio's editing camera can turn about the vertical axis (yaw, degrees clockwise from north)."""

    def __init__(self, pitch: float, fov: float, distance: float, ortho: bool, yaw: float = 0.0) -> None:
        self.pitch, self.fov, self.distance, self.ortho, self.yaw = pitch, fov, distance, ortho, yaw
        self.target = (0.0, 0.0, 0.0)
        self.fit_fov: float | None = None  # the lens a bounded room's follow fits its floor to (fit_view); None: fov
        self.shake = (0.0, 0.0)  # camera shake this frame (m along the picture's right and up): the drawn view only

    def forward(self) -> tuple[float, float]:
        """The horizontal direction it looks (unit)."""
        return math.sin(math.radians(self.yaw)), math.cos(math.radians(self.yaw))

    def right(self) -> tuple[float, float, float]:
        fx, fy = self.forward()
        return (fy, -fx, 0.0)

    def eye(self) -> tuple[float, float, float]:
        p = math.radians(self.pitch)
        fx, fy = self.forward()
        back = math.cos(p) * self.distance
        return (self.target[0] - fx * back, self.target[1] - fy * back, self.target[2] + math.sin(p) * self.distance)

    def basis(self) -> tuple[list[float], list[float], list[float]]:
        """Its forward, right and up directions (unit; shake aside: it slides the view, never turns it)."""
        eye, t = self.eye(), self.target
        f = [t[i] - eye[i] for i in range(3)]
        n = math.sqrt(sum(v * v for v in f)) or 1.0
        f = [v / n for v in f]
        s = [f[1], -f[0], 0.0]  # f x up(0, 0, 1)
        n = math.sqrt(s[0] ** 2 + s[1] ** 2) or 1.0
        s = [s[0] / n, s[1] / n, 0.0]
        u = [s[1] * f[2] - s[2] * f[1], s[2] * f[0] - s[0] * f[2], s[0] * f[1] - s[1] * f[0]]
        return f, s, u

    def ray(self, ndc_x: float, ndc_y: float, aspect: float) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        """The world ray (origin, unit direction) through a point of the picture (-1 .. 1 across and up)."""
        eye = self.eye()
        f, s, u = self.basis()
        half_h = math.tan(math.radians(self.fov) / 2)
        if self.ortho:
            hh, hw = self.distance * half_h, self.distance * half_h * aspect
            origin = tuple(eye[i] + s[i] * ndc_x * hw + u[i] * ndc_y * hh for i in range(3))
            return (origin[0], origin[1], origin[2]), (f[0], f[1], f[2])
        d = [f[i] + s[i] * ndc_x * half_h * aspect + u[i] * ndc_y * half_h for i in range(3)]
        n = math.sqrt(sum(v * v for v in d)) or 1.0
        return eye, (d[0] / n, d[1] / n, d[2] / n)

    def view_projection(self, aspect: float) -> list[list[float]]:
        proj = _orthographic(self.distance * math.tan(math.radians(self.fov) / 2), aspect, 0.1, 500.0) if self.ortho \
            else _perspective(self.fov, aspect, 0.1, 500.0)
        eye, target = self.eye(), self.target
        if self.shake != (0.0, 0.0):  # the whole view slides; the follow (``target``) never sees it
            f = [target[i] - eye[i] for i in range(3)]
            n = math.sqrt(sum(v * v for v in f)) or 1.0
            f = [v / n for v in f]
            s = self.right()
            u = (s[1] * f[2] - s[2] * f[1], s[2] * f[0] - s[0] * f[2], s[0] * f[1] - s[1] * f[0])
            d = [s[i] * self.shake[0] + u[i] * self.shake[1] for i in range(3)]
            eye = (eye[0] + d[0], eye[1] + d[1], eye[2] + d[2])
            target = (target[0] + d[0], target[1] + d[1], target[2] + d[2])
        return _mul(proj, _look_at(eye, target))


KEEP_MARGIN = 0.1  # NDC: the followed character stays this far inside the picture's edges (5% of it each side)


def body_corners(x: float, y: float, z: float, width: float, height: float,
                 camera: Camera) -> list[tuple[float, float, float]]:
    """The corners (m) of a character's upright billboard as the game's camera draws it (Hd2dRenderer._sprite_quads):
    its feet at (x, y, z), ``width`` across facing the camera, ``height`` tall stretched by 1 / cos(pitch)."""
    half, h = width / 2, height / billboard_cos(camera.pitch)  # (divided, as always: bit for bit unchanged)
    rx, ry, _ = camera.right()
    return [(x + sx * rx * half, y + sx * ry * half, z + top) for sx in (-1.0, 1.0) for top in (0.0, h)]


def _shows(camera: Camera, target: tuple[float, float, float], points: list[tuple[float, float, float]],
           aspect: float) -> bool:
    """Whether every one of ``points`` (m) is in the picture, ``KEEP_MARGIN`` inside its edges, with the camera looking
    at ``target``."""
    probe = Camera(camera.pitch, camera.fov, camera.distance, camera.ortho, camera.yaw)
    probe.target = target
    vp = probe.view_projection(aspect)
    lim = 1.0 - KEEP_MARGIN + 1e-9  # (keep_shown's answers lie on the edge)
    for p in points:
        x, y, z, w = (vp[i][0] * p[0] + vp[i][1] * p[1] + vp[i][2] * p[2] + vp[i][3] for i in range(4))
        if w <= 1e-6 or abs(x / w) > lim or abs(y / w) > lim:
            return False
    return True


def fit_view(camera: Camera, goal: tuple[float, float, float], floor: float,
             bounds: tuple[float, float, float, float], aspect: float,
             keep: Iterable[tuple[float, float, float]] = (), room_fov: float | None = None) -> tuple[float, float, float]:
    """``goal`` (the follow camera's target, m) moved so the picture of the floor at height ``floor`` (m) stays inside
    ``bounds`` (m: x0, y0, x1, y1), and centred on them along an axis where they are narrower than the picture.
    Unchanged when the picture reaches the horizon (there is no edge of the floor to keep to).
    ``keep``: points (m; the followed character's corners, head and feet: body_corners) that must stay in the picture:
    the bounds give way to them, by the least move that shows them (keep_shown). The picture is a tilted trapezoid,
    narrower near the camera than far from it, and characters stand up from the floor, so a picture kept inside the
    room can still leave a character at its edge out of it. ``room_fov``: the lens (degrees) whose picture of the
    floor is kept to the room (room_fit_fov), when it isn't the camera's; ``keep`` is always shown by the camera's."""
    return keep_shown(camera, _fit_floor(camera, goal, floor, bounds, aspect, room_fov), goal, list(keep), aspect)


def keep_shown(camera: Camera, start: tuple[float, float, float], end: tuple[float, float, float],
               points: list[tuple[float, float, float]], aspect: float) -> tuple[float, float, float]:
    """The camera target nearest ``start`` (the least move along the ground) that shows every one of ``points``
    (_shows): ``start`` itself when it does; ``end`` (centred on them) when no target can (a character taller than
    the picture)."""
    if not points or _shows(camera, start, points, aspect):
        return start
    probe = Camera(camera.pitch, camera.fov, camera.distance, camera.ortho, camera.yaw)
    probe.target = start
    m = probe.view_projection(aspect)
    lim = 1.0 - KEEP_MARGIN
    # Moving the target by d = (dx, dy) shows p where it showed p - d (a translated camera), and clip coordinates are
    # linear in p, so each point's four edges (s * clip_x or s * clip_y <= lim * clip_w) are half-planes a . d <= b.
    # The targets that show every point are their intersection, a convex polygon; the nearest of its points to
    # ``start`` is the nearest feasible foot of one edge line or crossing of two (closed form, no search).
    planes = []
    for p in points:
        c = [m[i][0] * p[0] + m[i][1] * p[1] + m[i][2] * p[2] + m[i][3] for i in range(4)]
        for k in (0, 1):
            for s in (1.0, -1.0):
                planes.append((lim * m[3][0] - s * m[k][0], lim * m[3][1] - s * m[k][1], lim * c[3] - s * c[k]))
    candidates = []
    for i, (a0, a1, b) in enumerate(planes):
        n = a0 * a0 + a1 * a1
        if n > 1e-18:
            candidates.append((a0 * b / n, a1 * b / n))
        for c0, c1, e in planes[i + 1:]:
            det = a0 * c1 - a1 * c0
            if abs(det) > 1e-12:
                candidates.append(((b * c1 - e * a1) / det, (a0 * e - c0 * b) / det))
    for dx, dy in sorted(candidates, key=lambda d: d[0] * d[0] + d[1] * d[1]):
        if all(a0 * dx + a1 * dy <= b + 1e-9 * (1.0 + abs(b)) for a0, a1, b in planes):
            return (start[0] + dx, start[1] + dy, start[2])
    return end


def _fit_floor(camera: Camera, goal: tuple[float, float, float], floor: float,
               bounds: tuple[float, float, float, float], aspect: float,
               room_fov: float | None = None) -> tuple[float, float, float]:
    """fit_view's room part: the picture of the floor (through ``room_fov``, else the camera's lens) kept inside
    ``bounds``."""
    probe = Camera(camera.pitch, camera.fov if room_fov is None else room_fov, camera.distance, camera.ortho, camera.yaw)
    probe.target = goal
    xs, ys = [], []
    for nx, ny in ((-1.0, -1.0), (1.0, -1.0), (-1.0, 1.0), (1.0, 1.0)):
        origin, d = probe.ray(nx, ny, aspect)
        if d[2] >= -1e-6:
            return goal
        t = (floor - origin[2]) / d[2]
        xs.append(origin[0] + d[0] * t - goal[0])
        ys.append(origin[1] + d[1] * t - goal[1])

    def fit(c: float, lo: float, hi: float, a: float, b: float) -> float:  # a, b: the picture's extent about c
        return (lo + hi - a - b) / 2 if hi - lo <= b - a else min(max(c, lo - a), hi - b)

    x0, y0, x1, y1 = bounds
    return fit(goal[0], x0, x1, min(xs), max(xs)), fit(goal[1], y0, y1, min(ys), max(ys)), goal[2]
