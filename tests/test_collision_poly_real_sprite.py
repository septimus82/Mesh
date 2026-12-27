"""An entity's ``collision_poly`` on arcade's own sprite (no stand-in): what it touches, and what stops it, is the shape,
not the whole picture, also once an animation has shown another frame. No window needed."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine import optional_arcade

pytestmark = [pytest.mark.fast, pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs arcade")]

WEST_HALF = [[-16, -16], [0, -16], [0, 16], [-16, 16]]


def picture(size: int = 32) -> Any:
    from PIL import Image

    return optional_arcade.arcade.Texture(Image.new("RGBA", (size, size), (255, 0, 0, 255)))


def crate(poly: Any, **more: Any) -> Any:
    """The game's own object for a 32 px picture at (100, 100), with this collision_poly."""
    from engine.scene_controller_core import SceneController

    controller = SceneController.__new__(SceneController)
    controller._suppress_spawn_toasts = True  # type: ignore[attr-defined]
    controller.entities = SimpleNamespace(ensure_entity_data_dict=lambda s: s.mesh_entity_data)  # type: ignore[assignment]
    controller.window = SimpleNamespace(  # type: ignore[assignment]
        strict_mode=True, assets=SimpleNamespace(get_texture=lambda _path: picture()), animation_factory=None, event_bus=None,
        scene_loader=SimpleNamespace(validate_entity=lambda _e: True))
    sprite = controller._create_sprite({"id": "c", "name": "Crate", "sprite": "c.png", "x": 100, "y": 100,
                                        **({"collision_poly": poly} if poly is not None else {}), **more})
    assert sprite is not None
    return sprite


def touches(sprite: Any, x: float, y: float) -> bool:
    dot = optional_arcade.arcade.Sprite(picture(2), center_x=x, center_y=y)
    return bool(optional_arcade.arcade.check_for_collision(sprite, dot))


def test_only_the_shape_is_touched_not_the_rest_of_the_picture() -> None:
    whole, west = crate(None), crate(WEST_HALF)
    assert touches(whole, 90, 100) and touches(whole, 110, 100)
    assert touches(west, 90, 100) and not touches(west, 110, 100)
    corner = crate([[-16, -16], [16, -16], [-16, 16]])  # a triangle: its long side runs through the middle
    assert touches(corner, 90, 90) and not touches(corner, 112, 112)


def test_the_shape_moves_scales_and_turns_with_the_object() -> None:
    sprite = crate(WEST_HALF, scale=2.0)
    assert touches(sprite, 72, 100) and not touches(sprite, 110, 100)
    sprite.center_x += 100
    assert touches(sprite, 172, 100) and not touches(sprite, 72, 100)
    turned = crate(WEST_HALF, rotation=180)
    assert touches(turned, 110, 100) and not touches(turned, 90, 100)


def test_a_mirrored_objects_shape_is_mirrored_with_its_picture() -> None:
    sprite = crate(WEST_HALF, flip_x=True)
    assert touches(sprite, 110, 100) and not touches(sprite, 90, 100)


@pytest.mark.parametrize("bad", [float("inf"), float("nan")])
def test_a_point_that_is_no_finite_number_is_left_out(bad: float) -> None:
    from engine.physics_model import entity_aabb
    from engine.physics_runtime import move_entity_with_physics

    plain, nonsense = crate(None), crate([[bad, 0], [1, 1], [2, 5]])  # (too few are left: the picture, as with no shape)
    assert nonsense.hit_box.get_adjusted_points() == plain.hit_box.get_adjusted_points()
    assert entity_aabb(nonsense) == entity_aabb(plain)
    solids = optional_arcade.arcade.SpriteList(lazy=True)
    solids.append(nonsense)
    mover = optional_arcade.arcade.Sprite(picture(8), center_x=140, center_y=100)
    move_entity_with_physics(mover, (-60.0, 0.0), solids)  # (it raised: every wall is filed by its box)
    assert mover.center_x == pytest.approx(120.0)
    west = crate([*WEST_HALF, [0, bad]])  # (enough left: the shape)
    assert touches(west, 90, 100) and not touches(west, 110, 100)


def test_a_shape_far_larger_than_any_room_is_no_shape() -> None:
    """As a solid it froze the game and took gigabytes: every cell under it was listed."""
    from engine.physics_model import entity_aabb

    huge = [[-1e9, -1e9], [1e9, -1e9], [0, 1e9]]
    assert entity_aabb(crate(huge)) == entity_aabb(crate(None)) and not touches(crate(huge), 200, 100)
    big = crate([[-4000, -4000], [4000, -4000], [0, 4000]])  # (as large as a room is still a shape)
    assert entity_aabb(big).w == 8000


def test_a_wall_is_met_at_the_shapes_edge() -> None:
    from engine.physics_runtime import move_entity_with_physics

    solids = optional_arcade.arcade.SpriteList(lazy=True)
    solids.append(crate(WEST_HALF))
    mover = optional_arcade.arcade.Sprite(picture(8), center_x=140, center_y=100)
    move_entity_with_physics(mover, (-60.0, 0.0), solids)
    assert mover.center_x == pytest.approx(104.0), "at the middle of the picture, where the shape ends"


@pytest.mark.parametrize("more", [{}, {"scale": 2.0}, {"rotation": 30}, {"scale": 0.5, "rotation": -100}, {"flip_x": True},
                                  {"flip_x": True, "rotation": 30, "scale": 2.0}])
def test_walls_and_touches_agree_on_where_the_shape_is_and_so_does_the_online_server(more: dict[str, Any]) -> None:
    from engine.physics_model import entity_aabb
    from mesh_net.scene_room import Body

    sprite = crate([[-16, -10], [4, -16], [2, 16]], **more)
    box = entity_aabb(sprite)
    assert (box.left, box.right, box.bottom, box.top) == pytest.approx((sprite.left, sprite.right, sprite.bottom, sprite.top))
    data = {k: sprite.mesh_entity_data[k] for k in ("collision_poly", "scale", "rotation") if k in sprite.mesh_entity_data}
    assert entity_aabb(Body(100.0, 100.0, 32.0, 32.0, {**data, **more})) == box


def test_an_objects_own_collider_stays_what_walls_go_by() -> None:
    from engine.physics_model import Aabb, entity_aabb

    sprite = crate(WEST_HALF, components={"collider": {"kind": "box", "w": 10, "h": 6}})
    assert entity_aabb(sprite) == Aabb(100.0, 100.0, 10.0, 6.0) and not touches(sprite, 110, 100)


def test_the_shape_outlasts_an_animations_frames_and_goes_when_it_is_removed() -> None:
    sprite = crate(WEST_HALF)
    sprite.texture = picture()  # (as the animators do for each frame)
    sprite.sync_hit_box_to_texture()
    assert not touches(sprite, 110, 100)
    sprite.set_hit_box()  # (the shape cleared: the editor's empty polygon)
    assert touches(sprite, 110, 100)


def test_an_object_without_a_shape_collides_as_before() -> None:
    sprite, plain = crate(None), optional_arcade.arcade.Sprite(picture(), center_x=100, center_y=100)
    assert sorted(sprite.hit_box.get_adjusted_points()) == sorted(plain.hit_box.get_adjusted_points())
    sprite.texture = picture(16)
    sprite.sync_hit_box_to_texture()
    assert sprite.right - sprite.left == 16
