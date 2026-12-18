"""The Animator keeps a clip's phase when a directional turn swaps it for the same clip facing another way (walk_up ->
walk_up_right): the stride carries on instead of restarting. Changing kind, overrides, non-looping clips and mode
"none" start from the first frame as before."""
import pytest

from engine.behaviours.animator import SpriteAnimatorBehaviour, _directional_kind

pytestmark = pytest.mark.fast
DT = 1 / 60


class StubAssets:
    def get_texture(self, path):
        return f"tex:{path}"


class StubWindow:
    def __init__(self):
        self.assets = StubAssets()
        self.game_state_controller = None


class StubEntity:
    def __init__(self):
        self.mesh_entity_data = {}
        self.change_x = 0.0
        self.change_y = 0.0
        self.texture = None
        self.mesh_behaviours_runtime = []


FACINGS_4 = ("up", "down", "left", "right")
FACINGS_8 = ("right", "up_right", "up", "up_left", "left", "down_left", "down", "down_right")


def make(mode="8-way", facings=FACINGS_8, walk_frames=8, fps=12.0, extra_clips=None):
    entity = StubEntity()
    clips = {}
    for f in facings:
        clips[f"idle_{f}"] = {"frames": [f"idle_{f}_{i}" for i in range(4)], "fps": 4.0}
        clips[f"walk_{f}"] = {"frames": [f"walk_{f}_{i}" for i in range(walk_frames)], "fps": fps}
    clips.update(extra_clips or {})
    anim = SpriteAnimatorBehaviour(entity, StubWindow(), animations=clips, enable_auto_state=True,
                                   directional_mode=mode, idle_clip="idle_down", walk_clip="walk_down",
                                   speed_threshold=5.0)
    entity.mesh_behaviours_runtime = [anim]
    return entity, anim


def move(entity, anim, vx, vy, frames=1):
    entity.change_x, entity.change_y = vx, vy
    for _ in range(frames):
        anim.update(DT)


def test_directional_kind():
    assert _directional_kind("walk_down_left") == "walk"
    assert _directional_kind("walk_left") == "walk"
    assert _directional_kind("run_up_right") == "run"
    assert _directional_kind("walk") is None
    assert _directional_kind("_left") is None
    assert _directional_kind("attack") is None


@pytest.mark.parametrize("mode,turn", [("8-way", (150.0, 150.0)), ("4-way", (150.0, 0.0))])
def test_a_turn_while_walking_keeps_the_walk_phase(mode, turn):
    entity, anim = make(mode, FACINGS_8 if mode == "8-way" else FACINGS_4)
    move(entity, anim, 0.0, 150.0, frames=17)  # up, into the stride
    assert anim.current_state == "walk_up"
    index, timer = anim.frame_index, anim.timer
    assert index > 0
    move(entity, anim, *turn)
    assert anim.current_state != "walk_up" and anim.current_state.startswith("walk_")
    assert anim.frame_index in (index, (index + 1) % 8)  # carried on (it may have just stepped)
    assert anim.frame_index != 0 or index == 7
    assert anim.timer != 0.0 or timer + DT >= 1 / 12


def test_the_frame_sequence_never_snaps_back_through_a_rolling_turn():
    entity, anim = make()
    seen = []
    for vx, vy in ((0.0, 150.0), (150.0, 150.0), (150.0, 0.0), (150.0, -150.0), (0.0, -150.0)):
        for _ in range(9):  # turns land mid-stride
            move(entity, anim, vx, vy)
            seen.append(anim.frame_index)
    steps = [(b - a) % 8 for a, b in zip(seen, seen[1:])]
    assert set(steps) <= {0, 1}  # only ever the next frame, as one clip would play
    assert anim.current_state == "walk_down"


def test_standing_turns_keep_the_idle_phase():
    entity, anim = make()
    move(entity, anim, 0.0, 0.0, frames=20)
    index = anim.frame_index
    anim.set_facing("left")
    move(entity, anim, 0.0, 0.0)
    assert anim.current_state == "idle_left"
    assert anim.frame_index in (index, (index + 1) % 4)


@pytest.mark.parametrize("mode", ["8-way", "4-way"])
def test_starting_and_stopping_still_start_the_clip_from_its_first_frame(mode):
    entity, anim = make(mode, FACINGS_8 if mode == "8-way" else FACINGS_4)
    move(entity, anim, 0.0, 0.0, frames=20)
    assert anim.frame_index > 0
    move(entity, anim, 0.0, 150.0)
    assert (anim.current_state, anim.frame_index) == ("walk_up", 0)
    move(entity, anim, 0.0, 150.0, frames=17)
    move(entity, anim, 0.0, 0.0)
    assert (anim.current_state, anim.frame_index) == ("idle_up", 0)


def test_different_frame_counts_scale_the_phase_and_fps_scale_the_timer():
    clips = {"walk_up_right": {"frames": [f"w{i}" for i in range(4)], "fps": 6.0}}
    entity, anim = make(extra_clips=clips)
    move(entity, anim, 0.0, 150.0, frames=37)  # walk_up: 8 frames at 12 fps, ending mid-frame
    index, timer = anim.frame_index, anim.timer
    entity.change_x, entity.change_y = 150.0, 150.0
    anim._facing = "up_right"  # the turn without this frame's timing, to read the carried values exactly
    anim._set_clip_if_changed("walk_up_right", turn=True)
    assert anim.frame_index == index * 4 // 8
    assert timer > 0.005 and anim.timer == pytest.approx(timer * 12.0 / 6.0)


def test_an_override_and_a_non_looping_clip_start_from_the_first_frame():
    clips = {"walk_left": {"frames": [f"wl{i}" for i in range(8)], "fps": 12.0, "mode": "ping-pong"}}
    entity, anim = make(extra_clips=clips)
    move(entity, anim, 0.0, 150.0, frames=17)
    move(entity, anim, -150.0, 0.0)  # into a ping-pong clip: restart
    assert (anim.current_state, anim.frame_index) == ("walk_left", 0)
    move(entity, anim, 0.0, 150.0, frames=17)
    anim.request_state_override("walk_right", "walk_right", 1.0)  # an override, though a directional name
    move(entity, anim, 0.0, 150.0)
    assert (anim.current_state, anim.frame_index) == ("walk_right", 0)


def test_mode_none_is_unchanged():
    entity, anim = make("none")
    move(entity, anim, 0.0, 150.0, frames=17)
    assert anim.current_state == "walk_down"  # the base clip; nothing directional
    anim.play("walk_up", force=True)
    assert anim.frame_index == 0


@pytest.mark.parametrize("mode", ["8-way", "4-way"])
def test_turning_to_a_clip_that_failed_to_load_keeps_the_current_clip(mode):
    """A clip whose frames didn't load is dropped from the animations; the turn then changes nothing, as before."""
    facings = FACINGS_8 if mode == "8-way" else FACINGS_4
    entity, anim = make(mode, facings)
    del anim.animations["idle_down"]  # its image failed to load (it is also the idle_clip fallback)
    move(entity, anim, -150.0, 0.0, frames=3)
    move(entity, anim, 0.0, 0.0, frames=10)
    assert anim.current_state == "idle_left"
    anim.set_facing("down")
    move(entity, anim, 0.0, 0.0, frames=3)  # no KeyError
    assert anim.current_state == "idle_left"
