"""DN1 (#806): the day/night clock as a world clock.

A load brings the saved hour back; ``day_night_world_clock`` makes a room's ``time_of_day_hour`` seed only a new game;
a game can hold the clock (``held``) without a jump on release; TimeOfDayGate and NpcSchedule gate in HD-2D rooms.
Integration (save and load through a hidden window): tests/test_day_night_world_clock_save.py.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine.behaviours.npc_schedule import NpcSchedule
from engine.behaviours.time_of_day_gate import TimeOfDayGate
from engine.day_night import DayNightCycle
from engine.save_runtime import payloads
from engine.scene_runtime import scene_load_apply

pytestmark = [pytest.mark.fast]

PROJECT_AMBIENT = (255, 255, 255, 255)


class _State:
    """A GameStateController's var API; ``new_game`` replaces the session, as ``replace_state`` does."""

    def __init__(self) -> None:
        self.state = object()
        self.vars: dict[str, Any] = {}

    def get_var(self, name: str, default: Any = None) -> Any:
        return self.vars.get(name, default)

    def import_state(self, block: dict[str, Any]) -> None:
        self.vars = dict(block.get("variables") or {})

    def new_game(self) -> None:
        self.state = object()
        self.vars = {}


def _window(*, world_clock: bool, start_hour: float = 21.0) -> Any:
    lighting = SimpleNamespace(ambient_color=PROJECT_AMBIENT, base_ambient_color=PROJECT_AMBIENT)
    config = SimpleNamespace(day_night_enabled=True, day_night_start_hour=start_hour, day_night_world_clock=world_clock)
    window = SimpleNamespace(engine_config=config, lighting=lighting, game_state_controller=_State(),
                             set_next_spawn_point=lambda _spawn: None, event_bus=None)
    window.day_night = DayNightCycle(lighting, enabled=True, start_hour=start_hour, cycle_length_seconds=240.0)
    return window


@pytest.fixture(autouse=True)
def _arcade_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scene_load_apply.optional_arcade.arcade, "get_window", lambda: object())
    monkeypatch.setattr(scene_load_apply.optional_arcade.arcade, "set_background_color", lambda _color: None)


def _enter(window: Any, **settings: Any) -> None:
    scene_load_apply.apply_scene_settings(SimpleNamespace(window=window), dict(settings))


def _load(window: Any, hour: Any) -> None:
    payloads._restore_clock(window, _loaded(window, hour))


def _loaded(window: Any, hour: Any) -> Any:
    window.game_state_controller.import_state({"variables": {"time_of_day_hours": hour}})
    return window.game_state_controller


# ---- world clock: seeding vs reset ---------------------------------------------------------------------------------
def test_a_world_clock_room_hour_seeds_only_the_new_game() -> None:
    window = _window(world_clock=True)
    _enter(window, time_of_day_hour=6)
    assert window.day_night.hour == pytest.approx(6.0)  # the first room seeds the new game
    window.day_night.update(10.0)  # 1 h (240 s a day)
    _enter(window, time_of_day_hour=6)  # entering it again (or another room with an hour) doesn't reset it
    assert window.day_night.hour == pytest.approx(7.0)
    _enter(window, time_of_day_hour=18)
    assert window.day_night.hour == pytest.approx(7.0)
    window.game_state_controller.new_game()  # New Game: the first room seeds again
    _enter(window, time_of_day_hour=18)
    assert window.day_night.hour == pytest.approx(18.0)


def test_without_a_world_clock_every_room_entry_resets_the_hour_as_before() -> None:
    window = _window(world_clock=False)
    _enter(window, time_of_day_hour=6)
    window.day_night.update(10.0)
    _enter(window, time_of_day_hour=6)
    assert window.day_night.hour == pytest.approx(6.0)
    window.day_night.update(10.0)
    _enter(window)  # a room without an hour keeps the clock going
    assert window.day_night.hour == pytest.approx(7.0)


@pytest.mark.parametrize("world_clock", [True, False])
def test_a_new_game_without_a_room_hour_starts_at_the_projects_start_hour(world_clock: bool) -> None:
    window = _window(world_clock=world_clock, start_hour=9.0)
    window.day_night.update(30.0)  # the title screen ran the clock
    _enter(window)
    assert window.day_night.hour == pytest.approx(9.0)


def test_a_world_clock_runs_in_a_room_that_doesnt_show_it_without_tinting_it() -> None:
    window = _window(world_clock=True)
    _enter(window, time_of_day_hour=6, day_night_enabled=False)
    window.lighting.ambient_color = PROJECT_AMBIENT
    window.day_night.update(10.0)
    assert window.day_night.hour == pytest.approx(7.0)  # time passes everywhere
    assert window.lighting.ambient_color == PROJECT_AMBIENT  # the room keeps its own light
    off = _window(world_clock=False)
    _enter(off, time_of_day_hour=6, day_night_enabled=False)
    off.day_night.update(10.0)
    assert off.day_night.hour == pytest.approx(6.0)  # (without a world clock, as before: stopped)


# ---- hold --------------------------------------------------------------------------------------------------------
def test_a_held_clock_stops_and_resumes_without_a_jump() -> None:
    window = _window(world_clock=True)
    _enter(window, time_of_day_hour=6)
    dn = window.day_night
    dn.held = True
    assert dn.held is True
    tint = window.lighting.ambient_color
    for _ in range(10):
        dn.update(10.0)
    assert dn.hour == pytest.approx(6.0) and window.lighting.ambient_color == tint
    dn.held = False
    dn.update(10.0)
    assert dn.hour == pytest.approx(7.0)  # from where it stopped, not 6 + 11 h


