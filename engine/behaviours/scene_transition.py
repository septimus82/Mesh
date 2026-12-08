"""Behaviour that loads a different scene when triggered."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Dict

if TYPE_CHECKING:
    from arcade import Sprite

import engine.optional_arcade as optional_arcade
from engine.hd2d.world import door_level, same_level

from ..events import MeshEvent
from .base import Behaviour, ParamDef
from .registry import register_behaviour


def entity_hidden_by_show_when(entity: Any) -> bool:
    """Whether a ConditionalActivator on ``entity`` keeps it hidden now. By the behaviour's name, as ``water.active``
    does: a module imported again (the headless import sweep test) registers a new class, which ``isinstance``
    against the old one misses. The door's rule, and the minimap's."""
    return any(type(b).__name__ == "ConditionalActivator" and not b._requirements_met()
               for b in getattr(entity, "mesh_behaviours_runtime", None) or ())


@register_behaviour(
    "SceneTransition",
    description="Requests a new scene when the player interacts or an event fires.",
    config_fields=[
        {
            "name": "target_scene",
            "description": "Path to the JSON scene that should load",
            "type": "string",
            "default": "",
        },
        {
            "name": "spawn_id",
            "description": "Optional spawn marker ID to use in the destination scene",
            "type": "string",
            "default": "",
        },
        {
            "name": "spawn_point",
            "description": "Alias for spawn_id",
            "type": "string",
            "default": "",
        },
        {
            "name": "allow_interact",
            "description": "If true, allow the player interact button to trigger the transition",
            "type": "bool",
            "default": True,
        },
        {
            "name": "event_type",
            "description": "Optional Mesh event name that triggers the transition",
            "type": "string",
            "default": "",
        },
        {
            "name": "event_field",
            "description": "Optional payload field to check before reacting to the event",
            "type": "string",
            "default": "",
        },
        {
            "name": "event_value",
            "description": "Optional value that event_field must equal",
            "type": "string",
            "default": "",
        },
        {
            "name": "once",
            "description": "Prevent the transition from firing more than once",
            "type": "bool",
            "default": False,
        },
    ],
)
class SceneTransition(Behaviour):
    """Allows scenes to change via player interaction or scripted events."""

    PARAM_DEFS = {
        "target_scene": ParamDef(str, default="", description="Path to the JSON scene that should load"),
        "spawn_id": ParamDef(str, default="", description="Optional spawn marker ID"),
        "allow_interact": ParamDef(bool, default=True, description="Allow player interact button to trigger"),
        "trigger_on_touch": ParamDef(bool, default=False, description="Trigger transition on collision"),
        "target_tag": ParamDef(str, default="player", description="Tag of entity that triggers collision"),
        "event_type": ParamDef(str, default="", description="Mesh event name that triggers the transition"),
        "event_field": ParamDef(str, default="", description="Payload field to check"),
        "event_value": ParamDef(str, default="", description="Optional value that event_field must equal"),
        "once": ParamDef(bool, default=False, description="Prevent the transition from firing more than once"),
        "area_width": ParamDef(float, default=0.0, description="Width of the area walking into triggers (0: the picture)"),
        "area_height": ParamDef(float, default=0.0, description="Height of that area (0: the picture)"),
        "area_at": ParamDef(str, default="centre",
                            description="Where that area is centred: the picture's centre, or its base (where an "
                                        "HD-2D billboard stands)"),
    }

    def __init__(self, entity: Any, window: Any, **config: Any) -> None:
        merged = self._merge_entity_data(entity, config)
        super().__init__(entity, window, **merged)
        self.entity_name = getattr(entity, "mesh_name", "<unnamed>")
        self.target_scene = str(
            merged.get("target_scene")
            or merged.get("scene")
            or merged.get("target")
            or ""
        ).strip()
        self.spawn_id = str(
            merged.get("spawn_id")
            or merged.get("target_spawn")
            or merged.get("spawn_point")
            or ""
        ).strip()
        self.allow_interact = bool(merged.get("allow_interact", merged.get("interact", True)))
        self.trigger_on_touch = bool(merged.get("trigger_on_touch", False))
        self.target_tag = str(merged.get("target_tag", "player")).strip()
        self.event_type = str(merged.get("event_type", merged.get("trigger_event", ""))).strip()
        self.event_field = str(merged.get("event_field", merged.get("payload_field", ""))).strip()
        raw_value = merged.get("event_value", merged.get("payload_value"))
        self.event_value = str(raw_value).strip() if raw_value not in (None, "") else None
        self.once = bool(merged.get("once", False))
        # A passage without a picture (or over painted map art) is an area, not its placeholder picture's box.
        try:
            self.area = (max(0.0, float(merged.get("area_width") or 0)), max(0.0, float(merged.get("area_height") or 0)))
        except (TypeError, ValueError):
            self.area = (0.0, 0.0)
        # An HD-2D door stands on its picture's bottom edge, so its doorway is there, not at the picture's centre.
        self.area_at = "base" if str(merged.get("area_at") or "").strip().lower() == "base" else "centre"
        self.config.update(
            {
                "target_scene": self.target_scene,
                "spawn_id": self.spawn_id,
                "allow_interact": self.allow_interact,
                "trigger_on_touch": self.trigger_on_touch,
                "target_tag": self.target_tag,
                "event_type": self.event_type,
                "event_field": self.event_field,
                "event_value": self.event_value,
                "once": self.once,
            },
        )
        self._triggered = False
        self._requested = False  # a touch door has asked for its room (or was arrived in) and the player is still in it
        self._looked = False  # a touch door has had an update with touch on (whoever is in its doorway then came in there)
        if not self.target_scene:
            self._log("SceneTransition has no target_scene configured")

    @staticmethod
    def _merge_entity_data(entity: Sprite, config: Dict[str, Any] | None) -> Dict[str, Any]:
        data = dict(getattr(entity, "mesh_entity_data", {}) or {})
        if config:
            data.update(config)
        return data

    def update(self, dt: float) -> None:
        if not self.trigger_on_touch or self._triggered:
            self._looked = False  # (touch turned on later: whoever is in its doorway then was already there)
            return
        actor = self._touching_actor()
        if actor is None:
            self._requested = False  # out of the doorway: walking back in is a new crossing
        elif not self._looked:
            # In its doorway at its first look: the room loaded with the player there (a door's arrival spot, a save
            # loaded, a respawn, a reload), or the door was made or its touch turned on where they stand. They came in
            # there, not through it: already crossed until they step out (rooms no longer send the player back and
            # forth), as the net authority's doors (mesh_net.world.World._enter). Hidden or flag-locked doors take
            # this look too, so one shown or unlocked while the player stands in it asks only if they walked in.
            self._requested = True
        elif not self._requested and not self.hidden_by_show_when():  # one request per crossing, not per frame (E31)
            self._trigger_transition(reason="collision", actor=actor)
        self._looked = True

    def _touching_actor(self) -> Any:
        # Find entities with target_tag
        scene_controller = getattr(self.window, "scene_controller", None)
        if not scene_controller:
            return None

        candidates = []
        for sprite in scene_controller.all_sprites:
            if sprite is not self.entity and getattr(sprite, "mesh_tag", "") == self.target_tag:
                candidates.append(sprite)

        if not candidates:
            return None
        # An HD-2D room: only for a candidate on the door's level (engine.hd2d.world.door_level and same_level, as the
        # net authority's doors); a 2D room has no World, and every candidate is on it.
        world = getattr(self.window, "hd2d_world", None)
        if self.area[0] > 0 and self.area[1] > 0:
            x = float(self.entity.center_x)
            y = float(self.entity.bottom if self.area_at == "base" else self.entity.center_y)
            half_w, half_h = self.area[0] / 2, self.area[1] / 2
            for candidate in candidates:
                if (candidate.left < x + half_w and candidate.right > x - half_w
                        and candidate.bottom < y + half_h and candidate.top > y - half_h
                        and same_level(world, door_level(world, self._doorway(x, y, *self.area)), candidate)):
                    return candidate
            return None
        # Sprite against sprite (their hit boxes), not through a SpriteList made for the check: a SpriteList holds GPU
        # buffers, and a sprite keeps every list it joins, so one per update grew the GPU's buffers without end.
        check = optional_arcade.arcade.check_for_collision
        for candidate in candidates:
            if check(self.entity, candidate) and same_level(world, door_level(world, self._doorway(
                    self.entity.center_x, self.entity.bottom, self.entity.width, self.entity.height)), candidate):
                return candidate
        return None

    def _doorway(self, x: Any, y: Any, width: Any, height: Any) -> SimpleNamespace:
        """The door's doorway for door_level: the area at (x, y), or a picture door's picture standing on its base
        (in an HD-2D room a picture stands on its bottom edge: its middle is up in the wall behind)."""
        return SimpleNamespace(center_x=x, center_y=y, width=width, height=height,
                               mesh_entity_data=getattr(self.entity, "mesh_entity_data", None))

    def hidden_by_show_when(self) -> bool:
        """Whether its "Show when" (a ConditionalActivator on the door) keeps it hidden now, by the flags as they are
        now: a hidden door isn't there to walk through, as one isn't there to use with the interact key
        (``engine.interaction``)."""
        return entity_hidden_by_show_when(self.entity)

    def on_interact(self, window: Any, actor: Any) -> None:  # noqa: D401
        if not self.allow_interact:
            return
        self._trigger_transition(reason="interact", actor=actor)

    def can_interact_with(self, _actor: Any) -> bool:
        if not self.allow_interact:
            return False
        if not self.target_scene:
            return False
        if self.once and self._triggered:
            return False
        getter = getattr(self.window, "get_flag", None)
        if callable(getter):
            from engine.scene_entity_gating import runtime_entity_passes_flag_gates  # noqa: PLC0415

            return bool(runtime_entity_passes_flag_gates(self.entity, get_flag=getter))
        return True

    def get_interact_label(self, _actor: Any | None = None) -> str | None:
        return str(getattr(self.entity, "mesh_name", "") or "Door").strip() or "Door"

    def subscribed_event_types(self) -> frozenset[str] | None:
        return frozenset({self.event_type}) if self.event_type else frozenset()

    def on_event(self, event: MeshEvent) -> None:  # noqa: D401
        if not self.event_type or event.type != self.event_type:
            return
        if self.event_field:
            payload = event.payload or {}
            candidate = payload.get(self.event_field)
            if self.event_value is not None:
                if str(candidate) != self.event_value:
                    return
            elif candidate is None:
                return
        self._trigger_transition(reason=f"event:{event.type}")

    def _trigger_transition(self, *, reason: str, actor: Sprite | None = None) -> None:
        if not self.target_scene:
            return
        from engine.scene_entity_gating import runtime_entity_passes_flag_gates  # noqa: PLC0415

        getter = getattr(self.window, "get_flag", None)
        if callable(getter) and not runtime_entity_passes_flag_gates(self.entity, get_flag=getter):
            return
        if self.once and self._triggered:
            return
        from engine.scene_runtime.transitions import menu_fade_running  # noqa: PLC0415

        controller = getattr(self.window, "scene_controller", None)
        if menu_fade_running(controller):
            return  # (a door doesn't take over a menu / load / New Game change that is fading out: E31)
        if self.once:
            self._triggered = True
        self._requested = True  # (a touch door asks once per crossing; set first so an emit that re-enters can't ask twice)
        try:
            self._ask(reason, actor, controller)
        except Exception:
            self._requested = False  # (nothing was asked: the next frame in the doorway tries again, as it always did)
            raise

    def _ask(self, reason: str, actor: Sprite | None, controller: Any) -> None:
        spawn_id = self.spawn_id or None
        if spawn_id:
            setter = getattr(self.window, "set_next_spawn_point", None)
            if callable(setter):
                setter(spawn_id)
        emitter = getattr(self.window, "emit_signal", None)
        if callable(emitter):
            payload = {
                "entity": self.entity_name,
                "reason": reason,
                "target_scene": self.target_scene,
                "spawn_id": spawn_id,
                "actor": getattr(actor, "mesh_name", None) if actor else None,
            }
            emitter("scene_transition", **payload)
        self._log(
            f"Transitioning to '{self.target_scene}'"
            + (f" via spawn '{spawn_id}'" if spawn_id else "")
        )
        requester = getattr(self.window, "request_scene_change", None)
        if callable(requester):
            requester(self.target_scene)  # (this clears any carry mark: a door marks it after)
            if controller is not None:
                controller._carry_player_hp = True  # the player's HP goes through the door (N1)

    def _log(self, message: str) -> None:
        logger = getattr(self.window, "console_log", None)
        if callable(logger):
            logger(message)
        else:
            print(f"[Mesh][SceneTransition] {message}")
