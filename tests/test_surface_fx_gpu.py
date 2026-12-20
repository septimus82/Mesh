"""SurfaceFX (footstep effects) in the real renderer, hidden windows (GL-gated: MESH_GL_SMOKE=1).

One project built as a creator builds it (tooling/surfacefx_study.make_project: authoring operations only), walked
with the player's own key events:
- A: dust and footprints on painted earth while walking, none new while standing, the dust settled;
- B/C: through a pond: WaterSurface's ripples, nothing of SurfaceFX's in the water; out onto stone: six fading wet
  prints, gone in time;
- D: wet prints climbing the crossing's stairs and lying on its wooden deck 2 m up, never on the ground below; a
  print the deck's railing stands in front of is hidden (depth-tested), one in plain view is drawn;
- E: switched off, nothing is made and the frame is exactly the frame without it;
- #806 E46: the room's rain wets the stone (wet prints), and a 2D room's wet ground without rain;
- diagonal walking, the 2D room, the caps under forced steps (at most two draws), GL objects level over room changes.
"""

from __future__ import annotations

import dataclasses
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine.environment import environment_of

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


@pytest.fixture(scope="module")
def walk(tmp_path_factory: pytest.TempPathFactory) -> Any:
    import surfacefx_study as study

    built = study.make_project(tmp_path_factory.mktemp("surfacefx") / "project")
    w = study.Walk(built)
    yield w
    w.close()


def _surface_fx(w: Any) -> Any:
    return next(b for b in w.player.mesh_behaviours_runtime if type(b).__name__ == "SurfaceFX")


def _frame(w: Any) -> Any:
    w.window.motion_time = 0.0  # (the grass and water at the same moment every time)
    w.window.water_time = 0.0
    return w.frame()


def _drawn_by_marks(w: Any) -> Any:
    """The part of the picture the marks change: the frame with them against the frame without (bbox or None)."""
    from PIL import ImageChops

    marks = w.marks()
    with_marks = _frame(w)
    prints, puffs = list(marks.prints), list(marks.puffs)
    marks.prints.clear()
    marks.puffs.clear()
    without = _frame(w)
    marks.prints.extend(prints)
    marks.puffs.extend(puffs)
    return ImageChops.difference(with_marks, without).getbbox()


def _under_the_player(w: Any, z: float) -> tuple[bool, bool]:
    """A dark print laid round the player's feet, from just in front of them to well behind (up the picture, where
    the player's body is): (some of it is drawn, some of what it would draw is covered by the player). Four frames,
    with and without the print, with the player shown and hidden."""
    from PIL import ImageChops

    from engine import surface_fx as fx

    marks, player = w.marks(), w.player
    saved = list(marks.prints), list(marks.puffs)
    marks.prints.clear()
    marks.puffs.clear()
    x, y = w.feet()
    corners = ((x - 0.3, y - 0.3, z), (x + 0.3, y - 0.3, z), (x - 0.3, y + 0.8, z), (x + 0.3, y + 0.8, z))

    def pictures() -> tuple[Any, Any]:
        fx.add_print(w.window, corners, (0.0, 0.0, 0.0), 1.0, 60.0)
        with_print = _frame(w)
        marks.prints.clear()
        return with_print, _frame(w)

    try:
        shown = pictures()
        player.visible = False
        hidden = pictures()
    finally:
        player.visible = True
        marks.prints.extend(saved[0])
        marks.puffs.extend(saved[1])

    def mask(a: Any, b: Any) -> Any:
        return ImageChops.difference(a, b).convert("L").point(lambda v: 255 if v else 0)

    drawn, would_draw = mask(*shown), mask(*hidden)
    return drawn.getbbox() is not None, ImageChops.subtract(would_draw, drawn).getbbox() is not None


