"""A campfire's or a river's number over or under its limit: played at the limit, with one warning naming it, instead of
the fire or all the room's rivers switched off; saving and authoring still refuse it, and ``mesh validate`` names it. A
wrong type, NaN or an impossible river is set aside as before."""

from __future__ import annotations

import copy
import json
import logging
import math
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from engine import fire
from engine import project_ops as ops
from engine.environment import enter_room, environment_of
from engine.hd2d.settings import Hd2dSettingsError, parse_hd2d
from engine.logging_tools import get_logger
from engine.scene_loader import SceneLoader, environment_problems

pytestmark = pytest.mark.fast

BROOK: dict[str, Any] = {"id": "brook", "points": [[100, 200, 64, 32], [400, 220, 64, 32], [700, 200, 64, 32],
                                                   [740, 200, 64, 8], [1100, 200, 64, 8]], "falls": [{"from": 2}]}
GROUND = {"texture": "assets/g.png", "from": [0, 0], "to": [1600, 1200]}


def _room(*rivers: dict[str, Any], fire_settings: dict[str, Any] | None = None) -> dict[str, Any]:
    entities = [] if fire_settings is None else [
        {"id": "f1", "name": "Watchfire", "x": 320, "y": 600, "behaviours": ["Campfire"],
         "behaviour_config": {"Campfire": fire_settings}}]
    hd2d: dict[str, Any] = {"ground": dict(GROUND), **({"rivers": [copy.deepcopy(r) for r in rivers]} if rivers else {})}
    return {"name": "Room", "settings": {"world_width": 1600, "world_height": 1200, "hd2d": hd2d}, "entities": entities}


def _play_fire(**settings: Any) -> tuple[Any, list[fire.Hearth]]:
    """The behaviour made as a room load makes it: it, and the fires the room then has."""
    from engine.behaviours.campfire import Campfire

    window = SimpleNamespace()
    enter_room(window)
    entity = SimpleNamespace(center_x=320.0, center_y=96.0, mesh_name="Watchfire", mesh_entity_data={})
    return Campfire(entity, window, **settings), environment_of(window).room.campfires  # type: ignore[arg-type]


@pytest.fixture(autouse=True)
def _engine_logs(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """Mesh's loggers don't propagate: caplog's handler on the two that speak here."""
    loggers = [get_logger(name) for name in ("engine.behaviours.campfire", "engine.hd2d.runtime")]
    for logger in loggers:
        logger.addHandler(caplog.handler)
    yield
    for logger in loggers:
        logger.removeHandler(caplog.handler)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]


# --- in play -------------------------------------------------------------------------------------------------------
def test_a_fire_reaches_up_to_1280_px_and_no_further(caplog: pytest.LogCaptureFixture) -> None:
    for wanted, played, said in ((640, 640.0, []), (1056, 1056.0, []), (1280, 1280.0, []), (5000, 1280.0, [
            "[Mesh][Fire] Watchfire: light_radius 5000 is outside 32 to 1280: played as 1280"])):
        caplog.clear()
        _behaviour, hearths = _play_fire(light_radius=wanted)
        assert [h.fire.light_radius for h in hearths] == [played]
        for k in range(30):  # (frame after frame: nothing more is said)
            (lamp,) = fire.lamps(hearths, k / 60)
            assert lamp.radius == pytest.approx(played, rel=0.04)
        assert _warnings(caplog) == said


@pytest.mark.parametrize(("key", "value", "played"), [
    ("size", 5, 1.5), ("size", 0.1, 0.5), ("light", 3.5, 3.0), ("light", -1, 0.0), ("light_radius", 4, 32.0)])
def test_every_number_of_a_fire_is_played_at_its_limit(key: str, value: float, played: float,
                                                       caplog: pytest.LogCaptureFixture) -> None:
    _behaviour, hearths = _play_fire(**{key: value})
    assert [getattr(h.fire, key) for h in hearths] == [played]
    (said,) = _warnings(caplog)
    assert f"Watchfire: {key} {value} is outside " in said and said.endswith(f"played as {played:g}")


@pytest.mark.parametrize("bad", [{"light_radius": math.nan}, {"light_radius": math.inf}, {"size": "big"},
                                 {"light": True}, {"smoke": 1}])
