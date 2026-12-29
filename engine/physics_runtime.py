"""
Runtime adapter for physics facade.
Connects pure physics_model to Arcade/SceneController state.
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Any, List, Optional, Tuple

import engine.optional_arcade as optional_arcade
from engine.logging_tools import get_logger
from engine.physics_model import (
    Aabb,
    Circle,
    MoveRequest,
    MoveResult,
    footprint,  # noqa: F401
    keep_inside,
    solid_box,
    sweep_axis_separate,
)

# The pure collider shapes moved to engine.physics_model (shared with the graphics-free mesh_net authority);
# their old names stay importable from here.
from engine.physics_model import as_float as _as_float
from engine.physics_model import collider_box as _sprite_box_shape
from engine.physics_model import collider_circle as _sprite_circle_shape  # noqa: F401
from engine.physics_model import collider_shape as _sprite_collider_shape
from engine.physics_model import entity_aabb as _sprite_to_aabb
from engine.physics_model import entity_shape as _sprite_to_shape
from engine.physics_model import shape_aabb as _shape_to_aabb
from engine.physics_model import shapes_overlap as _shapes_overlap
from engine.swallowed_exceptions import _log_swallow

logger = get_logger(__name__)


class PhysicsProxySprite:
    """Minimal sprite-like object for Arcade collision queries."""
    def __init__(self, x: float, y: float, w: float, h: float):
        self.center_x = x
        self.center_y = y
        self.width = w
        self.height = h
        self.angle = 0.0
        # Some arcade versions check .position or ._hit_box_shape
        # We assume standard sprite behavior where center_x/y/width/height is enough for AABB check
        # if using Simple Hitbox.

    # Properties for AABB access if Arcade reads them directly
    @property
    def left(self): return self.center_x - self.width / 2
    @property
    def right(self): return self.center_x + self.width / 2
    @property
    def top(self): return self.center_y + self.height / 2
    @property
    def bottom(self): return self.center_y - self.height / 2

    # Setters needed if check_for_collision modifies it? (Unlikely for read-only query)

def _collider_signature(obj: Any) -> int:
    left = getattr(obj, "left", None)
    right = getattr(obj, "right", None)
    bottom = getattr(obj, "bottom", None)
    top = getattr(obj, "top", None)
    if left is None or right is None or bottom is None or top is None:
        cx = getattr(obj, "center_x", None)
        cy = getattr(obj, "center_y", None)
        w = getattr(obj, "width", None)
        h = getattr(obj, "height", None)
        if cx is None or cy is None or w is None or h is None:
            return 0
        left = float(cx) - float(w) / 2.0
        right = float(cx) + float(w) / 2.0
        bottom = float(cy) - float(h) / 2.0
        top = float(cy) + float(h) / 2.0
    try:
        ql = int(round(float(left) * 4.0))
        qr = int(round(float(right) * 4.0))
        qb = int(round(float(bottom) * 4.0))
        qt = int(round(float(top) * 4.0))
    except Exception:
        _log_swallow("PHRT-005", "engine.physics_runtime blanket exception fallback")
        return 0
    return ((ql * 73856093) ^ (qr * 19349663) ^ (qb * 83492791) ^ (qt * 2654435761) ^ 0x9E3779B9) & 0xFFFFFFFF


class _BroadphaseCache:
    """The solids of the last move and their boxes, and which of them are near a box: those with a part in a cell
    (``cell_size_px``) it has a part in, in their own order. Every solid's box is read once a move (a game moves or
    reshapes one whenever it likes), and nothing is worked out for the ones that aren't near."""

    def __init__(self, cell_size_px: int = 32) -> None:  # (a power of two: the cells' edges are then exact)
        self.cell = float(cell_size_px)
        self._sprites: list[Any] = []
        self._ids: list[int] = []
        self._boxes: list[tuple[float, float, float, float]] = []
        self.build_count: int = 0  # how often the solids were others, or elsewhere, than the move before
        self.perf_enabled: bool = False
        self.candidate_count: int = 0
        self.exact_checks_count: int = 0
        self.move_sweep_fallback_count: int = 0
        self.last_candidate_count: int = 0
        self.last_exact_checks_count: int = 0

    def reset(self) -> None:
        self._sprites, self._ids, self._boxes = [], [], []
        self.build_count = 0
        self.reset_counters()

    def enable_perf(self, enabled: bool) -> None:
        self.perf_enabled = bool(enabled)
        self.reset_counters()

    def reset_counters(self) -> None:
        self.candidate_count = 0
        self.exact_checks_count = 0
        self.move_sweep_fallback_count = 0
        self.last_candidate_count = 0
        self.last_exact_checks_count = 0

    def see(self, solid_sprites: Any) -> None:
        """These are the solids now, where they are now."""
        self._sprites = list(solid_sprites)
        ids = [id(sprite) for sprite in self._sprites]
        boxes = [_span(_sprite_to_aabb(sprite)) for sprite in self._sprites]
        if boxes != self._boxes or ids != self._ids:
            self._ids, self._boxes = ids, boxes
            self.build_count += 1

    def near(self, aabb: Aabb) -> list[Any]:
        """The solids seen that are near ``aabb``."""
        cell = self.cell
        left, right, bottom, top = _span(aabb)
        x0, x1 = math.floor(left / cell) * cell, (math.floor(right / cell) + 1) * cell
        y0, y1 = math.floor(bottom / cell) * cell, (math.floor(top / cell) + 1) * cell
        found = [sprite for sprite, (a, b, c, d) in zip(self._sprites, self._boxes)
                 if a < x1 and b >= x0 and c < y1 and d >= y0]
        self.last_candidate_count = len(found)
        if self.perf_enabled:
            self.candidate_count += len(found)
        return found

    def get_candidates(self, aabb: Aabb, solid_sprites: Any, _cache_key: str) -> list[Any]:
        """``see`` and ``near`` in one, for a single question."""
        self.see(solid_sprites)
        return self.near(aabb)


