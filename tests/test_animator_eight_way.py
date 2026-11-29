"""The Animator's opt-in 8-way facing: sectors, clips and fallbacks, set_facing from other behaviours, the stop latch,
and 4-way/none unchanged."""
import math

import pytest

from engine.behaviours.animator import FACINGS_8, STOP_LATCH, SpriteAnimatorBehaviour

pytestmark = pytest.mark.fast
DT = 1 / 60


class StubAssets:
    def get_texture(self, path):
        return f"tex:{path}"


class StubWindow:
    def __init__(self):
        self.assets = StubAssets()


class StubEntity:
    def __init__(self):
        self.mesh_entity_data = {}
        self.change_x = 0.0
        self.change_y = 0.0
        self.texture = None
        self.mesh_behaviours_runtime = []


def make(mode="8-way", facings=FACINGS_8, **extra):
    entity = StubEntity()
    clips = {f"{kind}_{f}": [f"{kind}_{f}"] for kind in ("idle", "walk") for f in facings}
    anim = SpriteAnimatorBehaviour(entity, StubWindow(), animations=clips, enable_auto_state=True,
                                   directional_mode=mode, idle_clip="idle_down", walk_clip="walk_down",
                                   speed_threshold=5.0, **extra)
    entity.mesh_behaviours_runtime = [anim]
    return entity, anim


def move(entity, anim, vx, vy, frames=1):
    entity.change_x, entity.change_y = vx, vy
    for _ in range(frames):
        anim.update(DT)


def heading(degrees, speed=150.0):
    return speed * math.cos(math.radians(degrees)), speed * math.sin(math.radians(degrees))


@pytest.mark.parametrize("facing", FACINGS_8)
def test_each_of_the_eight_headings_walks_and_idles_its_own_clip(facing):
    entity, anim = make()
    move(entity, anim, *heading(45 * FACINGS_8.index(facing)), frames=3)
    assert anim.current_state == f"walk_{facing}"
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == f"idle_{facing}"


@pytest.mark.parametrize(("degrees", "facing"), [
    (0, "right"), (22, "right"), (23, "up_right"), (67, "up_right"), (68, "up"), (112, "up"), (113, "up_left"),
    (180, "left"), (-22, "right"), (-23, "down_right"), (-90, "down"), (-157, "down_left"), (-158, "left"),
])
def test_sector_boundaries_are_halfway_between_headings(degrees, facing):
    entity, anim = make()
    move(entity, anim, *heading(degrees))
    assert anim.current_state == f"walk_{facing}"


def test_a_sheet_with_only_four_way_clips_shows_the_nearest_one_on_diagonals():
    entity, anim = make(facings=("up", "down", "left", "right"))
    move(entity, anim, *heading(45))
    assert anim.current_state == "walk_right"  # horizontal, as 4-way breaks the tie
    move(entity, anim, *heading(135))
    assert anim.current_state == "walk_left"


def test_without_directional_clips_8_way_falls_back_to_the_base_clips():
    entity = StubEntity()
    anim = SpriteAnimatorBehaviour(entity, StubWindow(), animations={"idle": ["i"], "walk": ["w"]},
                                   enable_auto_state=True, directional_mode="8-way", speed_threshold=5.0)
    move(entity, anim, *heading(45))
    assert anim.current_state == "walk"
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle"


def test_player_controllers_four_way_facing_does_not_turn_an_8_way_diagonal():
    """PlayerController calls set_facing with its own 4-way facing every frame ("right" while walking up_right)."""
    entity, anim = make()
    move(entity, anim, *heading(45), frames=5)
    for _ in range(10):  # standing, still told "right" every frame
        anim.set_facing("right")
        move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up_right"
    anim.set_facing("left")  # a cardinal the diagonal doesn't contain does turn it
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_left"
    anim.set_facing("down_left")  # and 8-way takes diagonals
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_down_left"


def test_a_diagonal_stopped_with_one_key_released_a_frame_early_keeps_its_facing():
    entity, anim = make()
    move(entity, anim, *heading(45), frames=20)
    move(entity, anim, 0.0, 150.0)  # D released one frame before W
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up_right"


def test_a_cardinal_walked_longer_than_the_latch_is_kept_when_stopping():
    entity, anim = make()
    move(entity, anim, *heading(45), frames=20)
    move(entity, anim, 0.0, 150.0, frames=math.ceil(STOP_LATCH / DT) + 1)
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_a_quick_tap_in_a_new_cardinal_direction_still_turns():
    entity, anim = make()
    move(entity, anim, 150.0, 0.0, frames=20)
    move(entity, anim, 0.0, 150.0, frames=2)  # a two-frame tap up
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_facing_default_takes_a_diagonal_only_in_8_way():
    _entity, anim = make(facing_default="down_left")
    assert anim._resolve_directional_clip(False) == "idle_down_left"
    _entity, anim = make(mode="4-way", facings=("up", "down", "left", "right"), facing_default="down_left")
    assert anim._resolve_directional_clip(False) == "idle_down"


def test_4_way_is_unchanged_diagonals_show_the_horizontal_clip_and_diagonal_names_are_ignored():
    entity, anim = make(mode="4-way")  # even with diagonal clips present
    move(entity, anim, *heading(45))
    assert anim.current_state == "walk_right"
    anim.set_facing("up_left")
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_right"


def test_none_is_unchanged():
    entity, anim = make(mode="none")
    move(entity, anim, *heading(135))
    assert anim.current_state == "walk_down"
