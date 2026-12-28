"""A cutscene that another one starts (an event its step sends) plays from its own first step, and is not cut short
when the one that started it was on its last step."""

from __future__ import annotations

from typing import Any, cast

import pytest

from engine.cutscene_controller import CutsceneController
from engine.events import MeshEventBus

pytestmark = [pytest.mark.fast]


class _GameState:
    def __init__(self) -> None:
        self.flags: dict[str, bool] = {}

    def set_flag(self, name: str, value: bool = True) -> None:
        self.flags[name] = bool(value)


class _Window:
    def __init__(self) -> None:
        self.event_bus = MeshEventBus()
        self.game_state_controller = _GameState()
        self.scene_controller = None
        self.camera_controller = None
        self.ui_controller = None


def _controller(first: list[dict[str, object]]) -> tuple[CutsceneController, _Window]:
    window = _Window()
    controller = CutsceneController(cast(Any, window))
    controller.register_cutscenes([
        {"id": "first", "steps": first},
        {"id": "second", "steps": [{"type": "set_flag", "name": "second_1"}, {"type": "wait", "duration": 1.0},
                                   {"type": "set_flag", "name": "second_3"}]}])
    window.event_bus.subscribe("go", lambda _event: controller.play_cutscene("second"))
    return controller, window


def test_the_one_it_starts_begins_at_its_first_step() -> None:
    controller, window = _controller([{"type": "emit_event", "event": "go"}, {"type": "set_flag", "name": "first_2"}])
    controller.play_cutscene("first")
    controller.update(0.1)  # (the step that starts "second")
    assert controller.active is not None and controller.active.id == "second" and controller.step_index == 0
    controller.update(0.1)
    assert window.game_state_controller.flags == {"second_1": True}


def test_the_one_it_starts_goes_on_when_the_starter_was_on_its_last_step() -> None:
    controller, window = _controller([{"type": "emit_event", "event": "go"}])
    controller.play_cutscene("first")
    controller.update(0.1)
    assert controller.is_running and controller.active is not None and controller.active.id == "second"
    controller.update(0.1)
    assert window.game_state_controller.flags == {"second_1": True}
    controller.update(1.5)
    controller.update(0.1)
    assert window.game_state_controller.flags == {"second_1": True, "second_3": True} and not controller.is_running


def test_a_cutscene_whose_first_step_sends_its_own_start_event_plays_to_its_end() -> None:
    window = _Window()
    controller = CutsceneController(cast(Any, window))
    controller.register_cutscenes([{"id": "intro", "steps": [{"type": "emit_event", "event": "intro"},
                                                              {"type": "set_flag", "name": "done"}]}])
    starts: list[int] = []
    window.event_bus.subscribe("intro", lambda _event: (starts.append(1), controller.play_cutscene("intro")))
    controller.play_cutscene("intro")
    for _ in range(5):
        controller.update(0.1)
    assert len(starts) == 1 and window.game_state_controller.flags == {"done": True} and not controller.is_running
