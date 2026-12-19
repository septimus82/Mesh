"""A key pressed and released between two updates still counts as pressed (a quick tap at a low frame rate, a hitch,
scripted or remote input): InputManager.update found presses only by comparing held keys with the last frame's, so
such a tap left no edge and was_action_pressed never fired (Saltwake: Mother's greeting didn't advance)."""

from __future__ import annotations

import pytest

from engine.input import InputManager

pytestmark = [pytest.mark.fast]

E = 69


def _manager() -> InputManager:
    manager = InputManager()
    manager.bind("interact", E)
    manager.update(1 / 60)
    return manager


def test_a_tap_between_two_updates_is_pressed_once() -> None:
    manager = _manager()
    manager.press(E)
    manager.release(E)
    manager.update(1 / 60)
    assert manager.was_action_pressed("interact")
    manager.update(1 / 60)
    assert not manager.was_action_pressed("interact")


def test_a_held_key_is_pressed_on_its_first_frame_only() -> None:
    manager = _manager()
    manager.press(E)
    manager.update(1 / 60)
    assert manager.was_action_pressed("interact")
    manager.press(E)  # (a key repeat while held is no new press)
    manager.update(1 / 60)
    assert not manager.was_action_pressed("interact")


def test_released_and_pressed_again_between_two_updates_is_a_new_press() -> None:
    manager = _manager()
    manager.press(E)
    manager.update(1 / 60)
    manager.release(E)
    manager.press(E)
    manager.update(1 / 60)
    assert manager.was_action_pressed("interact")


def test_release_all_forgets_a_tap_too() -> None:
    manager = _manager()
    manager.press(E)
    manager.release_all()
    manager.update(1 / 60)
    assert not manager.was_action_pressed("interact")
