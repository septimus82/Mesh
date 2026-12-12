"""Effect behaviour: a short-lived picture that plays a strip of frames and then removes itself.

Combat feedback (a swing's slash, a heavy impact, a guard shield, a hit spark) that a game draws where something
happened: ``spawn_effect`` makes one at a point and an elevation, so it shows in 2D and HD-2D rooms alike (HD-2D draws
it as a billboard: no tint or fade there, so effects are drawn frames). It never collides, is never solid and never
saved for long: ``seconds`` is always finite (a held effect, such as a guard shield, is renewed by its owner with
``renew``).
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any, cast

import engine.optional_arcade as optional_arcade
from engine.swallowed_exceptions import _log_swallow

from .base import Behaviour, ParamDef
from .registry import register_behaviour

if TYPE_CHECKING:
    from arcade import Sprite

    from engine.game import GameWindow


@register_behaviour(
    "Effect",
    description="Plays a strip of frames from a sheet once (or looping), then removes its entity.",
    config_fields=[
        {"name": "frame_width", "description": "Frame width in the sheet (px)", "type": "int", "default": 32},
        {"name": "frame_height", "description": "Frame height in the sheet (px)", "type": "int", "default": 32},
        {"name": "frames", "description": "How many frames, left to right from the first", "type": "int",
         "default": 1},
        {"name": "start", "description": "The first frame's index in the sheet (row by row)", "type": "int",
         "default": 0},
        {"name": "fps", "description": "Frames per second", "type": "float", "default": 12.0},
        {"name": "loop", "description": "Repeat the frames until the time is up", "type": "bool", "default": False},
        {"name": "seconds", "description": "How long it shows (0: the frames once)", "type": "float", "default": 0.0},
    ],
)
class Effect(Behaviour):
    """Plays its frames, then removes its entity."""

    PARAM_DEFS = {
        "frame_width": ParamDef(int, default=32, description="Frame width in the sheet (px)"),
        "frame_height": ParamDef(int, default=32, description="Frame height in the sheet (px)"),
        "frames": ParamDef(int, default=1, description="How many frames, left to right from the first"),
        "start": ParamDef(int, default=0, description="The first frame's index in the sheet (row by row)"),
        "fps": ParamDef(float, default=12.0, description="Frames per second"),
        "loop": ParamDef(bool, default=False, description="Repeat the frames until the time is up"),
        "seconds": ParamDef(float, default=0.0, description="How long it shows (0: the frames once)"),
    }

    def __init__(self, entity: "Sprite", window: "GameWindow", **config: Any) -> None:
        super().__init__(entity, window, **config)
        self.fps = max(0.1, float(self.config.get("fps", 12.0)))
        self.loop = bool(self.config.get("loop", False))
        count = max(1, int(self.config.get("frames", 1)))
        seconds = float(self.config.get("seconds", 0.0))
        self.remaining = seconds if math.isfinite(seconds) and seconds > 0 else count / self.fps
        self.age = 0.0
        self.textures: list[Any] = []
        sheet = (getattr(entity, "mesh_entity_data", None) or {}).get("sprite")
        assets = getattr(window, "assets", None)
        if sheet and assets is not None:
            try:
                self.textures = list(assets.load_sprite_sheet(str(sheet), int(self.config.get("frame_width", 32)),
                                                              int(self.config.get("frame_height", 32)), count,
                                                              max(0, int(self.config.get("start", 0)))))
            except Exception:  # noqa: BLE001  # REASON: a missing effect sheet must never break the combat it decorates
                _log_swallow("EFCT-001", "Effect: its sheet could not be sliced", once=True)
        self._show(0)

    def renew(self, seconds: float) -> None:
        """Keep showing for at least ``seconds`` more (a held effect: its owner renews it while it lasts)."""
        self.remaining = max(self.remaining, float(seconds))

    def _show(self, index: int) -> None:
        if self.textures:
            texture = self.textures[index % len(self.textures) if self.loop else min(index, len(self.textures) - 1)]
            if self.entity.texture is not texture:
                self.entity.texture = texture
                self._frame_feet(texture)

    def _frame_feet(self, texture: Any) -> None:
        """Its feet are its frame's bottom edge, the same for every frame. (A picture's own hit box hugs what is drawn
        in it, and HD-2D stands a billboard on it: frames drawn at different heights would slide up and down.)"""
        sprite: Any = self.entity
        hitbox = getattr(optional_arcade.arcade, "hitbox", None)
        box = getattr(hitbox, "RotatableHitBox", None)
        if box is None:
            return
        w, h = texture.width / 2, texture.height / 2
        sprite.hit_box = box(((-w, -h), (w, -h), (w, h), (-w, h)), position=(sprite.center_x, sprite.center_y),
                             angle=sprite.angle, scale=sprite.scale)

    def update(self, dt: float) -> None:
        self.age += dt
        self.remaining -= dt
        if self.remaining <= 0:
            self.entity.remove_from_sprite_lists()
            return
        self._show(int(self.age * self.fps))


def spawn_effect(window: Any, sheet: str, x: float, y: float, *, elevation: float = 0.0, frame_width: int = 32,
                 frame_height: int = 32, frames: int = 1, start: int = 0, fps: float = 12.0, loop: bool = False,
                 seconds: float = 0.0, name: str = "effect") -> Any | None:
    """An Effect at (x, y) px, its feet ``elevation`` px up (HD-2D), playing ``frames`` of ``sheet``; None when the
    room can't make it (no scene, no picture). The entity is a plain runtime one (no id, never remembered)."""
    controller = getattr(window, "scene_controller", None)
    if controller is None or not sheet:
        return None
    data = {"name": name, "x": float(x), "y": float(y), "elevation": float(elevation), "sprite": sheet,
            "tag": "effect", "behaviours": ["Effect"],
            "behaviour_config": {"Effect": {"frame_width": int(frame_width), "frame_height": int(frame_height),
                                            "frames": int(frames), "start": int(start), "fps": float(fps),
                                            "loop": bool(loop),
                                            "seconds": float(seconds)}}}
    try:
        sprite = controller._create_sprite(data)
        if sprite is None:
            return None
        sprite.mesh_unsaved = True  # (never written into a save: a loaded game doesn't replay old hits)
        controller.add_sprite_to_layer(sprite, "entities")
    except Exception:  # noqa: BLE001  # REASON: feedback effects are optional; a failure must not stop the attack
        _log_swallow("EFCT-002", "spawn_effect: the effect could not be added", once=True)
        return None
    return sprite


def effect_of(sprite: Any) -> Effect | None:
    """The Effect behaviour on ``sprite`` (to renew a held one)."""
    for behaviour in getattr(sprite, "mesh_behaviours_runtime", None) or ():
        if type(behaviour).__name__ == "Effect":  # (by name, never isinstance: the module may have been reloaded)
            return cast(Effect, behaviour)
    return None
