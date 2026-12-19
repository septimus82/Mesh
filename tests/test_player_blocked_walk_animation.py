"""E30: the walk animation stops while the player's input is blocked (a conversation, a menu, a fade), even with a
movement key still held; it resumes on unblock, and a scripted walk of the blocked player still animates."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.behaviours.animator import SpriteAnimatorBehaviour
from engine.behaviours.player_controller import PlayerController

pytestmark = [pytest.mark.fast]


class _Assets:
    def get_texture(self, path):
        return object()

    def load_sprite_sheet(self, *args, **kwargs):
        return [object(), object()]


class _Held:
    """A movement key held down the whole time (right by default; ``up`` too for a diagonal)."""

    def __init__(self, x: float = 1.0, y: float = 0.0) -> None:
        self.x, self.y = x, y

    def get_axis(self, negative_action: str, positive_action: str) -> float:
        return self.x if "right" in positive_action else self.y

    def is_action_down(self, action: str) -> bool:
        return False


def _rig() -> tuple[SimpleNamespace, SimpleNamespace, PlayerController, SpriteAnimatorBehaviour]:
    window = SimpleNamespace(
        input=_Held(),
        assets=_Assets(),
        scene_controller=SimpleNamespace(solid_sprites=None),
        engine_config=SimpleNamespace(player_stats_enabled=False),
        game_state_controller=None,
        blocked=False,
    )
    window.player_input_blocked = lambda: window.blocked
    window.is_input_locked = lambda: False
    window.dialogue_blocks_input = lambda: False

    def move(entity, dx, dy, dt=0.0):
        entity.center_x += dx
        entity.center_y += dy

    window.move_entity_with_collision = move
    entity = SimpleNamespace(
        mesh_entity_data={},
        mesh_behaviours_runtime=[],
        center_x=0.0,
        center_y=0.0,
        width=32.0,
        height=32.0,
        change_x=0.0,
        change_y=0.0,
        texture=None,
    )
    clips = {f"{kind}_{d}": ["a.png", "b.png"] for kind in ("idle", "walk") for d in ("up", "down", "left", "right")}
    animator = SpriteAnimatorBehaviour(
        entity,
        window,
        animations=clips,
        enable_auto_state=True,
        directional_mode="4-way",
        speed_threshold=1.0,
    )
    controller = PlayerController(entity, window, speed=100.0)
    entity.mesh_behaviours_runtime = [controller, animator]
    return window, entity, controller, animator


def _frame(entity: SimpleNamespace, dt: float = 0.1) -> None:
    for behaviour in entity.mesh_behaviours_runtime:
        behaviour.update(dt)


def test_blocked_player_stands_still_with_the_key_held_and_walks_again_on_unblock() -> None:
    window, entity, _controller, animator = _rig()
    _frame(entity)
    assert animator.current_state == "walk_right"

    window.blocked = True
    _frame(entity)  # same frame: the controller runs before the animator
    assert (entity.mesh_velocity_x, entity.mesh_velocity_y) == (0.0, 0.0)
    assert animator.current_state == "idle_right"
    _frame(entity)
    assert animator.current_state == "idle_right"

    window.blocked = False
    _frame(entity)
    assert animator.current_state == "walk_right"


def test_scripted_walk_of_the_blocked_player_still_animates() -> None:
    window, entity, _controller, animator = _rig()
    _frame(entity)  # walking right with the key held, then a cutscene takes over
    window.blocked = True
    _frame(entity)
    assert animator.current_state == "idle_right"
    for _ in range(3):  # a sequence / cutscene moves the sprite by position, not by velocity
        entity.center_y += 10.0
        _frame(entity)
    assert animator.current_state == "walk_up"


@pytest.mark.parametrize("held", [(0.0, 1.0), (1.0, 1.0), (-1.0, 0.0), (0.0, -1.0)])
def test_blocking_zeroes_both_velocity_axes_whichever_way_the_key_is_held(held: tuple[float, float]) -> None:
    window, entity, _controller, _animator = _rig()
    window.input = _Held(*held)
    _frame(entity)
    assert (entity.mesh_velocity_x, entity.mesh_velocity_y) != (0.0, 0.0)
    window.blocked = True
    _frame(entity)
    assert entity.mesh_velocity_x == 0.0
    assert entity.mesh_velocity_y == 0.0
