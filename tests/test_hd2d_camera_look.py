"""What the HD-2D camera looks at besides the player: a story scene's mark opens no see-through circle (E46), and a
cutscene's camera_focus and camera_pan move it. No graphics needed."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.cutscene_controller import CutsceneController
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
                                    camera_target=target, _cutaway={1}, elevation_of=Hd2dRenderer.elevation_of)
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


# ---- a cutscene's camera steps

FRAME = 1 / 60
PLAYER, KEEPER = (160.0, 160.0), (2000.0, 1500.0)  # px: far apart, in a room of 2560 x 1920 px
ROOM = (0.0, 0.0, 2560.0, 1920.0)


class Game:
    """A cutscene controller and an HD-2D camera, a frame at a time as the tick runs them. The floor at x > 1500 px is
    64 px up; the keeper stands on it."""

    def __init__(self, steps: list[dict[str, Any]], bounds: tuple[float, ...] | None = None) -> None:
        self.player = sprite(*PLAYER, tag="player")
        keeper = sprite(*KEEPER, mesh_entity_data={"elevation": 64.0})
        people = {"player": self.player, "keeper": keeper}
        settings = SimpleNamespace(camera=SimpleNamespace(height=0.8, bounds=bounds), ground=None)
        r: Any = SimpleNamespace(settings=settings, camera=Camera(32.0, 30.0, 15.0, False), look=None, _camera_ready=False,
                                 _coming_back=False, _aspect=16 / 9, followed=lambda: self.player,
                                 elevation_of=Hd2dRenderer.elevation_of,
                                 floor_px=lambda x, y, z: 64.0 if x > 1500.0 else 0.0)
        r._body = lambda s: Hd2dRenderer._body(r, s)
        r.looking_at = lambda: Hd2dRenderer.looking_at(r)
        self.renderer = r
        window: Any = SimpleNamespace(scene_controller=SimpleNamespace(find_entity=people.get), ui_controller=None,
                                      camera_controller=SimpleNamespace(camera=SimpleNamespace(position=(0.0, 0.0)),
                                                                        get_camera_center=lambda: (0.0, 0.0)))
        self.cutscenes = CutsceneController(window)
        self.cutscenes.hd2d = r
        self.cutscenes.register_cutscenes([{"id": "look", "steps": steps}])
        self.run(1)

    def run(self, frames: int) -> tuple[float, float, float]:
        for _ in range(frames):
            self.cutscenes.update(FRAME)
            Hd2dRenderer.update(self.renderer, FRAME)
        return Hd2dRenderer.looking_at(self.renderer)


def test_a_focus_holds_on_the_object_until_the_cutscene_ends_then_the_camera_is_back_on_the_player() -> None:
    game = Game([{"type": "camera_focus", "entity": "keeper"}, {"type": "wait", "duration": 1.0}])
    assert game.run(0) == pytest.approx((*PLAYER, 0.0))
    game.cutscenes.play_cutscene("look")
    assert game.run(2) == pytest.approx((*KEEPER, 64.0)), "on them at once, at the height they stand"
    assert game.run(50) == pytest.approx((*KEEPER, 64.0)), "held through the wait"
    away = game.run(12)
    assert not game.cutscenes.is_running and PLAYER[0] < away[0] < KEEPER[0], "gliding back, not jumping"
    assert game.run(120) == pytest.approx((*PLAYER, 0.0), abs=0.1)


def test_a_pan_takes_its_time_to_the_spot_and_its_floor() -> None:
    game = Game([{"type": "camera_pan", "x": 2000, "y": 1500, "duration": 1.0}, {"type": "wait", "duration": 9.0}])
    game.cutscenes.play_cutscene("look")
    half = game.run(30)
    assert half == pytest.approx((1080.0, 830.0, 32.0), rel=0.05)
    assert game.run(35) == pytest.approx((2000.0, 1500.0, 64.0))


def test_a_second_pan_starts_where_the_first_left_the_camera() -> None:
    game = Game([{"type": "camera_pan", "x": 2000, "y": 1500, "duration": 0.5},
                 {"type": "camera_pan", "x": 1600, "y": 1500, "duration": 1.0}])
    game.cutscenes.play_cutscene("look")
    game.run(31)
    assert game.run(1)[0] == pytest.approx(2000.0, abs=10.0)
    assert game.run(30)[0] == pytest.approx(1800.0, abs=20.0)


@pytest.mark.parametrize("cut_short", ["stop", "another"])
def test_a_cutscene_cut_short_gives_the_camera_back(cut_short: str) -> None:
    game = Game([{"type": "camera_pan", "x": 2000, "y": 1500, "duration": 1.0}, {"type": "wait", "duration": 9.0}])
    game.cutscenes.register_cutscenes([{"id": "words", "steps": [{"type": "wait", "duration": 9.0}]}])
    game.cutscenes.play_cutscene("look")
    assert game.run(30)[0] > 900.0
    game.cutscenes.stop() if cut_short == "stop" else game.cutscenes.play_cutscene("words")
    assert game.run(120) == pytest.approx((*PLAYER, 0.0), abs=0.1)


def test_the_rooms_camera_bounds_hold_and_the_way_back_does_not_jump() -> None:
    """A pan past the room's edge stops where the picture meets it (as the follow does); afterwards the camera glides
    back over several frames though a bounded room's follow otherwise never leaves the player out of the picture."""
    from engine.hd2d.camera import fit_view

    game = Game([{"type": "camera_pan", "x": 9000, "y": 1000, "duration": 0.2}, {"type": "wait", "duration": 0.5}], ROOM)
    home = game.run(0)
    game.cutscenes.play_cutscene("look")
    x, y, z = game.run(30)
    m = 32.0
    edge = fit_view(game.renderer.camera, (9000 / m, 1000 / m, z / m + 0.8), z / m, (0, 0, ROOM[2] / m, ROOM[3] / m), 16 / 9)
    assert (x, y) == pytest.approx((edge[0] * m, edge[1] * m)) and x < ROOM[2]
    while game.cutscenes.is_running:
        x = game.run(1)[0]
    steps = [x := game.run(1)[0] for _ in range(6)]
    assert steps == sorted(steps, reverse=True) and steps[-1] > 1000.0, steps
    assert game.run(120) == pytest.approx(home, abs=0.1)


def test_an_object_at_the_edge_of_a_bounded_room_is_in_the_picture() -> None:
    game = Game([{"type": "camera_focus", "entity": "corner"}, {"type": "wait", "duration": 1.0}], ROOM)
    corner = sprite(2540.0, 40.0)
    game.cutscenes.window.scene_controller.find_entity = lambda _name: corner
    game.cutscenes.play_cutscene("look")
    game.run(3)
    from engine.hd2d.camera import _shows

    camera = game.renderer.camera
    assert _shows(camera, camera.target, game.renderer._body(corner), 16 / 9)
    held = camera.target
    corner.center_x, corner.center_y = 200.0, 200.0  # (they walk off: the camera stays where the step put it)
    game.run(5)
    assert camera.target == held
