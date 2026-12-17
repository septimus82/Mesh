from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..events import MeshEventBus
from .base import Behaviour, ParamDef
from .registry import register_behaviour

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow


@register_behaviour(
    "SceneExit",
    description="Triggers a scene change to a target scene/spawn when an event fires.",
    config_fields=[
        {
            "name": "listen_event",
            "type": "string",
            "default": "use_exit",
            "description": "Event name to listen for (e.g. from TriggerZone or Interact).",
        },
        {
            "name": "target_scene",
            "type": "string",
            "default": "",
            "description": "Path to the target scene JSON.",
        },
        {
            "name": "target_spawn",
            "type": "string",
            "default": "",
            "description": "Spawn id in the target scene.",
        },
    ],
)
class SceneExit(Behaviour):
    PARAM_DEFS = {
        "listen_event": ParamDef(str, default="use_exit", description="Event name to listen for."),
        "target_scene": ParamDef(str, default="", description="Target scene path."),
        "target_spawn": ParamDef(str, default="", description="Target spawn id."),
    }

    def __init__(self, entity, window: BehaviourWindow, **config: Any) -> None:
        super().__init__(entity, window, **config)
        self._listen_event: str = self.config.get("listen_event", "use_exit") or "use_exit"
        self._target_scene: str = self.config.get("target_scene", "") or ""
        self._target_spawn: str | None = self.config.get("target_spawn", "") or None

        self._subscription = None
        bus = window.event_bus
        if bus is not None and isinstance(bus, MeshEventBus) and self._listen_event:
            self._subscription = bus.subscribe(self._listen_event, self._on_event)

    def _on_event(self, event: Any) -> None:
        if not self._target_scene:
            return
        queue = getattr(self.window, "queue_scene_change", None)
        if callable(queue):
            queue(self._target_scene, spawn_id=self._target_spawn)
            return
        scene_controller = self.window.scene_controller
        if scene_controller is None:
            return
        scene_controller.queue_scene_change(self._target_scene, self._target_spawn)

    def on_destroy(self) -> None:
        unsubscribe, self._subscription = self._subscription, None
        if unsubscribe is not None:
            unsubscribe()  # the callable MeshEventBus.subscribe returned (the bus has no unsubscribe method)
        on_destroy = getattr(super(), "on_destroy", None)
        if callable(on_destroy):
            on_destroy()
