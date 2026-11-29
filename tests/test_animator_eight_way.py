"""The Animator's opt-in 8-way facing: sectors, clips and fallbacks, report_facing from other behaviours and set_facing
as a command, the stop latch, and 4-way/none unchanged."""
import math

import pytest

from engine.behaviours.animator import DIAGONAL_HOLD, FACINGS_8, STOP_LATCH, SpriteAnimatorBehaviour
from engine.interaction import _facing_vector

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


def test_a_sheet_with_only_four_way_clips_shows_the_clip_4_way_would_on_diagonals():
    entity, anim = make(facings=("up", "down", "left", "right"))
    move(entity, anim, 100.0, 100.0)  # an exact tie: horizontal, as 4-way breaks it
    assert anim.current_state == "walk_right"
    move(entity, anim, -100.0, 100.0)
    assert anim.current_state == "walk_left"
    move(entity, anim, *heading(60))  # mostly up: up, as 4-way shows it (not the up_right sector's horizontal)
    assert anim.current_state == "walk_up"
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_without_directional_clips_8_way_falls_back_to_the_base_clips():
    entity = StubEntity()
    anim = SpriteAnimatorBehaviour(entity, StubWindow(), animations={"idle": ["i"], "walk": ["w"]},
                                   enable_auto_state=True, directional_mode="8-way", speed_threshold=5.0)
    move(entity, anim, *heading(45))
    assert anim.current_state == "walk"
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle"


def test_a_reported_four_way_facing_does_not_turn_an_8_way_diagonal():
    """PlayerController reports its own 4-way facing every frame ("right" while walking up_right)."""
    entity, anim = make()
    move(entity, anim, *heading(45), frames=5)
    for _ in range(10):  # standing, still told "right" every frame
        anim.report_facing("right")
        move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up_right"
    anim.report_facing("left")  # a cardinal the diagonal doesn't contain does turn it
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_left"


def test_set_facing_is_a_command_it_turns_a_diagonal_to_its_own_cardinal_and_takes_diagonals():
    entity, anim = make()
    move(entity, anim, *heading(45), frames=5)
    move(entity, anim, 0.0, 0.0)
    anim.set_facing("up")  # a cutscene's "face up"
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"
    anim.set_facing("down_left")
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_down_left"


@pytest.mark.parametrize("stale", ["down", "left", "right", "up"])
def test_a_scripted_diagonal_survives_the_player_controllers_unchanged_report_while_standing(stale):
    """PlayerController reports its last walked facing every frame, standing still too: repeated unchanged after a
    set_facing command it is no news ("down" and "left" used to undo a scripted up_right on the next frame)."""
    entity, anim = make()
    anim.report_facing(stale)
    move(entity, anim, 0.0, 0.0)
    anim.set_facing("up_right")  # a cutscene turns the standing player
    for _ in range(30):
        anim.report_facing(stale)
        move(entity, anim, 0.0, 0.0)
        assert anim.current_state == "idle_up_right"
    turn = "left" if stale == "down" else "down"
    anim.report_facing(turn)  # a changed report is news: it turns the character as before
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == f"idle_{turn}"


def test_walking_the_stale_reported_way_after_a_scripted_diagonal_still_turns():
    entity, anim = make()
    anim.report_facing("down")
    anim.set_facing("up_right")
    for _ in range(5):  # S held: PlayerController's facing stays "down" (unchanged), the movement turns the Animator
        anim.report_facing("down")
        move(entity, anim, 0.0, -150.0)
    assert anim.current_state == "walk_down"
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_down"
    move(entity, anim, 150.0, 150.0)  # a jump measured as movement turns it for a frame...
    anim.report_facing("down")  # ...and the unchanged report turns it back again, as without a command
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_down"


def test_4_way_reports_still_turn_a_set_facing_on_the_next_frame():
    entity, anim = make(mode="4-way", facings=("up", "down", "left", "right"))
    anim.report_facing("down")
    anim.set_facing("left")
    anim.report_facing("down")
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_down"