def test_a_dust_and_prints_on_earth_while_walking_and_nothing_new_standing(walk: Any) -> None:
    import surfacefx_study as study

    seen = study.dust(walk)
    assert seen["prints"] >= 4 and seen["print_kinds"] == ["dirt"] and seen["puffs_while_walking"] > 0
    assert seen["steps_while_standing"] == 0 and seen["puffs_after_standing"] == 0  # (the dust settled)
    box = _drawn_by_marks(walk)
    fx, fy = walk.feet()
    sx, sy = walk.screen_of(fx, fy, 0.0)
    assert box is not None and box[0] < sx and abs((box[1] + box[3]) / 2 - sy) < 40, "drawn behind it at its feet"
    drawn, covered = _under_the_player(walk, 0.05)
    assert drawn and covered, "a print at its feet is drawn round it and hidden behind it, never over it"


def test_bc_water_is_the_waters_own_and_wet_prints_fade_out_of_it(walk: Any) -> None:
    import surfacefx_study as study

    seen = study.water(walk)
    assert seen["ripple_steps"] >= 3 and seen["ripples_alive"] >= 3  # WaterSurface's
    assert seen["marks_in_water"] == {"prints": 0, "puffs": 0}  # nothing of ours in the water
    assert "wet" in seen["print_kinds"] and set(seen["print_kinds"]) <= {"wet", "dirt"}  # (dry again on the earth)
    assert len(seen["wet_opacities"]) == 6
    assert seen["wet_opacities"] == sorted(seen["wet_opacities"], reverse=True) and len(set(seen["wet_opacities"])) == 6
    assert seen["prints_after_9s"] == 0  # (temporary: no trace left)


def test_d_prints_climb_the_stairs_and_lie_on_the_deck_never_below(walk: Any) -> None:
    import surfacefx_study as study

    seen = study.bridge(walk)
    assert seen["elevation_on_platform"] == 2.0
    climb = [z for z in seen["up_the_stairs"]["print_z"] if z < 1.95]  # (the stairs; the platform's are at 2.05)
    assert seen["up_the_stairs"]["print_kinds"] == ["wet"] and len(climb) >= 4 and min(climb) > 0.1
    assert seen["deck_prints"] >= 3 and seen["deck_print_z"] == [2.05]  # on the deck, 2 m up
    assert 0.05 not in seen["print_z"]  # (never on the ground under the deck or the platforms)
    assert seen["under_the_deck"]["prints"] == 0  # walking in the brook beneath it: the water's


def test_d_a_print_behind_the_railing_is_hidden_and_one_in_view_is_drawn(walk: Any) -> None:
    import surfacefx_study as study

    from engine import surface_fx as fx

    study.bridge(walk)  # (it ends in the brook under the deck: the camera on the crossing)
    world = walk.window.hd2d_world
    for y, drawn in ((11.4, False), (study.DECK_Y, True)):  # behind the 0.6 m south railing / in plain view
        walk.clear()
        corners = fx.print_corners(world, 16 * study.PX, y * study.PX, 2.0, (1.0, 0.0), 1)
        assert corners is not None and {round(c[2], 2) for c in corners} == {2.05}
        fx.add_print(walk.window, corners, fx.WET_RGB, 0.9, 30.0)
        assert (_drawn_by_marks(walk) is not None) is drawn, (y, drawn)


def test_e_switched_off_it_makes_nothing_and_draws_what_no_behaviour_draws(walk: Any) -> None:
    def walked(enabled: bool | None) -> tuple[Any, int, Any]:
        walk.load("meadow")
        behaviour = _surface_fx(walk)
        if enabled is None:
            walk.player.mesh_behaviours_runtime.remove(behaviour)  # (as if it had never been added)
        else:
            behaviour.settings = dataclasses.replace(behaviour.settings, enabled=enabled)
        walk.put(3.0, 2.5)
        walk.walk_to(0, 8.5)
        walk.game.step(60)
        picture = _frame(walk)
        return picture, walk.window.hd2d_renderer.draw_calls, environment_of(walk.window).room.marks

    off, off_calls, off_marks = walked(False)
    none, none_calls, _ = walked(None)
    assert off_marks is None and off_calls == none_calls
    assert list(off.getdata()) == list(none.getdata()), "switched off: the very same picture"
    on, on_calls, on_marks = walked(True)
    assert on_marks is not None and on_marks.prints and on_calls == none_calls + 1  # (prints: one draw; dust settled)
    assert list(on.getdata()) != list(none.getdata())


