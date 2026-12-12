"""The 2D camera's clamp to the room (clamp_camera_to_world / clamp_camera_to_rect) measures the world the camera shows
at its zoom, not the window's size in pixels. Headless."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from engine.camera_controller import CameraController

pytestmark = pytest.mark.fast


class _Window:
    width, height = 1280, 720
    world_width = world_height = 2000


@patch("engine.camera_controller.ArcadeCamera")
def test_camera_clamp_follows_the_zoom(MockCamera: object) -> None:
    """Zoomed in 2x the camera shows half the window's width of the world, so it reaches a quarter-window nearer the
    room's edges; zoomed out it shows more and stops farther from them (never past the room)."""
    window = _Window()
    controller = CameraController(window)
    w, h = window.width, window.height
    for zoom in (1.0, 2.0, 0.75):
        controller.zoom_state.current = zoom
        half_w, half_h = w / 2.0 / zoom, h / 2.0 / zoom
        assert controller.clamp_camera_to_world(-50.0, -50.0) == (half_w, half_h), zoom
        assert controller.clamp_camera_to_world(5000.0, 5000.0) == (2000 - half_w, 2000 - half_h), zoom
        rect = (100.0, 100.0, 100.0 + 4 * w, 100.0 + 4 * h)
        assert controller.clamp_camera_to_rect(0.0, 0.0, rect) == (100.0 + half_w, 100.0 + half_h), zoom
        assert controller.clamp_camera_to_rect(1e6, 1e6, rect) == (rect[2] - half_w, rect[3] - half_h), zoom


@patch("engine.camera_controller.ArcadeCamera")
def test_a_world_smaller_than_the_view_is_centred(MockCamera: object) -> None:
    """A room with no camera bounds (only its world size) that the zoomed-out view is wider or taller than: centred
    on that axis, as clamp_camera_to_rect centres a rect, not pinned at its south-west corner."""
    window = _Window()
    controller = CameraController(window)
    controller.zoom_state.current = 0.5  # shows 2560 x 1440 px of a 2000 x 2000 px world
    assert controller.clamp_camera_to_world(100.0, 100.0) == (1000.0, 720.0)
    assert controller.clamp_camera_to_world(1900.0, 1900.0) == (1000.0, 1280.0)
    assert controller.clamp_camera_to_world(100.0, 100.0) == controller.clamp_camera_to_rect(100.0, 100.0,
                                                                                           (0.0, 0.0, 2000.0, 2000.0))