def _span(box: Aabb) -> tuple[float, float, float, float]:
    """A box's first and last points across and up (its far edges are not its own: it touches no cell with them)."""
    left, right, bottom, top = float(box.left), float(box.right), float(box.bottom), float(box.top)
    return (left, (right if right > left else left + 1e-9) - 1e-9, bottom, (top if top > bottom else bottom + 1e-9) - 1e-9)


_BROADPHASE_CACHE = _BroadphaseCache()
_BROADPHASE_ENABLED = True
_LAST_SOLID_SPRITES: list[Any] = []


def _increment_perf_counter(name: str, delta: int = 1) -> None:
    try:
        getter = getattr(optional_arcade.arcade, "get_window", None)
        if not callable(getter):
            return
        window = getter()
        perf_stats = getattr(window, "perf_stats", None)
        add_counter = getattr(perf_stats, "add_counter", None)
        if callable(add_counter):
            add_counter(str(name), int(delta))
    except Exception:
        _log_swallow("PHRT-009", "engine.physics_runtime blanket exception fallback")
        return


def set_broadphase_enabled(enabled: bool) -> None:
    global _BROADPHASE_ENABLED
    _BROADPHASE_ENABLED = bool(enabled)


def enable_broadphase_counters(enabled: bool = True) -> None:
    _BROADPHASE_CACHE.enable_perf(enabled)

def reset_broadphase_counters() -> None:
    _BROADPHASE_CACHE.reset_counters()

def get_broadphase_stats() -> dict[str, int | bool]:
    return {
        "enabled": bool(_BROADPHASE_ENABLED),
        "build_count": int(_BROADPHASE_CACHE.build_count),
        "candidate_count": int(_BROADPHASE_CACHE.last_candidate_count),
        "exact_checks_count": int(_BROADPHASE_CACHE.last_exact_checks_count),
        "move_sweep_fallback_count": int(_BROADPHASE_CACHE.move_sweep_fallback_count),
    }


def reset_broadphase_cache() -> None:
    _BROADPHASE_CACHE.reset()


def _sprite_entity_id(sprite: Any) -> str:
    for key in ("mesh_id", "entity_id", "id", "name"):
        value = getattr(sprite, key, None)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    data = getattr(sprite, "mesh_entity_data", None)
    if isinstance(data, dict):
        for key in ("id", "name"):
            value = data.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                return text
    cx = _as_float(getattr(sprite, "center_x", 0.0), 0.0)
    cy = _as_float(getattr(sprite, "center_y", 0.0), 0.0)
    w = _as_float(getattr(sprite, "width", 0.0), 0.0)
    h = _as_float(getattr(sprite, "height", 0.0), 0.0)
    return f"unnamed:{cx:.4f}:{cy:.4f}:{w:.4f}:{h:.4f}"


