"""Lighting render helpers.

This module provides render-related utilities for the lighting system.
It has no draw calls: a render plan is worked out from the lights alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .lighting_config import LightConfig


@dataclass(slots=True)
class RenderStats:
    """Statistics from a render pass.

    Attributes:
        lights_drawn: Number of lights rendered.
        shadows_drawn: Number of shadow polygons rendered.
        layer_draws: Number of layer draw calls.
        mask_rendered: Whether shadow mask was rendered.
        fallback_used: Whether fallback rendering was used.
    """

    lights_drawn: int = 0
    shadows_drawn: int = 0
    layer_draws: int = 0
    mask_rendered: bool = False
    fallback_used: bool = False


def compute_render_plan(
    lights: list["LightConfig"],
    shadows_enabled: bool,
    max_lights: int = 32,
) -> list[int]:
    """Compute which lights should be rendered.

    Determines rendering order and which lights to include based
    on limits and shadow requirements.

    Args:
        lights: Light configurations.
        shadows_enabled: Whether shadows are enabled.
        max_lights: Maximum lights to render.

    Returns:
        List of light indices in render order.
    """
    if not lights:
        return []

    # Separate ambient from point lights
    ambient_indices = []
    point_indices = []

    for i, light in enumerate(lights):
        if light.light_type == "ambient":
            ambient_indices.append(i)
        else:
            point_indices.append(i)

    # Ambient lights always first, then point lights
    result = ambient_indices + point_indices

    # Apply limit
    if len(result) > max_lights:
        result = result[:max_lights]

    return result