def test_the_player_controller_reports_rather_than_commands():
    from engine.behaviours.player_controller import PlayerController

    entity, anim = make()
    move(entity, anim, *heading(45), frames=5)
    controller = PlayerController.__new__(PlayerController)  # only its facing hand-off, no window needed
    controller.entity = entity
    controller._notify_animator_facing("right")
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up_right"


def test_a_diagonal_stopped_with_one_key_released_a_frame_early_keeps_its_facing():
    entity, anim = make()
    move(entity, anim, *heading(45), frames=20)
    move(entity, anim, 0.0, 150.0)  # D released one frame before W
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up_right"


def test_a_turn_through_a_one_frame_diagonal_then_a_quick_stop_faces_the_new_way():
    entity, anim = make()
    move(entity, anim, 150.0, 0.0, frames=20)  # right
    move(entity, anim, *heading(45))  # W pressed one frame before D released
    move(entity, anim, 0.0, 150.0, frames=2)  # up, briefly
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_a_one_frame_tap_sideways_while_walking_does_not_leave_a_diagonal():
    entity, anim = make()
    move(entity, anim, 0.0, 150.0, frames=60)  # up
    move(entity, anim, *heading(45))  # D tapped for one frame
    move(entity, anim, 0.0, 150.0, frames=3)
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_the_latch_needs_the_diagonal_walked_for_its_hold_time():
    entity, anim = make()
    move(entity, anim, 0.0, 150.0, frames=30)
    move(entity, anim, *heading(45), frames=math.ceil(DIAGONAL_HOLD / DT) + 1)  # walked long enough: a real diagonal
    move(entity, anim, 0.0, 150.0)
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up_right"


def test_standing_on_a_diagonal_is_not_walking_it_a_tap_away_turns():
    entity, anim = make()
    move(entity, anim, *heading(45), frames=20)
    move(entity, anim, 0.0, 0.0, frames=120)  # stand two seconds
    move(entity, anim, 0.0, 150.0, frames=3)  # tap up
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_a_facing_given_by_set_facing_is_not_latched_back_to():
    entity, anim = make()
    anim.set_facing("up_left")  # a cutscene turns the standing character
    move(entity, anim, 0.0, 150.0, frames=2)
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_with_only_four_way_clips_a_latched_diagonal_stop_idles_like_4_way():
    entity, anim = make(facings=("up", "down", "left", "right"))
    move(entity, anim, 0.0, 150.0, frames=20)
    move(entity, anim, *heading(50), frames=20)  # mostly up
    move(entity, anim, 0.0, 150.0)  # one key released early
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_an_override_ends_the_latch():
    entity, anim = make()
    move(entity, anim, *heading(45), frames=20)
    move(entity, anim, 0.0, 150.0)
    anim.animations["attack"] = ["attack"]
    anim.request_state_override("attack", "attack", 1.0)
    move(entity, anim, 0.0, 0.0, frames=90)  # the override runs out, standing
    assert anim.current_state == "idle_up"


def test_interaction_reads_an_8_way_facing_as_a_diagonal_direction():
    entity, anim = make()
    move(entity, anim, *heading(225), frames=3)
    dx, dy = _facing_vector(entity)
    assert dx == pytest.approx(-math.sqrt(0.5)) and dy == pytest.approx(-math.sqrt(0.5))


def test_a_cardinal_walked_longer_than_the_latch_is_kept_when_stopping():
    entity, anim = make()
    move(entity, anim, *heading(45), frames=20)
    move(entity, anim, 0.0, 150.0, frames=math.ceil(STOP_LATCH / DT) + 1)
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_up"


def test_a_quick_tap_in_a_new_cardinal_direction_still_turns():
    entity, anim = make()
    move(entity, anim, 150.0, 0.0, frames=20)
    move(entity, anim, 0.0, 150.0, frames=2)  # a two-frame tap up, no overlap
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
    anim.report_facing("up_left")
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_right"


def test_none_is_unchanged():
    entity, anim = make(mode="none")
    move(entity, anim, *heading(135))
    assert anim.current_state == "walk_down"