def test_a_fire_the_game_cannot_read_stays_off(bad: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    clamped: list[str] = []
    with pytest.raises(fire.FireError):
        fire.parse_fire(bad, clamped)
    assert clamped == []
    _behaviour, hearths = _play_fire(**bad)
    (said,) = _warnings(caplog)
    assert hearths == [] and said.startswith("[Mesh][Fire] Watchfire: fire off: ")


@pytest.mark.parametrize(("change", "at_limit", "said"), [
    ({"flow": 12}, {"flow": 8}, "flow 12 is outside 0 to 8: played as 8"),
    ({"flow": -1}, {"flow": 0}, "flow -1 is outside 0 to 8: played as 0"),
    ({"opacity": 0}, {"opacity": 0.05}, "opacity 0 is outside 0.05 to 1: played as 0.05"),
    ({"depth": 1.5}, {"depth": 1}, "depth 1.5 is outside 0 to 1: played as 1"),
    ({"waves": 2}, {"waves": 1}, "waves 2 is outside 0 to 1: played as 1"),
    ({"reflection": 7}, {"reflection": 1}, "reflection 7 is outside 0 to 1: played as 1"),
    ({"passable": "wade", "wade_depth": 4}, {"passable": "wade", "wade_depth": 1.5},
     "wade_depth 4 is outside 0.1 to 1.5: played as 1.5"),
    ({"falls": [{"from": 2, "foam": 3}]}, {"falls": [{"from": 2, "foam": 1}]},
     "falls[0].foam 3 is outside 0 to 1: played as 1"),
    ({"falls": [{"from": 2, "spray": -3}]}, {"falls": [{"from": 2, "spray": 0}]},
     "falls[0].spray -3 is outside 0 to 1: played as 0")])
def test_a_river_over_a_limit_is_the_river_at_the_limit(change: dict[str, Any], at_limit: dict[str, Any],
                                                        said: str) -> None:
    """The same parsed river, so the same water drawn; and the same collision, in the window and on a server."""
    from engine.hd2d.world import build_world

    worlds = []
    for river in ({**BROOK, **change}, {**BROOK, **at_limit}):
        room = parse_hd2d(_room(river)["settings"]["hd2d"], lenient=True)
        assert room.rivers_error is None and len(room.rivers) == 1
        world, _models, _aside = build_world(room, [], lambda rel: Path(rel))
        assert world is not None
        worlds.append((room.rivers, world.collision_digest(), room.rivers_clamped))
    assert worlds[0][:2] == worlds[1][:2]
    assert worlds[0][2] == (f"river 'brook': {said}",) and worlds[1][2] == ()


def test_a_rivers_width_is_clamped_but_its_course_never_moved() -> None:
    wide = {"id": "lake", "points": [[100, 600, 900, 0], [1500, 600, 8, 0]]}
    room = parse_hd2d(_room(wide)["settings"]["hd2d"], lenient=True)
    assert [p[2] for p in room.rivers[0].points] == [512.0, 16.0] and room.rivers_error is None
    assert room.rivers_clamped == ("river 'lake': points[0] width 900 is outside 16 to 512: played as 512",
                                   "river 'lake': points[1] width 8 is outside 16 to 512: played as 16")
    for points, why in (([[100, 600, 64, 0], [99999, 600, 64, 0]], "points[1] x must be a number from -65536"),
                        ([[100, 600, 64, 0], [400, 600, 64, 99999]], "points[1] level must be a number"),
                        ([[100, 600, 64, 0], [400, 600, 64, 32]], "uphill"),
                        ([[100, 600, 64, 0], [400, 600, math.nan, 0]], "width must be a number"),
                        ([[100, 600, 64, 0], [400, 600, "64", 0]], "width must be a number"),
                        ([[100, 20, 900, 0], [1500, 20, 900, 0]], "off the room's ground")):  # (512 px wide still is)
        room = parse_hd2d(_room({"id": "r", "points": points})["settings"]["hd2d"], lenient=True)
        assert room.rivers == () and why in (room.rivers_error or ""), (points, room.rivers_error)


def test_a_room_load_warns_once_and_keeps_its_rivers(monkeypatch: pytest.MonkeyPatch,
                                                     caplog: pytest.LogCaptureFixture) -> None:
    """engine.hd2d.runtime.configure_scene, its renderer stood in for (no window here): the reason is in the room's
    settings, not set on the window."""
    from engine.hd2d import renderer, runtime

    monkeypatch.setattr(renderer, "Hd2dRenderer", lambda _window, settings, _resolve, **_more: SimpleNamespace(
        settings=settings, hidden=frozenset(), terrain=None, release=lambda: None, dof_status=lambda: ("off", "")))
    window = SimpleNamespace(hd2d_renderer=None)
    room = _room({**BROOK, "flow": 12, "waves": 2})
    room["settings"]["hd2d"]["ground"].pop("texture")
    runtime.configure_scene(window, room["settings"], room)
    assert window.hd2d_error is None and window.hd2d_rivers_error is None
    assert [r.flow for r in window.hd2d_renderer.settings.rivers] == [8.0] and window.hd2d_world.rivers
    assert _warnings(caplog) == ["[Mesh][HD-2D] river 'brook': flow 12 is outside 0 to 8: played as 8; "
                                 "river 'brook': waves 2 is outside 0 to 1: played as 1"]
    assert not [name for name in vars(window) if "clamp" in name]


# --- saving and authoring ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("change", "why"), [
    ({"flow": 12}, "settings.hd2d.rivers[0].flow must be a number from 0 to 8 (got 12)"),
    ({"flow": 12, "colour": "blue"}, "settings.hd2d.rivers[0].flow must be a number from 0 to 8 (got 12)"),
    ({"points": [[0, 0, 900, 0], [160, 0, 64, 16]]},
     "settings.hd2d.rivers[0].points[0] width must be a number from 16 to 512 (got 900)")])