def _sprite_is_sensor(sprite: Any) -> bool:
    if bool(getattr(sprite, "is_sensor", False)):
        return True
    if getattr(sprite, "sensor_id", None) is not None:
        return True
    data = getattr(sprite, "mesh_entity_data", None)
    if isinstance(data, dict):
        tags = data.get("tags")
        if isinstance(tags, (list, tuple)) and any(str(tag).strip().lower() == "sensor" for tag in tags):
            return True
    return False


def _sprite_layer(sprite: Any) -> str | None:
    for key in ("mesh_layer", "layer_name", "layer", "collision_layer_id"):
        value = getattr(sprite, key, None)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    data = getattr(sprite, "mesh_entity_data", None)
    if isinstance(data, dict):
        for key in ("layer", "collision_layer_id"):
            value = data.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                return text
    return None


def query_overlaps_circle(
    center_x: float,
    center_y: float,
    radius: float,
    *,
    include_sensors: bool = True,
    include_solids: bool = True,
    layers: Any = None,
) -> list[str]:
    """Query deterministic overlap IDs for a circle against known physics colliders.

    This uses broadphase AABB candidate filtering followed by circle-aware
    narrowphase checks (circle-circle, circle-aabb). The known collider set is
    the most recent solid-sprite collection seen by the physics runtime.
    """
    r = max(0.0, float(radius))
    if r <= 0.0:
        return []
    if not include_sensors and not include_solids:
        return []
    solids = list(_LAST_SOLID_SPRITES)
    if not solids:
        return []

    layer_filter: set[str] | None = None
    if layers is not None:
        try:
            layer_filter = {str(v).strip() for v in layers if str(v).strip()}
        except Exception:
            _log_swallow("PHRT-010", "engine.physics_runtime blanket exception fallback")
            layer_filter = None

    query_shape = Circle(float(center_x), float(center_y), r)
    query_bounds = query_shape.bounds()

    candidates: list[Any]
    if _BROADPHASE_ENABLED:
        candidates = _BROADPHASE_CACHE.get_candidates(query_bounds, solids, "")
        if not candidates:
            candidates = solids
            _increment_perf_counter("physics.circle_query.fallback_full_scan.count", 1)
    else:
        candidates = solids

    matched_ids: set[str] = set()
    for sprite in candidates:
        is_sensor = _sprite_is_sensor(sprite)
        if is_sensor and not include_sensors:
            continue
        if (not is_sensor) and not include_solids:
            continue
        if layer_filter is not None:
            layer_name = _sprite_layer(sprite)
            if layer_name is None or layer_name not in layer_filter:
                continue
        try:
            if _shapes_overlap(query_shape, _sprite_to_shape(sprite)):
                matched_ids.add(_sprite_entity_id(sprite))
        except Exception:
            _log_swallow("PHRT-011", "engine.physics_runtime blanket exception fallback")
            continue
    return sorted(matched_ids)