def test_diagonal_prints_point_the_way_it_walks(walk: Any) -> None:
    import surfacefx_study as study

    seen = study.diagonal(walk)
    assert seen["prints"] >= 4 and all(abs(a - 45.0) <= 5.0 for a in seen["angles"]), seen["angles"]


def test_the_2d_room_draws_prints_and_dust_under_the_player(walk: Any) -> None:
    import surfacefx_study as study

    seen = study.two_d(walk)
    assert seen["sand"]["prints"] >= 7 and seen["sand"]["print_kinds"] == ["sand"]
    assert set(seen["then_path"]["print_kinds"]) == {"sand", "dirt"} and seen["draw_calls"] == 2
    assert _drawn_by_marks(walk) is not None
    drawn, covered = _under_the_player(walk, 0.0)
    assert drawn and covered, "drawn under the 2D player, never over it"


def test_caps_hold_under_forced_steps_draws_stay_two_and_gl_objects_stay_level(walk: Any) -> None:
    import surfacefx_study as study

    from engine import surface_fx as fx

    walk.load("meadow")
    walk.put(3.0, 2.5)
    behaviour = _surface_fx(walk)
    behaviour.clock.stride = 1.0  # (a step every frame it moves)
    behaviour.settings = dataclasses.replace(behaviour.settings, dust=2.0, lifetime=60.0)
    most = [0, 0]
    k = walk.keys
    for leg in range(6):  # back and forth over the earth, running steps
        walk.hold((k.RIGHT if leg % 2 == 0 else k.LEFT,), 40,
                  each=lambda: most.__setitem__(slice(None), [max(most[0], len(walk.marks().prints)),
                                                              max(most[1], len(walk.marks().puffs))]))
    assert most[0] == fx.MAX_PRINTS and most[1] <= fx.MAX_PUFFS
    _frame(walk)
    assert walk.marks().draw_calls <= 2
    counts = []
    for room in ("meadow", "yard", "meadow", "yard", "meadow"):
        walk.load(room)
        walk.hold((k.RIGHT,), 40)
        _frame(walk)
        counts.append(study._gl_counts(walk.window))
    assert counts[1] == counts[3] and counts[2] == counts[4], counts


def test_rain_wets_the_stone_square_and_the_2d_yard_is_wet_after_the_rain(walk: Any) -> None:
    """#806 E46: the room's own rain (set_rain) and wet ground (set_wet_ground), loaded as the game loads them."""
    import json

    import surfacefx_study as study

    from engine import authoring
    from engine.studio_project import Project

    root = Path(walk.built["root"])
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])

    def edit(room: str, change: dict[str, Any]) -> None:
        authoring.apply(project, [{"room": walk.built[room], **change}])
        project.save()

    edit("meadow", {"op": "set_rain", "strength": "steady"})
    edit("yard", {"op": "set_wet_ground", "wet": True})
    try:
        walk.load("meadow")
        walk.put(6.5, study.POND[1])  # (east of the pond, on the stone)
        walk.clear()
        walk.walk_to(0, 11.5)
        seen = study._summary(walk.marks())
        assert seen["prints"] >= 4 and seen["print_kinds"] == ["wet"], seen  # (dry stone takes none)
        yard = study.two_d(walk)  # no rain there: its wet ground
        assert yard["sand"]["prints"] >= 7 and yard["sand"]["print_kinds"] == ["wet"], yard
        assert yard["then_path"]["print_kinds"] == ["wet"] and yard["then_path"]["puffs"] == 0, yard
    finally:
        edit("meadow", {"op": "set_rain", "strength": "off"})
        edit("yard", {"op": "set_wet_ground", "wet": False})
