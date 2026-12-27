from __future__ import annotations

from typing import Any

from engine.scene_lifecycle_controller import handle_pending_scene_change, handle_pending_scene_load
from engine.scene_update_model import UpdateInputs, UpdateStep, build_update_plan


class SceneUpdateController:
    def handle_update(self, delta_time: float, controller: Any) -> None:
        inputs = UpdateInputs(
            pending_scene_load=bool(getattr(controller, "_pending_scene_path", None)),
            pending_scene_change=bool(getattr(controller, "_pending_scene_change", None)),
            paused=bool(getattr(controller.window, "paused", False)),
        )
        plan = build_update_plan(inputs)
        for step in plan.steps:
            if step == UpdateStep.PENDING_SCENE_LOAD:
                handle_pending_scene_load(controller)
                self._settle_camera(controller, delta_time)
                return
            if step == UpdateStep.PENDING_SCENE_CHANGE:
                handle_pending_scene_change(controller)
                self._settle_camera(controller, delta_time)
                return
            if step == UpdateStep.PRE_UPDATE:
                controller._pre_update_behaviour_stage(delta_time)
                continue
            if step == UpdateStep.UPDATE_BEHAVIOUR:
                controller._update_behaviour_stage(delta_time)
                continue
            if step == UpdateStep.UPDATE_MOVEMENT:
                controller._update_movement_stage(delta_time)
                continue
            if step == UpdateStep.UPDATE_ANIMATION:
                controller._update_animation_stage(delta_time)
                continue
            if step == UpdateStep.LATE_UPDATE:
                controller._late_update_stage(delta_time)
                continue

    @staticmethod
    def _settle_camera(controller: Any, delta_time: float) -> None:
        """A room that just loaded returns before its behaviours run, so the picture drawn next would show the last
        room's camera: its camera follow runs once now, which puts the camera on the player (the room's first follow)."""
        if getattr(getattr(controller.window, "camera_controller", None), "arrival_at", None) is None:
            return
        for sprite in controller._iter_layered_sprites():
            for behaviour in getattr(sprite, "mesh_behaviours_runtime", ()):
                if getattr(behaviour, "places_camera", False):
                    behaviour.update(delta_time)

    def invalidate(self, _reason: str | None = None) -> None:
        return
