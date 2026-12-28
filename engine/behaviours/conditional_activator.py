"""Show when. The room's loader and engine.scene_runtime.live_conditions keep an object out of the room while its flags
don't allow (2026-12-28: gone, not just unseen). This behaviour still hides and un-walls an object a game makes itself,
which they don't cover."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import engine.optional_arcade as optional_arcade

from .base import Behaviour, ParamDef
from .registry import register_behaviour
from .utils import flag_names, merge_entity_data

if TYPE_CHECKING:  # pragma: no cover - typing only

    from engine.behaviour_window import BehaviourWindow


@register_behaviour(
    "ConditionalActivator",
    description="Show when: the object is in the room only while its flags allow (not there at all otherwise).",
    config_fields=[
        {
            "name": "require_flags",
            "description": "List of flag names that must be true",
            "type": "array",
            "default": [],
        },
        {
            "name": "forbid_flags",
            "description": "List of flag names that must remain false",
            "type": "array",
            "default": [],
        },
        {
            "name": "refresh_rate",
            "description": "Seconds between requirement checks (0 = every frame)",
            "type": "float",
            "default": 0.0,
        },
    ],
)
class ConditionalActivator(Behaviour):
    """Toggles sprite visibility + collision membership based on quest flags."""

    PARAM_DEFS = {
        "require_flags": ParamDef(list, default=[], description="List of flag names that must be true"),
        "forbid_flags": ParamDef(list, default=[], description="List of flag names that must remain false"),
        "refresh_rate": ParamDef(float, default=0.0, description="Seconds between requirement checks (0 = every frame)"),
    }

    def __init__(self, entity: Any, window: BehaviourWindow, **config: Any) -> None:
        merged = merge_entity_data(entity, config)
        super().__init__(entity, window, **merged)

        require_source = merged.get("require_flags") or merged.get("flags")
        forbid_source = merged.get("forbid_flags") or merged.get("forbidden_flags")
        self.require_flags = flag_names(require_source)
        self.forbid_flags = flag_names(forbid_source)
        self.refresh_rate = max(0.0, float(self.config.get("refresh_rate", 0.0) or 0.0))
        self.config["require_flags"] = list(self.require_flags)
        self.config["forbid_flags"] = list(self.forbid_flags)
        self._time_until_check = 0.0
        # Behaviours are built before the loader marks the sprite solid, so read the entity's data.
        data = getattr(entity, "mesh_entity_data", None) or {}
        self._was_solid = bool(data.get("solid", getattr(entity, "mesh_is_solid", False)))
        self._visible_when_active = bool(getattr(entity, "visible", True))
        self._active: bool | None = None
        self._hides = False
        # Only the look here: the loader adds a solid sprite to the solid list after this constructor (adding it now
        # as well made the scene fail to load, "Sprite already in SpriteList"). The first update sets the solidity.
        self._apply_state(self._requirements_met(), solids=False)
        self._active = None

    def update(self, dt: float) -> None:  # noqa: D401
        if self.refresh_rate > 0.0:
            self._time_until_check -= dt
            if self._time_until_check > 0.0:
                return
            self._time_until_check = self.refresh_rate
        desired = self._requirements_met()
        self._apply_state(desired)

    def _requirements_met(self) -> bool:
        window = getattr(self, "window", None)
        getter = getattr(window, "get_flag", None)
        if not callable(getter):
            return not self.require_flags and not self.forbid_flags
        for flag in self.require_flags:
            if not getter(flag):
                return False
        for flag in self.forbid_flags:
            if getter(flag):
                return False
        return True

    def _apply_state(self, enabled: bool, *, solids: bool = True) -> None:
        if self._active is not None and self._active == enabled:
            return
        self._active, self._hides = enabled, not enabled
        sprite = self.entity
        sprite.visible = bool(self._visible_when_active and enabled)
        sprite.alpha = 255 if sprite.visible else 0
        if self._was_solid and solids:
            if enabled:
                self._ensure_in_solids()
            else:
                self._remove_from_solids()

    @property
    def holds_wall(self) -> bool:
        """It keeps a solid object out of the walls now (engine.scene_runtime.live_conditions: still a wall of its own)."""
        return self._was_solid and self._hides

    def on_destroy(self) -> None:
        """Hidden by it: its own look again, for the behaviours an object that comes back is given anew."""
        if self._hides and self._visible_when_active:
            self.entity.visible, self.entity.alpha = True, 255

    def _solids(self) -> Any:
        """The list movement collides with. It lives on the scene controller: looking for it on the window (which
        has none) made hiding a solid object leave it blocking the way, invisible."""
        controller = getattr(self.window, "scene_controller", None)
        solids = getattr(controller, "solid_sprites", None)
        return solids if solids is not None else getattr(self.window, "solid_sprites", None)

    def _ensure_in_solids(self) -> None:
        solids = self._solids()
        if not isinstance(solids, optional_arcade.arcade.SpriteList):
            return
        if self.entity not in solids and not getattr(self.entity, "mesh_wall_waits", False):  # (the player stands in it)
            solids.append(self.entity)

    def _remove_from_solids(self) -> None:
        setattr(self.entity, "mesh_wall_waits", False)  # (not waiting for the player to step off any more)
        solids = self._solids()
        if not isinstance(solids, optional_arcade.arcade.SpriteList):
            return
        try:
            solids.remove(self.entity)
        except ValueError:
            pass
