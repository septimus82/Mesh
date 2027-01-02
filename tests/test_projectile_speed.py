"""A projectile moves at its speed in pixels per second.

Found by the capability lab (docs/reviews/milestone7_capability_lab.md): the speed was used as the
per-frame step, so shots crossed 300 px a frame, passed through targets and walls, and never hit.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.behaviours.projectile import Projectile

pytestmark = [pytest.mark.fast]


def test_one_second_of_frames_covers_the_speed() -> None:
    sprite = SimpleNamespace(center_x=0.0, center_y=0.0, change_x=0.0, change_y=0.0, angle=0.0)
    Projectile(sprite, SimpleNamespace(), speed=300.0, direction=0.0)
    for _ in range(60):  # the scene's movement stage: arcade's Sprite.update() adds change_x/y once a frame
        sprite.center_x += sprite.change_x
        sprite.center_y += sprite.change_y
    assert sprite.center_x == pytest.approx(300.0)
    assert sprite.center_y == pytest.approx(0.0, abs=1e-6)


# ---- the same way a second whatever the frame rate, and no jumping through thin things --------------------------------

import math  # noqa: E402
from typing import Any  # noqa: E402

from engine import optional_arcade  # noqa: E402


def _sprite(x: float, width: float, tag: str = "", hits: list[float] | None = None) -> Any:
    """A real arcade sprite 200 px tall that counts as gone once removed from its lists."""
    thing = optional_arcade.arcade.SpriteSolidColor(width, 200, color=(255, 255, 255, 255))
    thing.center_x, thing.center_y = x, 0.0
    thing.mesh_tag = tag
    thing.gone = False
    thing.remove_from_sprite_lists = lambda: setattr(thing, "gone", True)
    thing.mesh_behaviours_runtime = [SimpleNamespace(apply_damage=lambda amount, **kw: hits.append(amount))] if hits is not None else []
    return thing


def _shot(target: Any, fps: int, seconds: float = 1.0, script: Any = None, **config: float) -> Any:
    """Fires a shot from the origin and flies it as the scene does each frame: the behaviour's update, then the
    movement stage (``sprite.update()``, which moves by change_x/y once a frame)."""
    shot = _sprite(0.0, 6.0)
    room = SimpleNamespace(scene_controller=SimpleNamespace(all_sprites=[target, shot]), input_controller=SimpleNamespace())
    behaviour = Projectile(shot, room, target_tag="player", **config)
    shot.mesh_behaviours_runtime = [behaviour]
    for frame in range(round(fps * seconds)):
        if shot.gone:
            break
        if script is not None:
            script(shot, frame / fps)  # (a game's script, between frames)
        behaviour.update(1.0 / fps)
        shot.update()
    return shot


@pytest.mark.parametrize("fps", [60, 30, 20])
def test_a_shot_flies_the_same_way_a_second_at_any_frame_rate(fps: int) -> None:
    shot = _shot(_sprite(5000.0, 2.0, "terrain"), fps, speed=300.0, lifetime=5.0)
    assert shot.center_x == pytest.approx(300.0, abs=1e-6)


def test_at_60_a_second_it_moves_as_it_always_did_to_the_bit() -> None:
    x = y = 0.0
    step_x, step_y = math.cos(math.radians(33.0)) * 437.0 / 60.0, math.sin(math.radians(33.0)) * 437.0 / 60.0
    for _ in range(90):
        x, y = x + step_x, y + step_y
    shot = _shot(_sprite(5000.0, 2.0, "terrain"), 60, 1.5, speed=437.0, direction=33.0, lifetime=5.0)
    assert (shot.center_x, shot.center_y) == (x, y)


@pytest.mark.parametrize("fps", [60, 30, 20])
def test_a_range_of_400_reaches_a_player_200_away_at_any_frame_rate(fps: int) -> None:
    hits: list[float] = []
    _shot(_sprite(200.0, 20.0, "player", hits), fps, speed=400.0, damage=7.0, lifetime=1.0)  # (range 400 / speed 400)
    assert hits == [7.0]


@pytest.mark.parametrize("fps", [60, 30, 20, 10])
@pytest.mark.parametrize("tag", ["terrain", "player"])
def test_a_fast_shot_does_not_jump_through_a_thin_wall_or_a_thin_player(fps: int, tag: str) -> None:
    hits: list[float] = []
    thing = _sprite(165.0, 2.0, tag, hits)  # (2 px thin; the shot, 6 px wide, moves 5 px a frame at 60 but 30 at 10 a second)
    shot = _shot(thing, fps, speed=300.0, lifetime=2.0)
    assert shot.gone and shot.center_x <= 170.0
    assert bool(hits) == (tag == "player")


def _at_half_a_second(change: Any) -> Any:
    def script(shot: Any, elapsed: float) -> None:
        if elapsed == 0.5:
            change(shot)
    return script


@pytest.mark.parametrize("fps", [60, 20])
def test_a_script_can_turn_an_arrow_round_in_mid_flight(fps: int) -> None:
    def turn(shot: Any) -> None:
        shot.change_x, shot.change_y = -shot.change_x, -shot.change_y

    shot = _shot(_sprite(5000.0, 2.0, "terrain"), fps, script=_at_half_a_second(turn), speed=300.0, lifetime=5.0)
    assert shot.center_x == pytest.approx(0.0, abs=1e-6)  # (150 px out, 150 px back)


@pytest.mark.parametrize("fps", [60, 20])
def test_a_script_can_stop_an_arrow(fps: int) -> None:
    def stop(shot: Any) -> None:
        shot.change_x = shot.change_y = 0.0

    shot = _shot(_sprite(5000.0, 2.0, "terrain"), fps, script=_at_half_a_second(stop), speed=300.0, lifetime=5.0)
    assert shot.center_x == pytest.approx(150.0, abs=1e-6)


def test_a_clock_a_hair_off_one_sixtieth_checks_once_a_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    arcade = optional_arcade.arcade
    real = arcade.check_for_collision
    checks: list[int] = []
    monkeypatch.setattr(arcade, "check_for_collision", lambda a, b: checks.append(1) or real(a, b))
    wall = _sprite(5000.0, 2.0, "terrain")
    wall.center_x = 100.0  # (in reach of the frame's flight, so it is a candidate)
    shot = _sprite(0.0, 6.0)
    room = SimpleNamespace(scene_controller=SimpleNamespace(all_sprites=[wall, shot]), input_controller=SimpleNamespace())
    behaviour = Projectile(shot, room, target_tag="player", speed=300.0, lifetime=5.0)
    for _ in range(10):
        behaviour.update(1.0 / 59.0)  # (a real clock's 1.7 % over: no second step)
        shot.update()
    assert len(checks) == 10
