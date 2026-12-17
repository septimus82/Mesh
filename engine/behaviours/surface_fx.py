"""Footstep effects (``engine.surface_fx``): the character leaves dust, footprints and wet prints matching the ground
it walks on. Cosmetic only (no movement, collision, save or network change); a step in water is the water's own
(``WaterSurface``'s ripples), and only wets the feet. Rain-wet ground (``fx.ground_wet``) takes wet prints.

Steps are timed by how far the feet actually move (a wall, a stop or turning on the spot makes none), or, with
``contact_frames``, by the frames of its Animator's walk where a foot comes down (read, never changed)."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from engine import surface_fx as fx
from engine.physics_model import feet_y

from .base import Behaviour, ParamDef
from .registry import register_behaviour

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow


@register_behaviour(
    "SurfaceFX",
    description="Footstep effects: dust, footprints and wet prints matching the ground it walks on.",
    config_fields=[
        {"name": "enabled", "description": "On", "type": "bool", "default": True},
        {"name": "preset", "description": "standard, subtle or strong", "type": "string", "default": "standard"},
        {"name": "dust", "description": "Dust, 0-2 (-1: the preset's)", "type": "float", "default": -1.0},
        {"name": "footprint_lifetime", "description": "How long a footprint lasts, s (-1: the preset's)",
         "type": "float", "default": -1.0},
        {"name": "wet_prints", "description": "Wet footprints out of water or on rain-wet ground", "type": "bool",
         "default": True},
    ],
)
class SurfaceFX(Behaviour):
    PARAM_DEFS = {  # what engine.surface_fx.parse_settings reads (checked there; Studio and AI: set_behaviour_param)
        "enabled": ParamDef(bool, default=True, description="On"),
        "preset": ParamDef(str, default="standard", description="standard, subtle or strong"),
        "dust": ParamDef(float, default=-1.0, description="Dust, 0-2 (-1: the preset's)"),
        "footprint_lifetime": ParamDef(float, default=-1.0, description="How long a footprint lasts, s (-1: the preset's)"),
        "footprint_opacity": ParamDef(float, default=-1.0, description="How dark a fresh footprint is, 0-1 (-1: the preset's)"),
        "wet_prints": ParamDef(bool, default=True, description="Wet footprints out of water or on rain-wet ground"),
        "stride": ParamDef(float, default=0.0, description="A step every this many px walked (0: from its height)"),
        "contact_frames": ParamDef(list, default=[], description="Its walk's frames where a foot comes down (empty: "
                                   "by distance walked)"),
    }

    def __init__(self, entity: Any, window: BehaviourWindow, **config: Any) -> None:
        own = {k: v for k, v in config.items() if k in self.PARAM_DEFS}
        super().__init__(entity, window, **own)
        try:
            self.settings: fx.Settings | None = fx.parse_settings(own)
        except fx.SurfaceFxError as exc:
            self.settings = None
            from engine.logging_tools import get_logger  # noqa: PLC0415

            get_logger(__name__).error("[Mesh][SurfaceFX] %s: off: %s", getattr(entity, "mesh_name", "?"), exc)
            return
        height = abs(float(getattr(entity, "height", 48.0) or 48.0))
        self.clock = fx.StepClock(self.settings.stride or max(fx.MIN_STRIDE, height * fx.AUTO_STRIDE))
        self._last: tuple[float, float] | None = None
        self._way = (0.0, -1.0)  # the way it last walked (a unit vector)
        self._frame: int | None = None  # its Animator's frame last update
        self.side = 1  # the foot that comes down next: 1 right, -1 left
        self.steps = 0
        self.wet = 0  # wet prints still to leave
        self.wet_until = 0.0  # (the room's clock) the feet are dry again
        self._was_in_water = False

    def _contact(self) -> bool | None:
        """With contact frames: whether its Animator's frame just moved onto one (None: timed by distance). Only the
        frame counts, never its clip: a directional turn keeps the frame (#778), so turning on a contact frame is no
        second step."""
        frames = self.settings.contact_frames if self.settings is not None else ()
        if not frames:
            return None
        for behaviour in getattr(self.entity, "mesh_behaviours_runtime", None) or ():
            if type(behaviour).__name__ == "Animator":
                now = int(getattr(behaviour, "frame_index", 0))
                came = now != self._frame and now in frames
                self._frame = now
                return came
        return None

    def update(self, dt: float) -> None:
        settings = self.settings
        if settings is None or not settings.enabled:
            return
        here = (float(self.entity.center_x), feet_y(self.entity))
        last, self._last = self._last, here
        if last is None:
            return
        dx, dy = here[0] - last[0], here[1] - last[1]
        moved = math.hypot(dx, dy)
        contact = self._contact()
        if 0.0 < moved <= fx.TELEPORT_PX:
            self._way = (dx / moved, dy / moved)
        if self.clock.advance(moved, dt, contact):
            self._step(moved / dt if dt > 0 else 0.0)

    def _step(self, speed: float) -> None:
        settings = self.settings
        assert settings is not None
        from engine.hd2d.world import elevation_of  # noqa: PLC0415

        x, y = float(self.entity.center_x), feet_y(self.entity)
        surface, z = fx.surface_at(self.window, x, y, elevation_of(self.entity))
        self.steps += 1
        self.side = -self.side
        marks = fx.marks_of(self.window)
        if surface == "water":
            self._was_in_water = True
            return  # (the water's own ripple: nothing here)
        if self._was_in_water:  # out of the water: the feet are wet for a while
            self._was_in_water = False
            if settings.wet_prints:
                self.wet, self.wet_until = fx.WET_STEPS, marks.time + fx.WET_SECONDS
        if self.wet and marks.time >= self.wet_until:
            self.wet = 0
        soaked = settings.wet_prints and surface in fx.WET_PRINTS and fx.ground_wet(self.window, x, y, z)
        wet = (self.wet > 0 or soaked) and surface in fx.WET_PRINTS
        if wet or surface in fx.DRY_PRINTS:
            corners = fx.print_corners(getattr(self.window, "hd2d_world", None), x, y, z, self._way, self.side)
            if corners is not None:
                if wet:
                    fade = 1.0 if soaked else 0.4 + 0.6 * self.wet / fx.WET_STEPS  # (fainter, to 0.5 of a fresh one)
                    fx.add_print(self.window, corners, fx.WET_RGB, settings.opacity * fade, settings.lifetime)
                else:
                    fx.add_print(self.window, corners, fx.PRINT_RGB[surface or ""], settings.opacity, settings.lifetime)
        if self.wet and wet:
            self.wet -= 1
        count = 0 if soaked else fx.puff_count(speed, settings.dust, surface)
        if count:
            fx.add_puffs(self.window, x, y, z, self._way, count, fx.intensity(speed), fx.DUST_RGB[surface or ""],
                         self.steps, fx.DUST.get(surface or "", 0.0) * settings.dust)
