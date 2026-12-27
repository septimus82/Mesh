"""CameraController alone (stub camera): a new room's first follow cuts to the character, whatever dt, deadzone or
max speed say, inside the room's bounds; later follows glide; a camera something else moved since the room loaded is
not cut. In a real window:
tests/test_camera_room_change.py."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from engine.camera_controller import CameraController

pytestmark = pytest.mark.fast


class _Window:
    width, height, world_width, world_height = 320, 180, 2000, 2000


class _Camera:
    def __init__(self, *args, **kwargs) -> None:  # noqa: ANN001
        self.position = (160.0, 90.0)

    def move_to(self, pos, speed):  # noqa: ANN001
        self.position = pos


@pytest.fixture()
def controller():
    with patch("engine.camera_controller.ArcadeCamera", _Camera):
        yield CameraController(_Window())


def _follow(c: CameraController, x: float, y: float, dt: float = 1 / 60, **kw: float) -> tuple[float, float]:
    c.update_camera_follow(target_x=x, target_y=y, dt=dt, lerp_factor=5.0, **kw)
    return c.get_camera_center()


@pytest.mark.parametrize("dt", [0.0, 1 / 60])
def test_a_new_rooms_first_follow_cuts_to_the_character_then_glides(controller: CameraController, dt: float) -> None:
    controller.configure_from_scene({})
    assert _follow(controller, 1500, 900, dt) == (1500, 900)
    controller.camera.position = (1500.0, 900.0)
    assert _follow(controller, 1000, 900)[0] > 1400  # a teleport inside the room glides, as before


def test_the_cut_ignores_the_deadzone_and_max_speed_and_keeps_the_rooms_bounds(controller: CameraController) -> None:
    controller.configure_from_scene({"camera": {"bounds": {"left": 0, "right": 1000, "bottom": 0, "top": 600}}})
    assert _follow(controller, 5000, 300, deadzone_px=50.0, max_speed=10.0) == (840.0, 300.0)  # (the room's east edge)


def test_a_camera_something_else_moved_since_the_room_loaded_is_not_cut(controller: CameraController) -> None:
    controller.configure_from_scene({})
    controller.camera.position = (1200.0, 900.0)  # the game's own camera on entry
    x, _ = _follow(controller, 1500, 900)
    assert 1200 < x < 1260


def test_a_camera_put_back_on_purpose_is_not_cut(controller: CameraController) -> None:
    controller.configure_from_scene({})
    controller.arrival_at = None
    x, _ = _follow(controller, 1500, 900)
    assert x < 300