def test_a_river_edit_over_a_limit_is_refused_as_before(change: dict[str, Any], why: str) -> None:
    room = _room({"id": "brook", "points": BROOK["points"]})
    before = copy.deepcopy(room)
    for edit in (lambda: ops.set_river(room, "brook", **change),
                 lambda: ops.add_river(_room(), "brook", **{"points": BROOK["points"], **change})):
        with pytest.raises(ops.OpError) as caught:
            edit()
        assert str(caught.value) == why
    with pytest.raises(Hd2dSettingsError) as strict:
        parse_hd2d(_room({"id": "brook", "points": BROOK["points"], **change})["settings"]["hd2d"])
    assert str(strict.value) == why
    assert room == before


def test_an_over_limit_river_in_the_file_blocks_other_river_edits_until_it_is_corrected() -> None:
    room = _room({**BROOK, "flow": 12})
    with pytest.raises(ops.OpError, match="flow must be a number from 0 to 8"):
        ops.set_river(room, "brook", waves=0.25)
    with pytest.raises(ops.OpError, match="flow must be a number from 0 to 8"):
        ops.carve_river_bed(room, "brook")
    assert ops.rivers(ops.set_river(room, "brook", flow=8))[0]["flow"] == 8
    grown = ops.scatter_stroke(room, "Meadow", [[300, 210]], radius=20, density=8, seed=1)  # (its water, as played)
    assert not grown["settings"]["hd2d"].get("scatter")


def test_a_fire_edit_over_a_limit_is_refused_and_1280_is_saved() -> None:
    room = _room(fire_settings={})
    for edit in (lambda r: ops.set_campfire(room, "f1", light_radius=r),
                 lambda r: ops.set_behaviour_param(room, "f1", "Campfire", "light_radius", r)):
        with pytest.raises(ops.OpError, match=r"light_radius is a number from 32 to 1280 \(got 1281"):
            edit(1281)
        assert edit(1280)["entities"][0]["behaviour_config"]["Campfire"]["light_radius"] == 1280


def test_validation_names_what_play_would_clamp(tmp_path: Path) -> None:
    room = _room({**BROOK, "flow": 12}, fire_settings={"light_radius": 5000, "note": "the game ignores this"})
    path = tmp_path / "room.json"
    path.write_text(json.dumps(room), encoding="utf-8")
    errors = SceneLoader().validate_scene_file(str(path)).errors
    assert "settings.hd2d.rivers[0].flow must be a number from 0 to 8 (got 12)" in errors
    assert ("entities[0] (Watchfire) campfire: A campfire's light_radius is a number from 32 to 1280 (got 5000)."
            in errors)
    assert environment_problems(_room(BROOK, fire_settings={"light_radius": 1280})) == []


