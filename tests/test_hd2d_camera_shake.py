"""Camera shake and trauma move an HD-2D room's camera too: the drawn view slides along the picture's right and up,
the follow never sees it, and a room with the 2D camera follow as well doesn't shake at double speed."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from engine.camera_controller import CameraController
from engine.game_runtime.tick import shake_hd2d_camera
from engine.hd2d.renderer import Camera
from engine.hd2d.settings import PIXELS_PER_METRE

pytestmark = [pytest.mark.integration]


def _ndc(camera: Camera, point: tuple[float, float, float]) -> tuple[float, float]:
    m = camera.view_projection(16 / 9)
    clip = [sum(m[r][c] * v for c, v in enumerate((*point, 1.0))) for r in range(4)]
    return clip[0] / clip[3], clip[1] / clip[3]


@pytest.mark.parametrize("ortho", [False, True])
def test_the_view_slides_and_the_follow_does_not(ortho: bool) -> None:
    cam = Camera(pitch=45.0, fov=40.0, distance=12.0, ortho=ortho)
    cam.target = (5.0, 7.0, 1.0)
    assert _ndc(cam, cam.target) == pytest.approx((0.0, 0.0), abs=1e-6)
    eye = cam.eye()
    cam.shake = (0.4, 0.0)  # the view moves right: what it looks at shows left of the middle
    x, y = _ndc(cam, cam.target)
    assert x < -0.01 and y == pytest.approx(0.0, abs=1e-6)
    cam.shake = (0.0, 0.4)  # and up: it shows below the middle
    x, y = _ndc(cam, cam.target)
    assert y < -0.01 and x == pytest.approx(0.0, abs=1e-6)
    assert cam.target == (5.0, 7.0, 1.0) and cam.eye() == eye


class _StubCamera:
    def __init__(self, *args, **kwargs) -> None:  # noqa: ANN002, ANN003
        self.position = (0.0, 0.0)


def _controller() -> CameraController:
    with patch("engine.camera_controller.ArcadeCamera", _StubCamera):
        controller = CameraController(SimpleNamespace(width=320, height=180, world_width=None, world_height=None))
    controller.start_camera_shake(duration=1.0, amplitude=16.0, frequency=7.0)
    return controller


def test_shake_moves_the_hd2d_camera_in_metres() -> None:
    window = SimpleNamespace(camera_controller=_controller())
    hd2d = SimpleNamespace(camera=Camera(pitch=45.0, fov=40.0, distance=12.0, ortho=False))
    shake_hd2d_camera(window, hd2d, 0.05)
    state = window.camera_controller.shake_state
    assert state.timer == pytest.approx(0.05)
    assert hd2d.camera.shake == (state.offset_x / PIXELS_PER_METRE, state.offset_y / PIXELS_PER_METRE)
    assert hd2d.camera.shake != (0.0, 0.0)
    for _ in range(30):  # it dies away
        shake_hd2d_camera(window, hd2d, 0.05)
    assert hd2d.camera.shake == (0.0, 0.0)


def test_a_frame_the_2d_follow_already_advanced_is_not_advanced_again() -> None:
    controller = _controller()
    controller._update_camera_shake(0.05)  # (what the 2D camera follow does each frame)
    assert controller.shake_offset_for_frame(0.05) is not None
    assert controller.shake_state.timer == pytest.approx(0.05)
    controller.shake_offset_for_frame(0.05)  # a frame without the follow: advanced here
    assert controller.shake_state.timer == pytest.approx(0.10)
