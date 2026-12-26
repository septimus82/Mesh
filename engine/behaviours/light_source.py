"""Behaviour that attaches a dynamic light to an entity."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow
    pass

from .base import Behaviour, ParamDef
from .registry import register_behaviour


@register_behaviour(
    "LightSource",
    description="Adds a dynamic light that follows the entity.",
    config_fields=[
        {"name": "radius", "type": "float", "default": 160.0},
        {"name": "color", "type": "string", "default": "#ffffff"},
        {"name": "color_rgba", "type": "array", "default": None},
        {"name": "mode", "type": "string", "default": "soft"},
        {"name": "offset_x", "type": "float", "default": 0.0},
        {"name": "offset_y", "type": "float", "default": 0.0},
        {"name": "enabled", "type": "bool", "default": True},
        {"name": "cookie_id", "type": "string", "default": None},
        {"name": "cookie_scale", "type": "float", "default": 1.0},
        {"name": "cookie_rotation_deg", "type": "float", "default": 0.0},
        {"name": "cookie_offset_px", "type": "array", "default": None},
        {"name": "flicker_enabled", "type": "bool", "default": False, "description": "Whether the light radius should flicker over time."},
        {"name": "flicker_seed", "type": "int", "default": None},
        {
            "name": "flicker_amount",
            "type": "float",
            "default": 20.0,
            "description": "Flicker intensity scale (0..1); values >1 treated as legacy pixel radius.",
        },
        {"name": "flicker_radius_px", "type": "float", "default": None, "description": "Override radius flicker in pixels (legacy)."},
        {"name": "flicker_intensity", "type": "float", "default": None, "description": "Override intensity flicker scale (0..1)."},
        {"name": "flicker_speed", "type": "float", "default": 5.0, "description": "Flicker speed in cycles per second (roughly)."},
        {"name": "flicker_preset", "type": "string", "default": None,
         "description": "How it flickers: candle, torch, fire, faulty or custom (custom: the values below)."},
        {"name": "flicker_strength", "type": "float", "default": 1.0, "description": "How noticeable the flicker is (1 = as the preset)."},
        {"name": "flicker_brightness", "type": "float", "default": None, "description": "Custom: how much it brightens and dims (0..1)."},
        {"name": "flicker_reach", "type": "float", "default": None, "description": "Custom: how much its lit area grows and shrinks (0..0.5)."},
        {"name": "flicker_irregularity", "type": "float", "default": None, "description": "Custom: 0 smooth, 1 restless."},
        {"name": "shafts_enabled", "type": "bool", "default": False},
        {"name": "shafts_length_px", "type": "float", "default": 220.0},
        {"name": "shafts_width_px", "type": "float", "default": 140.0},
        {"name": "shafts_rotation_deg", "type": "float", "default": 0.0},
        {"name": "shafts_alpha", "type": "float", "default": 0.35},
        {"name": "shafts_noise_speed", "type": "float", "default": 0.08},
        {"name": "shafts_noise_amount", "type": "float", "default": 0.15},
    ],
)
class LightSource(Behaviour):
    """Dynamic light tied to an entity."""

    PARAM_DEFS = {
        "radius": ParamDef(float, default=160.0, description="Light radius in pixels"),
        "color": ParamDef(str, default="#ffffff", description="Light color (hex or arcade-compatible)"),
        "color_rgba": ParamDef(list, default=[], description="Light color as RGBA array"),
        "mode": ParamDef(str, default="soft", description="Light mode (soft|hard)"),
        "offset_x": ParamDef(float, default=0.0, description="X offset from entity center"),
        "offset_y": ParamDef(float, default=0.0, description="Y offset from entity center"),
        "enabled": ParamDef(bool, default=True, description="Whether the light is active"),
        "cookie_id": ParamDef(str, default="", description="Cookie texture id/path"),
        "cookie_scale": ParamDef(float, default=1.0, description="Cookie scale relative to light size"),
        "cookie_rotation_deg": ParamDef(float, default=0.0, description="Cookie rotation in degrees"),
        "cookie_offset_px": ParamDef(list, default=[], description="Cookie offset in pixels"),
        "flicker_enabled": ParamDef(bool, default=False, description="Enable animated flicker"),
        "flicker_seed": ParamDef(int, default=0, description="Deterministic flicker seed (0=random)"),
        "flicker_amount": ParamDef(float, default=20.0, description="Flicker intensity scale (0..1); values >1 treated as legacy pixel radius"),
        "flicker_radius_px": ParamDef(float, default=0.0, description="Override radius flicker in pixels"),
        "flicker_intensity": ParamDef(float, default=0.0, description="Override intensity flicker scale (0..1)"),
        "flicker_speed": ParamDef(float, default=5.0, description="Flicker cycles per second"),
        "flicker_preset": ParamDef(str, default="", description="candle, torch, fire, faulty or custom"),
        "flicker_strength": ParamDef(float, default=1.0, description="How noticeable the flicker is (1 = as the preset)"),
        "flicker_brightness": ParamDef(float, default=0.0, description="Custom: brightness variation (0..1)"),
        "flicker_reach": ParamDef(float, default=0.0, description="Custom: reach variation (0..0.5)"),
        "flicker_irregularity": ParamDef(float, default=0.5, description="Custom: 0 smooth, 1 restless"),
        "shafts_enabled": ParamDef(bool, default=False, description="Enable light shafts"),
        "shafts_length_px": ParamDef(float, default=220.0, description="Light shafts length in pixels"),
        "shafts_width_px": ParamDef(float, default=140.0, description="Light shafts width in pixels"),
        "shafts_rotation_deg": ParamDef(float, default=0.0, description="Light shafts rotation in degrees"),
        "shafts_alpha": ParamDef(float, default=0.35, description="Base shafts alpha (0..1)"),
        "shafts_noise_speed": ParamDef(float, default=0.08, description="Shafts noise speed"),
        "shafts_noise_amount": ParamDef(float, default=0.15, description="Shafts noise amount (0..1)"),
    }

    def __init__(self, entity: Any, window: BehaviourWindow, **config: Any) -> None:
        super().__init__(entity, window, **config)
        self._light_handle = None
        enabled = bool(self.config.get("enabled", True))
        lighting = window.lighting
        if enabled and lighting is not None:
            flicker_enabled = bool(self.config.get("flicker_enabled", False))
            flicker_amount = float(self.config.get("flicker_amount", 0.0))
            flicker_radius_px = self.config.get("flicker_radius_px")
            if flicker_radius_px is None and flicker_amount > 1.0:
                flicker_radius_px = flicker_amount
                flicker_amount = 0.0
            self._light_handle = lighting.register_dynamic_light(
                owner=entity,
                radius=float(self.config.get("radius", 160.0)),
                color=self.config.get("color", "#ffffff"),
                color_rgba=self.config.get("color_rgba"),
                mode=str(self.config.get("mode", "soft")),
                offset_x=float(self.config.get("offset_x", 0.0)),
                offset_y=float(self.config.get("offset_y", 0.0)),
                cookie_id=self.config.get("cookie_id"),
                cookie_scale=float(self.config.get("cookie_scale", 1.0)),
                cookie_rotation_deg=float(self.config.get("cookie_rotation_deg", 0.0)),
                cookie_offset_px=self.config.get("cookie_offset_px"),
                flicker_enabled=flicker_enabled,
                flicker_seed=self.config.get("flicker_seed"),
                flicker_speed=float(self.config.get("flicker_speed", 5.0)),
                flicker_amount=flicker_amount,
                flicker_radius_px=flicker_radius_px,
                flicker_intensity=self.config.get("flicker_intensity"),
                flicker_settings={k: v for k, v in self.config.items() if str(k).startswith("flicker_")},
                shafts_enabled=bool(self.config.get("shafts_enabled", False)),
                shafts_length_px=float(self.config.get("shafts_length_px", 220.0)),
                shafts_width_px=float(self.config.get("shafts_width_px", 140.0)),
                shafts_rotation_deg=float(self.config.get("shafts_rotation_deg", 0.0)),
                shafts_alpha=float(self.config.get("shafts_alpha", 0.35)),
                shafts_noise_speed=float(self.config.get("shafts_noise_speed", 0.08)),
                shafts_noise_amount=float(self.config.get("shafts_noise_amount", 0.15)),
            )

    def on_destroy(self) -> None:
        if self.window.lighting is not None:  # (also when it got no light: one made for it before may have taken the last place)
            self.window.lighting.remove_dynamic_lights(self.entity)