@pytest.mark.parametrize("config", [[1], [], "text", "", 7, 0, True, None])
def test_validation_explains_a_behaviour_config_that_is_no_object(config: Any, tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch,
                                                                  capsys: pytest.CaptureFixture[str]) -> None:
    """``mesh validate``, ``mesh validate-all`` (doctor's), the AI's validation, the console's and ``mesh docs``' room
    list: each reports it (null counts as none given), and none stops at it."""
    from engine.ai_ops import AIOps
    from engine.tooling import validate_all
    from engine.tooling.project_index import build_project_index
    from engine.tooling_runtime.scene_validate import validate_scene_file

    room = _room()
    room["settings"].pop("hd2d")
    for k, behaviours in enumerate((["Campfire"], ["WaterSurface"], ["PlayerController"])):
        room["entities"].append({"id": f"e{k}", "name": f"Thing {k}", "x": 0, "y": 0, "behaviours": behaviours,
                                 "behaviour_config": config})
    (tmp_path / "scenes").mkdir()
    path = tmp_path / "scenes" / "room.json"
    path.write_text(json.dumps(room), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    validate_all.main([str(path)])
    printed = [json.loads(line).get("message", "") for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    (listed,) = build_project_index("scenes")["scenes"]
    found = {"validate": SceneLoader().validate_scene_file(str(path)).errors, "all": printed,
             "ai": AIOps(base_dir=tmp_path).run_validation(str(path)).data["errors"],
             "console": validate_scene_file(str(path)), "docs": listed["errors"]}
    for caller, errors in found.items():
        for k in range(3):
            said = [e for e in errors if f"'Thing {k}': 'behaviour_config' must be an object when provided" in e]
            assert len(said) == (0 if config is None else 1), (caller, errors)


def test_validation_names_both_problems_of_an_object_that_is_water_and_fire() -> None:
    room = _room(fire_settings={"light_radius": 5000})
    room["entities"][0]["behaviours"].append("WaterSurface")
    room["entities"][0]["behaviour_config"]["WaterSurface"] = {"preset": "lake"}
    problems = environment_problems(room)
    assert [p.split(":")[0] for p in problems] == ["entities[0] (Watchfire) water", "entities[0] (Watchfire) campfire"]


# --- Mesh Studio ---------------------------------------------------------------------------------------------------
LIMITS = {"size": (1.0, 0.5, 1.5), "light": (1.0, 0.0, 3.0), "light_radius": (32.0, 32.0, 1280.0)}  # a box's unit, limits
BOXES = {"size": "fire_size", "light": "fire_light", "light_radius": "fire_radius"}


def _boxes(room: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, tuple[str, Any]], list[dict[str, Any]]]:
    """The campfire's boxes in Studio's inspector: {setting: (its text, what entering a text does)}, and the rooms the
    edits made."""
    from engine import studio_inspector

    monkeypatch.setattr(studio_inspector, "gui", MagicMock())
    studio, edits = MagicMock(), list[dict[str, Any]]()
    studio._entity.side_effect = lambda _id: room["entities"][0]
    studio._edit.side_effect = lambda edit, _said: edits.append(edit(room))
    studio_inspector.InspectorMixin._campfire_look(studio, MagicMock(), "f1", ops.campfire_of(room["entities"][0]) or {}, 300)
    fields = {c.kwargs.get("key"): c.args for c in studio._field.call_args_list}
    return {setting: fields[key] for setting, key in BOXES.items()}, edits


@pytest.mark.parametrize("key", list(LIMITS))
@pytest.mark.parametrize("past", ["under", "over", "just over"])
def test_studio_takes_the_limit_itself_for_a_number_past_it(key: str, past: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Studio enters a box only when its text changed: so the box shows what the file holds, not what it plays as."""
    unit, lo, hi = LIMITS[key]
    value, limit = {"under": (lo - 1, lo), "over": (hi * 9, hi), "just over": (hi + 1e-6, hi)}[past]
    boxes, edits = _boxes(_room(fire_settings={key: value}), monkeypatch)
    text, enter = boxes[key]
    typed = f"{limit / unit:g}"
    assert text != typed and float(text) * unit == pytest.approx(value)
    enter(typed)
    assert edits[0]["entities"][0]["behaviour_config"]["Campfire"] == {key: limit}


def test_a_fire_with_several_numbers_past_their_limits_is_corrected_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    room = _room(fire_settings={"light_radius": 5000, "size": 4, "light": -2})
    for left, (key, typed, saved) in enumerate((("size", "1.5", 1.5), ("light_radius", "40", 1280), ("light", "0", 0))):
        boxes, edits = _boxes(room, monkeypatch)
        boxes[key][1](typed)
        room = edits[0]
        assert room["entities"][0]["behaviour_config"]["Campfire"][key] == saved
        assert len(str((ops.campfire_of(room["entities"][0]) or {}).get("error", "")).split("; ")) == max(1, 2 - left)
        assert bool(environment_problems(room)) is (left < 2), "still named until the last is corrected"
    assert room["entities"][0]["behaviour_config"]["Campfire"] == {"light_radius": 1280, "size": 1.5, "light": 0}


def test_a_number_entered_past_its_limit_is_refused_whatever_else_the_fire_holds() -> None:
    room = _room(fire_settings={"light_radius": 5000, "size": 4})
    before = copy.deepcopy(room)
    for key, value in (("size", 4), ("size", 1.6), ("light_radius", 5000), ("light_radius", 1281), ("light", math.nan)):
        for edit in (lambda: ops.set_campfire(room, "f1", **{key: value}),
                     lambda: ops.set_behaviour_param(room, "f1", "Campfire", key, value)):
            with pytest.raises(ops.OpError, match=f"A campfire's {key} is a number from "):
                edit()
    assert room == before
    fixed = ops.set_behaviour_param(room, "f1", "Campfire", "size", 1.5)
    assert fixed["entities"][0]["behaviour_config"]["Campfire"] == {"light_radius": 5000, "size": 1.5}


def test_studio_shows_a_fire_as_it_plays_and_says_why() -> None:
    shown = ops.campfire_of(_room(fire_settings={"light_radius": 5000, "size": 1.2})["entities"][0]) or {}
    assert shown["light_radius"] == 1280.0 and shown["size"] == 1.2
    assert shown["error"] == "light_radius 5000 is outside 32 to 1280: played as 1280"


def test_studios_field_takes_a_light_of_up_to_40_m(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import studio_inspector

    monkeypatch.setattr(studio_inspector, "gui", MagicMock())
    room = _room(fire_settings={"light_radius": 1056})
    studio, edits = MagicMock(), list[dict[str, Any]]()
    studio._entity.side_effect = lambda _id: room["entities"][0]
    studio._edit.side_effect = lambda edit, _said: edits.append(edit(room))
    studio_inspector.InspectorMixin._campfire_look(studio, MagicMock(), "f1", ops.campfire_of(room["entities"][0]) or {}, 300)
    text, commit = next(c.args for c in studio._field.call_args_list if c.kwargs.get("key") == "fire_radius")
    assert text == "33"
    commit("41")
    assert edits == [] and studio._say.call_args.args == ("Light reaches: a number from 1 to 40.",)
    commit("40")
    assert edits[0]["entities"][0]["behaviour_config"]["Campfire"]["light_radius"] == 1280


def test_studio_says_a_river_plays_at_its_limit() -> None:
    from engine.studio import Studio

    said: list[str] = []
    window = SimpleNamespace(hd2d_renderer=SimpleNamespace(
        settings=parse_hd2d(_room({**BROOK, "flow": 12})["settings"]["hd2d"], lenient=True), water_error=None,
        precipitation=SimpleNamespace(error=None)))
    enter_room(window)
    studio = SimpleNamespace(window=window, project=SimpleNamespace(current="start"),
                             _say=lambda text, ok: said.append(text))
    for _ in range(3):
        Studio._weather_message(studio)  # type: ignore[arg-type]
    assert said == ["Saved outside its limits: river 'brook': flow 12 is outside 0 to 8: played as 8"]


def test_studios_chimney_boxes_set_the_offsets_and_refuse_what_is_past_them(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import studio_inspector

    monkeypatch.setattr(studio_inspector, "gui", MagicMock())
    room = _room(fire_settings={"offset_up": 6})
    studio, edits, said = MagicMock(), list[dict[str, Any]](), list[str]()
    studio._entity.side_effect = lambda _id: room["entities"][0]
    studio._edit.side_effect = lambda edit, _said: edits.append(edit(room))
    studio._say.side_effect = lambda text, **_kw: said.append(text)
    studio_inspector.InspectorMixin._campfire_look(studio, MagicMock(), "f1", ops.campfire_of(room["entities"][0]) or {}, 300)
    fields = {c.kwargs.get("key"): c.args for c in studio._field.call_args_list}
    assert fields["fire_offset_up"][0] == "6" and fields["fire_offset_x"][0] == "0"
    fields["fire_offset_up"][1]("7.5")
    fields["fire_offset_x"][1]("-3")
    assert [e["entities"][0]["behaviour_config"]["Campfire"] for e in edits] == [{"offset_up": 7.5}, {"offset_up": 6, "offset_x": -3.0}]
    fields["fire_offset_up"][1]("101")
    assert len(edits) == 2 and said and "from -10 to 100" in said[-1]
    assert fields["fire_smoke_amount"][0] == "1"  # (its own box: it writes smoke_amount and nothing else)
    fields["fire_smoke_amount"][1]("2")
    assert edits[-1]["entities"][0]["behaviour_config"]["Campfire"] == {"offset_up": 6, "smoke_amount": 2.0}
    fields["fire_smoke_amount"][1]("4.5")
    assert len(edits) == 3 and "from 0 to 4" in said[-1]
    toggles = {c.args[0]: c.args for c in studio._toggle.call_args_list}
    assert toggles["Sparks and embers"][1] is True
    toggles["Sparks and embers"][2](False)
    assert edits[-1]["entities"][0]["behaviour_config"]["Campfire"]["sparks"] is False
