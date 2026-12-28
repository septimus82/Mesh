"""Data-driven cutscene controller for scripted sequences."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from engine.hd2d.world import place_of
from engine.logging_tools import get_logger
from engine.physics_model import feet_y
from engine.schema_validation import validate
from engine.swallowed_exceptions import _log_swallow

if TYPE_CHECKING:
    from engine.behaviour_window import BehaviourWindow

logger = get_logger(__name__)


@dataclass(slots=True)
class CutsceneStep:
    type: str
    data: Dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Cutscene:
    id: str
    steps: List[CutsceneStep]


class CutsceneController:
    """Runs simple step-based cutscenes and blocks player input while active."""

    def __init__(self, window: BehaviourWindow) -> None:
        self.window = window
        self._held: Any = None  # the camera controller a camera step holds in a 2D room (CameraController.hold)
        self.hd2d: Any = None  # an HD-2D room's renderer, for its camera (the tick gives it each frame), or None
        self.cutscenes: dict[str, Cutscene] = {}
        self.active: Optional[Cutscene] = None
        self.step_index: int = -1
        self.step_elapsed: float = 0.0
        self._step_state: dict[str, Any] = {}
        self._dialogue_opened: bool = False  # this frame (see handle_dialogue_input)
        self._plays: int = 0  # cutscenes started or stopped so far: a step that starts another one is told by this

    @property
    def is_running(self) -> bool:
        return self.active is not None

    # ------------------------------------------------------------------
    # Cutscene definitions
    # ------------------------------------------------------------------
    def register_cutscenes(self, entries: list[dict[str, Any]]) -> None:
        for entry in entries:
            cutscene = self._parse_cutscene(entry)
            if cutscene:
                self.cutscenes[cutscene.id] = cutscene

    def load_project_cutscenes(self) -> None:
        """The game project's ``cutscenes.json`` (none is fine), in place of any cutscenes held (a project switch)."""
        self.cutscenes.clear()
        try:
            self.load_from_file("cutscenes.json")
        except FileNotFoundError:
            pass

    def load_from_file(self, path: str) -> None:
        """A relative ``path`` is the game project's (engine.paths.project_root), not the current folder's (#623)."""
        from engine.paths import project_root  # noqa: PLC0415

        p = Path(path)
        if not p.is_absolute():
            p = project_root() / p
        raw = json.loads(p.read_text(encoding="utf-8"))
        validate(raw, "cutscene.schema.json", p)
        raw_entries = raw.get("cutscenes", [])
        self.register_cutscenes([e for e in raw_entries if isinstance(e, dict)])

    def _parse_cutscene(self, payload: dict[str, Any]) -> Optional[Cutscene]:
        cid = str(payload.get("id") or "").strip()
        if not cid:
            return None
        steps_raw = payload.get("steps") or []
        steps: list[CutsceneStep] = []
        for step in steps_raw:
            if not isinstance(step, dict):
                continue
            stype = str(step.get("type") or "").strip().lower()
            if not stype:
                continue
            data = dict(step)
            data.pop("type", None)
            steps.append(CutsceneStep(type=stype, data=data))
        return Cutscene(id=cid, steps=steps)

    # ------------------------------------------------------------------
    # Playback
    # ------------------------------------------------------------------
    def play_cutscene(self, cutscene_id: str) -> bool:
        cs = self.cutscenes.get(cutscene_id)
        if cs is None:
            print(f"[Mesh][Cutscene] Unknown cutscene '{cutscene_id}'")
            return False
        self._release_camera()  # (one that was playing gives the camera back)
        self.active = cs
        self._plays += 1
        self.step_index = 0
        self.step_elapsed = 0.0
        self._step_state = {}
        print(f"[Mesh][Cutscene] Playing '{cutscene_id}'")
        return True

    def saveable_state(self) -> dict[str, Any] | None:
        """The cutscene that is playing, and how far (None when none is): a save taken in the middle of one carries it,
        or loading it would leave the room waiting on events only the rest of the cutscene sends."""
        if self.active is None:
            return None
        return {"id": self.active.id, "step_index": self.step_index, "step_elapsed": self.step_elapsed}

    def restore_state(self, state: dict[str, Any]) -> None:
        """Play the saved cutscene again from its saved step (that step starts over; the ones before it are done)."""
        cutscene_id = str(state.get("id") or "")
        try:  # (parsed before anything starts: a value that is no number plays the cutscene from its first step)
            step_index = max(0, int(state.get("step_index") or 0))
            step_elapsed = max(0.0, float(state.get("step_elapsed") or 0.0))
        except (TypeError, ValueError, OverflowError):
            step_index, step_elapsed = 0, 0.0
        if not cutscene_id or not self.play_cutscene(cutscene_id):
            return
        self.step_index = step_index
        self.step_elapsed = step_elapsed

    def stop(self) -> None:
        self._plays += 1
        self._release_camera()
        self.active = None
        self.step_index = -1
        self.step_elapsed = 0.0
        self._step_state = {}

    def update(self, dt: float) -> None:
        if not self.active:
            return
        if self.step_index >= len(self.active.steps):
            self.stop()
            return
        step = self.active.steps[self.step_index]
        plays, playing = self._plays, self.active
        done = self._update_step(step, dt)
        # (a step that started another cutscene, or stopped this one, has set the next step itself; one that started this
        # same cutscene again goes on as it always did)
        if done and (plays == self._plays or self.active is playing):
            self.step_index += 1
            self.step_elapsed = 0.0
            self._step_state = {}
            if self.step_index >= len(self.active.steps):
                self.stop()

    def handle_dialogue_input(self) -> None:
        """The interact key steps the cutscene's own dialogue box on (#743): nothing else advances owner "cutscene".

        Called after the room's update (engine.game_runtime.tick), so the open box still holds the player on the frame
        this press closes its last line, and the press can't also interact with whoever stands beside them. A press
        on the frame the box opened doesn't skip its first line (as the Dialogue behaviour)."""
        opened, self._dialogue_opened = self._dialogue_opened, False
        ui = self.window.ui_controller
        manager = self.window.input
        if opened or ui is None or manager is None or not ui.is_dialogue_active(owner="cutscene"):
            return
        if manager.was_action_pressed("interact"):
            ui.advance_dialogue(owner="cutscene")

    # ------------------------------------------------------------------
    # Step processing
    # ------------------------------------------------------------------
    def _update_step(self, step: CutsceneStep, dt: float) -> bool:
        stype = step.type
        self.step_elapsed += dt
        data = step.data
        if stype == "wait":
            duration = float(data.get("duration", 0.0))
            return self.step_elapsed >= duration
        if stype == "start_dialogue":
            return self._step_start_dialogue(data)
        if stype == "wait_dialogue_end":
            return self._step_wait_dialogue_end(data)
        if stype == "move_entity":
            return self._step_move_entity(data, dt)
        if stype == "camera_focus":
            return self._step_camera_focus(data)
        if stype == "camera_pan":
            return self._step_camera_pan(data, dt)
        if stype == "set_flag":
            return self._step_set_flag(data)
        if stype == "add_counter":
            return self._step_add_counter(data)
        if stype == "emit_event":
            return self._step_emit_event(data)
        # Unknown step: skip
        return True

    def _find_entity(self, identifier: Any):
        """The scene's sprite named ``identifier`` (SceneController.find_entity), or None.

        A target that isn't in the scene is a guarded no-op, as every step has always treated it: the step ends
        (start_dialogue then looks for the dialogue on any sprite) and a warning names it. Errors from the lookup
        itself are not caught."""
        sc = self.window.scene_controller
        if sc is None:
            return None
        sprite = sc.find_entity(identifier)
        if sprite is None:
            logger.warning(
                "[Mesh][Cutscene] '%s': target %r is not in the scene",
                getattr(self.active, "id", "?"),
                identifier,
            )
        return sprite

    def _step_move_entity(self, data: dict[str, Any], dt: float) -> bool:
        target_name = data.get("entity") or data.get("target")
        sprite = self._find_entity(target_name)
        if sprite is None:
            return True
        dest_x = float(data.get("x", sprite.center_x))
        dest_y = float(data.get("y", sprite.center_y))
        duration = max(0.001, float(data.get("duration", 0.0)))
        state = self._step_state
        if not state:
            state["start_x"] = sprite.center_x
            state["start_y"] = sprite.center_y
        start_x = state.get("start_x", sprite.center_x)
        start_y = state.get("start_y", sprite.center_y)
        t = min(1.0, self.step_elapsed / duration)
        sprite.center_x = start_x + (dest_x - start_x) * t
        sprite.center_y = start_y + (dest_y - start_y) * t
        # (its height stays: engine.hd2d.runtime.put_down_the_moved, when it is over; the place, so that a height a
        # script gives it later, also while it is hidden, is no longer taken for this)
        sprite.mesh_hd2d_carried = place_of(sprite)
        return t >= 1.0

    def _step_camera_focus(self, data: dict[str, Any]) -> bool:
        target_name = data.get("entity") or data.get("target")
        sprite = self._find_entity(target_name) if target_name else None
        if sprite is None:
            return True
        self._set_camera_position(sprite.center_x, sprite.center_y)
        if self.hd2d is not None:
            self.hd2d.look = (sprite.center_x, feet_y(sprite), self.hd2d.elevation_of(sprite),
                              (abs(sprite.width), abs(sprite.height)))
        return True

    def _step_camera_pan(self, data: dict[str, Any], dt: float) -> bool:
        cam = self.window.camera_controller
        if cam is None or cam.camera is None:
            return True
        dest_x = float(data.get("x", 0.0))
        dest_y = float(data.get("y", 0.0))
        duration = max(0.001, float(data.get("duration", 0.0)))
        state = self._step_state
        # (a pan whose hold was let go while it ran, by a room change, goes on without holding: it doesn't hold the new room)
        first = not state
        hold = first or getattr(cam, "hold", None) is not None
        if first:
            cx, cy = cam.get_camera_center()
            state["start_x"] = cx
            state["start_y"] = cy
            if self.hd2d is not None:  # (from where its camera looks now to the floor at (x, y) nearest that level)
                a = self.hd2d.looking_at()
                state["path_3d"] = a, (dest_x, dest_y, self.hd2d.floor_px(dest_x, dest_y, a[2]))
        start_x = state.get("start_x", 0.0)
        start_y = state.get("start_y", 0.0)
        t = min(1.0, self.step_elapsed / duration)
        nx = start_x + (dest_x - start_x) * t
        ny = start_y + (dest_y - start_y) * t
        self._set_camera_position(nx, ny, hold=hold)
        if self.hd2d is not None and "path_3d" in state:
            a, b = state["path_3d"]
            self.hd2d.look = (*(p + (q - p) * t for p, q in zip(a, b)), None)
        return t >= 1.0

    def _step_set_flag(self, data: dict[str, Any]) -> bool:
        gs = self.window.game_state_controller
        if gs is None:
            return True
        name = data.get("name") or data.get("flag")
        value = data.get("value", True)
        gs.set_flag(str(name), bool(value))
        return True

    def _step_add_counter(self, data: dict[str, Any]) -> bool:
        gs = self.window.game_state_controller
        if gs is None:
            return True
        name = data.get("name") or data.get("counter")
        delta = data.get("delta", 0)
        gs.add_counter(str(name), float(delta))
        return True

    def _step_emit_event(self, data: dict[str, Any]) -> bool:
        bus = self.window.event_bus
        event_type = data.get("event") or data.get("name")
        if bus is not None and event_type:
            try:
                bus.emit(event_type, **{k: v for k, v in data.items() if k not in {"type", "event", "name"}})
            except Exception as exc:  # noqa: BLE001  # REASON: runtime fallback isolation
                logger.error("[Mesh][Cutscene] emit_event failed: %s", exc)
        return True

    def _step_start_dialogue(self, data: dict[str, Any]) -> bool:
        """Start a dialogue; returns immediately and rely on wait_dialogue_end to block."""
        entries = data.get("entries") or data.get("lines")
        speaker = data.get("speaker") or ""
        text = data.get("text")
        target_id = str(data.get("target") or "").strip()
        dialogue_id = str(data.get("dialogue_id") or "").strip()
        node_id = data.get("node_id")
        if target_id or dialogue_id:
            target = self._find_entity(target_id) if target_id else None
            candidates = [target] if target is not None else list(getattr(self.window.scene_controller, "all_sprites", []) or [])
            try:
                for entity in candidates:
                    for behaviour in getattr(entity, "mesh_behaviours_runtime", None) or []:
                        if type(behaviour).__name__ != "DialogueRunnerBehaviour":
                            continue
                        if dialogue_id and getattr(behaviour, "dialogue_id", "") != dialogue_id:
                            continue
                        behaviour.start(node_id if isinstance(node_id, str) and node_id else None)
                        return True
            except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
                _log_swallow("CUTS-001", "engine/cutscene_controller.py start_dialogue behaviour.start", once=True)
            return True
        owner = "cutscene"
        ui = self.window.ui_controller
        if entries is None and text:
            entries = [{"speaker": speaker, "text": text}]
        if ui is not None and entries:
            try:
                self._dialogue_opened = bool(ui.show_dialogue(entries, owner=owner))
            except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
                _log_swallow("CUTS-002", "engine/cutscene_controller.py start_dialogue ui.show_dialogue", once=True)
        return True

    def _step_wait_dialogue_end(self, data: dict[str, Any]) -> bool:  # noqa: ARG002
        """Block until dialogue owned by cutscene is closed."""
        ui = self.window.ui_controller
        if ui is None:
            return True
        return not ui.is_dialogue_active(owner="cutscene")

    def _release_camera(self) -> None:
        """The camera goes back to the character it follows. (Where a camera step puts it, it stays until the next one
        or the cutscene's end: an HD-2D room's own, Hd2dRenderer.look, inside the room's camera bounds; a 2D room's
        CameraController.hold.)"""
        if self.hd2d is not None:
            self.hd2d.look = None
        if self._held is not None:
            self._held.hold, self._held = None, None

    def _set_camera_position(self, x: float, y: float, *, hold: bool = True) -> None:
        cam = self.window.camera_controller
        if cam is None or cam.camera is None:
            return
        camera = cam.camera
        if self.hd2d is None and hold:
            cam.hold, self._held = (x, y), cam  # (a 2D room's follow doesn't pull it back, until the cutscene ends)
        mover = getattr(camera, "move_to", None)
        if callable(mover):
            try:
                mover((x, y))
                return
            except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
                _log_swallow("CUTS-004", "engine/cutscene_controller.py blanket swallow", once=True)
        try:
            camera.position = (x, y)
        except Exception:  # noqa: BLE001  # REASON: runtime fallback isolation
            _log_swallow("CUTS-005", "engine/cutscene_controller.py blanket swallow", once=True)
