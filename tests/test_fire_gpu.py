"""Milestone 23B: campfires on the GPU, in hidden windows (tooling/m23b_fire_study.py): the light a fire adds to the
ground, a tree and the cottage's wall (none once it is put out), its flames leaning in gusts, a fire behind the
cottage hidden by it until the camera turns, and Mesh Studio placing, editing, saving, reopening and playing one with
its own events, silently. GL-gated: MESH_GL_SMOKE=1."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
    pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


@pytest.fixture(autouse=True)
def _settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(tmp_path / "user_settings.json"))
    monkeypatch.setenv("MESH_STUDIO_NO_AI_BRIDGE", "1")


def test_a_fire_lights_the_ground_a_tree_and_a_wall_and_none_once_put_out(tmp_path: Path) -> None:
    import m23b_fire_study as study

    report = study.light(tmp_path)
    assert report["lamps_lit"] == 1 and report["lamps_out"] == 0
    for spot, (r, _g, b) in report["added"].items():  # (the tree is 3 m off, the wall 2 m, the ground 1.5 m)
        assert r >= (3 if spot == "tree" else 12) and r > 2 * b, (spot, report["added"])  # (warm: red, little blue)
    flicker = report["flicker_terrain"]
    assert flicker["max"] - flicker["min"] > 1.0 and flicker["max"] / flicker["min"] < 1.35  # (moves, subtly)


def test_the_flames_lean_downwind_in_gusts_and_stand_in_still_air(tmp_path: Path) -> None:
    import m23b_fire_study as study

    report = study.states(tmp_path, clips=False)
    for when in ("day", "night"):
        calm, gusty = report[f"{when}_calm"]["lean"], report[f"{when}_gusty"]["lean"]
        assert abs(calm["mean_px"]) < 3.0, calm
        assert gusty["mean_px"] > calm["mean_px"] + 5.0 and gusty["spread_px"] > calm["spread_px"], (calm, gusty)  # (east)


def test_a_fire_behind_the_cottage_is_hidden_until_the_camera_turns(tmp_path: Path) -> None:
    import m23b_fire_study as study

    report = study.occlusion(tmp_path)
    assert report["yaw_0"] == 0 and report["yaw_30"] == 0, report  # (behind the cottage: its embers and smoke too)
    assert report["yaw_180"] > 300, report  # (from the north: in the open)


def test_studio_places_edits_saves_reopens_and_plays_a_campfire_silently(tmp_path: Path) -> None:
    import m23b_fire_study as study

    report = study.studio(tmp_path)
    assert report["objects_list_has_campfire"] and report["placed"]["enabled"]
    assert report["editing_preview"]["lamps"] == 1 and report["editing_preview"]["particle_draws"] == 2
    assert report["edited"] == {"enabled": True, "size": 1.3, "smoke": True, "light": 1.4, "light_radius": 224.0,
                                "sound": "assets/ambience/forest_loop.wav", "flame": True, "logs": True,
                                "sparks": True, "offset_x": 0.0, "offset_y": 0.0, "offset_up": 0.0, "smoke_amount": 1.0}
    put_out = report["put_out"]
    assert put_out["lamps"] == 0 and put_out["particle_draws"] == 0 and put_out["crackle_enabled"] is False
    assert put_out["fire_draws"] == 1  # (its cold logs)
    assert report["saved_message"].startswith("Saved") and report["reopened"]["same"]
    assert report["reopened"]["unsaved"] == [] and report["reopened"]["lamps"] == 1
    for cycle in report["play_stop"]:
        assert cycle["mode"] == "play" and cycle["stopped"] == "edit" and cycle["campfires"] == 1
        assert cycle["lamps"] == 1 and cycle["fire_draws"] == 1 and cycle["master_volume"] == 0.0


def test_review_edges_a_bridge_fire_seventeen_fires_a_refused_gpu_and_eight_room_lamps(tmp_path: Path) -> None:
    import m23b_fire_study as study

    report = study.edges(tmp_path)
    bridge = report["bridge"]  # (on the deck, 2 m over the valley: not on the ground under it)
    assert bridge["logs_z_m"] == [bridge["deck_m"]] and bridge["anchors_z_m"] == [bridge["deck_m"]]
    assert bridge["lamps_z_m"] == [round(bridge["deck_m"] + 0.6, 3)] and bridge["ground_under_m"] < 0
    seventeen = report["seventeen"]  # (the sixteen put out don't crowd out the one lit)
    assert seventeen["registered"] == seventeen["logs"] == 17 and seventeen["flames"] == 1
    assert seventeen["lamps"] == 1 and len(seventeen["anchors_z_m"]) == 1
    refused = report["refused"]  # (no light without its fire)
    assert refused["refusals"] == 1 and all(f["lamps"] == 0 and f["logs"] == 0 and f["fire_error"]
                                            for f in refused["frames"])
    eight = report["eight_lamps"]  # (a documented limit: Studio says why the fire lights nothing)
    assert eight["room_lamps"] == 8 and "lights it can show" in eight["note"]


def test_a_fire_of_33_m_lights_the_ground_and_one_over_the_limit_plays_as_40_m(tmp_path: Path) -> None:
    """The clearing at night, the same but for the fire's reach: what each adds to the ground and the wall near it (the
    room with its light out taken away). A reach only a room file can hold (5,000 px) draws the picture of 1,280."""
    import json

    import m20e_motion_study as m20e
    import m23b_fire_study as study
    from hd2d_demo import HiddenGame

    project = study.make_project(tmp_path, "reach", night=True)
    room = json.loads((project / study.ROOM).read_text(encoding="utf-8"))
    config = next(e for e in room["entities"] if "Campfire" in e.get("behaviours", []))["behaviour_config"]["Campfire"]
    game = HiddenGame(project, size=(1280, 720))
    pictures, added = {}, {}
    try:
        for reach in (0, 640, 1056, 1280, 5000):
            config.update({"light_radius": reach or 640, "light": 1.0 if reach else 0.0})
            name = f"{study.SCENES}/reach_{reach}.json"
            (project / name).write_text(json.dumps(room), encoding="utf-8")
            game.load(name)
            game.step(30)
            assert len(game.window.environment.room.campfires) == 1, reach
            pictures[reach] = m20e.at(game, 30.0, 8.6, 3.6)
            shown, out = study._np(pictures[reach]), study._np(pictures[0])
            added[reach] = {spot: float((shown - out)[y - 4:y + 5, x - 4:x + 5].mean())
                            for spot, (x, y) in ((s, study._screen(game, p)) for s, p in study.SPOTS.items())}
    finally:
        game.close()
    for spot in ("terrain", "wall"):
        assert added[1280][spot] > added[1056][spot] > added[640][spot] > 3, added
    assert pictures[5000].tobytes() == pictures[1280].tobytes()


def test_studio_corrects_a_fire_with_two_numbers_past_their_limits_by_typing_the_limits(tmp_path: Path) -> None:
    """With Studio's own mouse and key events: each box shows what the file holds, so entering the limit it plays at is a
    change, and one is corrected while the other still waits."""
    import json

    import m23b_fire_study as study
    from hd2d_studio_demo import StudioDriver

    project = study.make_project(tmp_path, "correct", night=True)
    path = project / study.ROOM
    room = json.loads(path.read_text(encoding="utf-8"))
    fire = next(e for e in room["entities"] if "Campfire" in e.get("behaviours", []))
    fire["behaviour_config"]["Campfire"].update(light_radius=5000, size=4)
    path.write_text(json.dumps(room), encoding="utf-8")
    d = StudioDriver(project)
    try:
        d.button(d.studio.project.label(next(k for k, _l, p in d.studio.project.rooms() if p.endswith("hills.json"))))
        d.advance(3)
        d.studio.select(fire["id"])
        d.advance(3)

        def shown() -> tuple[str, str, bool]:
            boxes = d.studio._focusable
            return boxes["fire_radius"].text, boxes["fire_size"].text, any("Correct it here" in t.replace("\n", " ")
                                                                           for t in d.labels())

        assert shown() == ("156.25", "4.0", True)
        d.type_into("fire_radius", "40")
        assert shown() == ("40", "4.0", True), d.studio.message
        d.type_into("fire_size", "1.5")
        assert shown() == ("40", "1.5", False), d.studio.message
        d.key(d.arcade.key.S, d.arcade.key.MOD_CTRL)
        d.advance()
    finally:
        d.close()
    saved = next(e for e in json.loads(path.read_text(encoding="utf-8"))["entities"] if e["id"] == fire["id"])
    assert saved["behaviour_config"]["Campfire"] == {**fire["behaviour_config"]["Campfire"], "light_radius": 1280, "size": 1.5}


def test_a_chimneys_smoke_shows_over_a_roof_not_behind_it_and_a_fire_in_a_picture_only_lights(tmp_path: Path) -> None:
    import m23b_fire_study as study

    report = study.chimneys(tmp_path)  # (no logs, flame or sparks: smoke from 4.5 m up; 20 of them are drawn without error)
    assert report["roof_px"] > 200, report  # (smoke over the cottage's roof)
    assert report["behind_px"] == 0, report  # (the same smoke from the ground behind the cottage: hidden by it)
    assert report["picture_lamps"] == 1 and report["cost_20_smoke_only"]["draw_calls"] > 0, report


def test_a_bigger_smoke_amount_rises_higher_in_bigger_thicker_puffs_and_changes_no_other_fire(tmp_path: Path) -> None:
    import m23b_fire_study as study

    report = study.amounts(tmp_path)  # (a chimney at 1 and at 4 in calm air, a plain campfire's smoke beside it)
    one, four = report["one"], report["four"]  # (at 1 the smoke here is a faint wisp; at 4, measured on 1280 x 720: 332 rows, 139 wide, thickness 156)
    assert four["rows"] > 200 and four["rows"] > 20 * one["rows"], report  # (rises higher: without it, 75)
    assert four["width"] > 110 and four["width"] > 5 * one["width"], report  # (bigger puffs: without them, 72)
    assert four["thickness"] > 140, report  # (thicker ones: without, 129)
    assert four["pixels"] > 20000, report  # (more of them)
    assert report["plain_side_pixels_that_differ"] == 0, report  # (the fire beside it is as it was)