def move_entity_with_physics(
    entity: Any,
    delta: Tuple[float, float],
    solid_sprites: Any, # optional_arcade.arcade.SpriteList
    bounds: Optional[Tuple[float, float, float, float]] = None,
    push_out: bool = True,
) -> MoveResult:
    """
    Execute a move using the deterministic physics model.
    Updates entity position in-place.
    Returns the result details.
    ``bounds``: a 2D room's edges, kept inside as walls (room_bounds; None: not kept, as World.move's sweep).
    ``push_out``: False skips the push out of wall tiles (sweep_axis_separate; World._step's retry).
    """
    global _LAST_SOLID_SPRITES
    _LAST_SOLID_SPRITES = solid_sprites if solid_sprites else []

    # 1. Setup Request
    moving_shape = _sprite_to_shape(entity)
    start_aabb = _shape_to_aabb(moving_shape)
    moving_circle_radius = float(moving_shape.radius) if isinstance(moving_shape, Circle) else None
    moving_box = _sprite_box_shape(entity)
    req = MoveRequest(
        entity_id=getattr(entity, "mesh_id", "unknown"),
        from_pos=(start_aabb.x, start_aabb.y),
        delta=delta,
        aabb=start_aabb
    )

    # 2. Define Query Adapter
    check_collision = getattr(optional_arcade.arcade, "check_for_collision_with_list", None)
    seen = False

    def query_tiles(aabb: Aabb) -> List[Aabb]:
        if check_collision is None or not solid_sprites:
            _BROADPHASE_CACHE.last_candidate_count = 0
            _BROADPHASE_CACHE.last_exact_checks_count = 0
            return []

        # Create a proxy for the query at the HYPOTHETICAL position
        proxy = PhysicsProxySprite(aabb.x, aabb.y, aabb.w, aabb.h)

        candidates = solid_sprites
        if _BROADPHASE_ENABLED:
            nonlocal seen
            if not seen:  # (nothing but this entity, at the end, moves while it is worked out: looked at once)
                _BROADPHASE_CACHE.see(solid_sprites)
                seen = True
            candidates = _BROADPHASE_CACHE.near(aabb)
        else:
            try:
                _BROADPHASE_CACHE.last_candidate_count = len(candidates) if candidates else 0
            except Exception:
                _log_swallow("PHRT-012", "engine.physics_runtime blanket exception fallback")
                _BROADPHASE_CACHE.last_candidate_count = 0

        try:
            _BROADPHASE_CACHE.last_exact_checks_count = len(candidates) if candidates else 0
        except Exception:
            _log_swallow("PHRT-013", "engine.physics_runtime blanket exception fallback")
            _BROADPHASE_CACHE.last_exact_checks_count = 0

        if _BROADPHASE_CACHE.perf_enabled:
            _BROADPHASE_CACHE.exact_checks_count += _BROADPHASE_CACHE.last_exact_checks_count

        proxy_shape: Aabb | Circle
        if moving_circle_radius is not None and moving_circle_radius > 0.0:
            proxy_shape = Circle(aabb.x, aabb.y, moving_circle_radius)
        else:
            proxy_shape = aabb

        # Arcade's own check uses whole pictures; any collider shape (ours or theirs) needs ours.
        custom_shapes = isinstance(proxy_shape, Circle) or moving_box is not None
        if not custom_shapes:
            for candidate in candidates:
                if _sprite_collider_shape(candidate) is not None:
                    custom_shapes = True
                    break

        if custom_shapes:
            hits = []
            for s in candidates:
                try:
                    if _shapes_overlap(proxy_shape, _sprite_to_shape(s)):
                        hits.append(s)
                except Exception:
                    _log_swallow("PHRT-014", "engine.physics_runtime blanket exception fallback")
                    continue
        else:
            try:
                hits = check_collision(proxy, candidates)
            except TypeError:
                hits = []
                for s in candidates:
                    try:
                        if (
                            proxy.right > getattr(s, "left")
                            and proxy.left < getattr(s, "right")
                            and proxy.top > getattr(s, "bottom")
                            and proxy.bottom < getattr(s, "top")
                        ):
                            hits.append(s)
                    except Exception:
                        _log_swallow("PHRT-015", "engine.physics_runtime blanket exception fallback")
                        continue

        # (a solid mover is in the list too: after a push its own collider, still at its start, would be a wall)
        return [solid_box(s, _sprite_to_aabb(s)) for s in hits if s is not entity]

    # 3. Execute Pure Model
    result = sweep_axis_separate(req, query_tiles, bounds, push_out)
    kept = keep_inside(Aabb(*result.final_pos, start_aabb.w, start_aabb.h), delta, bounds)
    if kept != result.final_pos:
        result = replace(result, final_pos=kept)

    # 4. Apply Side Effects: move the entity by what the shape moved. (Setting its centre to the
    # shape's would drift an offset collider, e.g. one at the feet, by its offset every frame.)
    entity.center_x += result.final_pos[0] - start_aabb.x
    entity.center_y += result.final_pos[1] - start_aabb.y

    return result


def room_bounds(window: Any) -> Optional[Tuple[float, float, float, float]]:
    """A 2D room's edges its movers are kept inside (left, bottom, right, top, px): the camera's own rectangle
    (CameraController.world_rect), so the two agree. None: a room with no size, or an HD-2D room (World.move's
    floors bound its walkers)."""
    if getattr(window, "hd2d_world", None) is not None:
        return None
    world_rect = getattr(getattr(window, "camera_controller", None), "world_rect", None)
    return world_rect() if callable(world_rect) else None