def test_a_hold_lasts_through_room_changes_but_not_a_new_game() -> None:
    window = _window(world_clock=True)
    _enter(window, time_of_day_hour=6)
    window.day_night.held = True
    _enter(window, time_of_day_hour=6)
    assert window.day_night.held is True
    window.game_state_controller.new_game()
    _enter(window, time_of_day_hour=6)
    assert window.day_night.held is False


# ---- restore from a save -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("world_clock", [True, False])
def test_a_loaded_saves_hour_comes_back_and_stands_through_its_room_entry(world_clock: bool) -> None:
    window = _window(world_clock=world_clock)
    _enter(window, time_of_day_hour=6)
    window.day_night.held = True
    _load(window, 15.5)
    assert window.day_night.hour == pytest.approx(15.5)
    assert window.day_night.held is False  # a save made during a story hold isn't loaded held
    _enter(window, time_of_day_hour=6)  # the saved room's entry the load makes
    assert window.day_night.hour == pytest.approx(15.5)
    if not world_clock:
        _enter(window, time_of_day_hour=6)  # later entries are ordinary again
        assert window.day_night.hour == pytest.approx(6.0)


def test_the_restore_runs_where_a_slot_load_applies_its_game_state() -> None:
    window = _window(world_clock=False)
    window.scene_controller = None
    ok = payloads.apply_loaded_payload(window, {"game_state": {"variables": {"time_of_day_hours": 3.25}}}, mode="slot")
    assert ok and window.day_night.hour == pytest.approx(3.25)


@pytest.mark.parametrize("hour", [None, "noon", True, float("nan")])
def test_a_save_without_a_usable_hour_leaves_the_clock_to_the_room(hour: Any) -> None:
    window = _window(world_clock=False)
    _enter(window, time_of_day_hour=6)
    window.day_night.update(10.0)
    _load(window, hour)
    assert window.day_night.hour == pytest.approx(7.0)
    _enter(window, time_of_day_hour=6)
    assert window.day_night.hour == pytest.approx(6.0)


@pytest.mark.parametrize("mode", ["slot", "snapshot"])
@pytest.mark.parametrize("world_clock", [True, False])
@pytest.mark.parametrize("variables", [{}, {"time_of_day_hours": None}, {"time_of_day_hours": "noon"},
                                       {"time_of_day_hours": True}, {"time_of_day_hours": float("nan")},
                                       {"time_of_day_hours": float("inf")}, {"time_of_day_hours": [12]}],
                         ids=["missing", "none", "text", "bool", "nan", "inf", "list"])
def test_a_load_lets_a_hold_go_even_without_a_usable_hour(mode: str, world_clock: bool, variables: dict) -> None:
    """A save never holds the clock: loading an older save (no ``time_of_day_hours``) or one with a bad hour in a
    session whose clock is held must not leave it held. (A load keeps the session: import_state, not a new game.)"""
    window = _window(world_clock=world_clock)
    window.scene_controller = None
    _enter(window, time_of_day_hour=6)
    window.day_night.held = True
    session = window.game_state_controller.state
    assert payloads.apply_loaded_payload(window, {"game_state": {"variables": dict(variables)}}, mode=mode)
    assert window.game_state_controller.state is session  # (the same session: the room entry won't release it)
    _enter(window, time_of_day_hour=6)  # the saved room's entry the load makes
    assert window.day_night.held is False
    before = window.day_night.hour
    window.day_night.update(10.0)  # 240 s a day: an hour
    assert window.day_night.hour == pytest.approx((before + 1.0) % 24.0)


# ---- TimeOfDayGate and NpcSchedule in an HD-2D room ---------------------------------------------------------------
def test_gate_and_schedule_follow_the_clock_in_an_hd2d_room() -> None:
    """An HD-2D room keeps its own sun, so it shows no day/night tint (day_night_enabled off): with a world clock the
    clock still runs there, the gate opens and closes at its hours and the HD-2D renderer draws what it shows."""
    from engine.hd2d.renderer import Hd2dRenderer

    window = _window(world_clock=True)
    _enter(window, time_of_day_hour=5, day_night_enabled=False, hd2d={"enabled": True})
    window.hd2d_renderer = SimpleNamespace()  # the room's renderer (its GL needs no part here)
    texture = SimpleNamespace(image=object())
    stall = SimpleNamespace(visible=True, mesh_drawn=True, alpha=255, texture=texture, mesh_name="Stall")
    baker = SimpleNamespace(visible=True, mesh_drawn=True, alpha=255, texture=texture, mesh_name="Baker",
                            center_x=0.0, center_y=0.0, mesh_behaviours_runtime=[])
    window.scene_controller = SimpleNamespace(all_sprites=[stall, baker])
    gate = TimeOfDayGate(stall, window, start_hour=6.0, end_hour=20.0)
    schedule = NpcSchedule(baker, window, schedules=[{"start_hour": 6, "end_hour": 20, "mode": "stand", "x": 100, "y": 50},
                                                     {"start_hour": 20, "end_hour": 6, "mode": "stand", "x": 300, "y": 50}])

    def drawn() -> list[str]:
        return [s.mesh_name for s in Hd2dRenderer._sprites(SimpleNamespace(window=window))]  # type: ignore[arg-type]

    def advance(hours: float) -> None:
        window.day_night.update(hours * 10.0)
        gate.update(0.016)
        schedule.update(0.016)

    assert drawn() == ["Baker"] and baker.center_x == 300.0  # 05:00
    advance(1.5)  # 06:30
    assert drawn() == ["Stall", "Baker"] and baker.center_x == 100.0
    advance(14.0)  # 20:30
    assert drawn() == ["Baker"] and baker.center_x == 300.0
