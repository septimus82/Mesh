"""What the HD-2D camera looks at besides the player: a story scene's mark opens no see-through circle (E46), and a
cutscene's camera_focus and camera_pan move it. No graphics needed."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.hd2d.camera import Camera
from engine.hd2d.renderer import Hd2dRenderer

pytestmark = pytest.mark.fast


def sprite(x: float = 320.0, y: float = 320.0, tag: str | None = None, **looks: Any) -> Any:
    return SimpleNamespace(**{"mesh_tag": tag, "visible": True, "alpha": 255, "center_x": x, "center_y": y + 24.0, "bottom": y,
                              "width": 32.0, "height": 48.0, "mesh_entity_data": {},
                              "texture": SimpleNamespace(image=object()), **looks})


# ---- the see-through circle


def opened_round(target: Any) -> bool:
    """Whether a room with a cutaway roof opens round ``target``, set as the renderer's camera_target."""
    player = sprite(tag="player")
    stand_in: Any = SimpleNamespace(window=SimpleNamespace(scene_controller=SimpleNamespace(all_sprites=[player, target])),
                                    camera_target=target, _cutaway={1}, elevation_of=Hd2dRenderer.elevation_of,
                                    _is_drawn=getattr(Hd2dRenderer, "_is_drawn", None))
    stand_in.followed = lambda: Hd2dRenderer.followed(stand_in)
    assert stand_in.followed() is target, "still what the camera follows"
    program: dict[str, Any] = {}
    Hd2dRenderer._bind_cutaway(stand_in, program, Camera(32.0, 30.0, 15.0, False))
    return bool(program["u_cut_at"][3])


@pytest.mark.parametrize("looks", [{"visible": False}, {"mesh_drawn": False}, {"alpha": 0}, {"texture": None}])
def test_no_circle_opens_round_a_camera_target_nobody_sees(looks: dict[str, Any]) -> None:
    assert not opened_round(sprite(640.0, 480.0, **looks))


def test_a_drawn_camera_target_keeps_its_circle() -> None:
    assert opened_round(sprite(640.0, 480.0))
