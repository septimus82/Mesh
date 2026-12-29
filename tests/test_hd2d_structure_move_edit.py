"""E38 PR 2: a structure's ``move`` is a room edit (place_structure / set_structure), so it goes through ``mesh author
apply``, the MCP authoring tools and Studio like the other room edits, is checked in the settings' own words (metres),
merges into what the structure has as a behaviour's settings do, and reads in words in a proposal."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from engine import authoring
from engine import project_ops as ops

MODEL = "assets/models/stone_crossing.glb"
REPO = Path(__file__).resolve().parents[1]
MOVE = {"to": {"up": 3.0}, "seconds": 2.0, "when": {"require_flags": ["gate_open"]}}


def _room() -> dict:
    return {"name": "t", "entities": [], "settings": {"hd2d": {
        "structures": [{"id": "gate", "model": MODEL, "x": 512, "y": 384}], "ground": {"to": [1024, 768]}}}}


def _st(room: dict, sid: str) -> dict:
    found = ops.find_structure(room, sid)
    assert found is not None
    return found


def _move(room: dict, sid: str = "gate") -> Any:
    return _st(room, sid).get("move", "absent")


@pytest.mark.fast
def test_set_and_clear_a_move_and_place_with_one() -> None:
    room = ops.set_structure(_room(), "gate", move=MOVE)
    assert _move(room) == MOVE
    assert _move(ops.set_structure(room, "gate", x=600)) == MOVE, "other edits keep it"
    assert _move(ops.set_structure(room, "gate", move=None)) == "absent"
    assert _move(ops.set_structure(room, "gate", move={})) == "absent"
    placed, sid = ops.place_structure(_room(), MODEL, 64, 64, move=MOVE)
    assert _move(placed, sid) == MOVE
    assert _move(ops.place_structure(_room(), MODEL, 64, 64, move={})[0], "stone_crossing") == "absent"


@pytest.mark.fast
def test_a_part_of_a_move_keeps_the_rest_of_it() -> None:
    """#1096's rule ("keep what I didn't mention"): an object merges at every depth, a list is replaced whole."""
    room = ops.set_structure(_room(), "gate", move=MOVE)
    slower = ops.set_structure(room, "gate", move={"seconds": 5.0})
    assert _move(slower) == {**MOVE, "seconds": 5.0}
    higher = ops.set_structure(room, "gate", move={"to": {"x": 1.0}})
    assert _move(higher) == {**MOVE, "to": {"up": 3.0, "x": 1.0}}
    other = ops.set_structure(room, "gate", move={"when": {"require_flags": ["a", "b"]}})
    assert _move(other)["when"] == {"require_flags": ["a", "b"]}  # (a list: whole)
    forbid = ops.set_structure(room, "gate", move={"when": {"forbid_flags": ["night"]}})
    assert _move(forbid)["when"] == {"require_flags": ["gate_open"], "forbid_flags": ["night"]}
    with pytest.raises(ops.OpError, match="null inside"):
        ops.set_structure(room, "gate", move={"seconds": None})


@pytest.mark.fast
def test_a_wrong_move_is_refused_in_the_settings_own_words_and_changes_nothing() -> None:
    for bad, text in (("up", "must be an object"), ({"to": {"up": "3"}}, r"must be a finite number.*\(metres\)"),
                      ({"to": {"up": 5000}}, r"between .*\(metres\)"), ({"to": {}, "seconds": -1}, "seconds"),
                      ({"to": {}, "seconds": 61}, "seconds"), ({"to": {"turn": 5}}, "metres"),
                      ({"to": {}, "turn": 90}, "turning is not supported yet"), ({"seconds": 1}, "move.to"),
                      ({"to": {}, "when": ["a"]}, "when")):
        before = json.dumps(_room(), sort_keys=True)
        scene = _room()
        with pytest.raises(ops.OpError, match=text):
            ops.set_structure(scene, "gate", move=bad)
        with pytest.raises(ops.OpError, match=text):
            ops.place_structure(scene, MODEL, 64, 64, move=bad)
        assert json.dumps(scene, sort_keys=True) == before


@pytest.mark.fast
def test_a_removed_structure_cannot_be_given_a_move() -> None:
    room = ops.remove_structure(_room(), "gate")
    with pytest.raises(ops.OpError, match="There is no structure 'gate'"):
        ops.set_structure(room, "gate", move=MOVE)


@pytest.mark.fast
def test_a_proposal_says_what_a_move_does_in_words() -> None:
    before = {"world": {}, "rooms": {"r": _room()}}
    after = {"world": {}, "rooms": {"r": ops.set_structure(_room(), "gate", move=MOVE)}}
    assert authoring.summarize(before, after) == ["r: structure 'gate' rises 3 m in 2 s when gate_open is set"]
    again = {"world": {}, "rooms": {"r": ops.set_structure(after["rooms"]["r"], "gate", move={"seconds": 5.0})}}
    assert authoring.summarize(after, again) == ["r: structure 'gate' rises 3 m in 5 s when gate_open is set"]
    for move, words in (({"to": {"up": 3.0}, "seconds": 2.0}, "when the game calls it"),
                        ({"to": {"up": 3.0}, "seconds": 2.0, "when": {}}, "always (it stands there from the start)"),
                        ({"to": {"up": 3.0}, "seconds": 2.0, "when": {"forbid_flags": ["night"]}}, "when night is clear")):
        scene = ops.set_structure(_room(), "gate", move=move)
        assert authoring.summarize({"world": {}, "rooms": {"r": _room()}}, {"world": {}, "rooms": {"r": scene}}) == [
            f"r: structure 'gate' rises 3 m in 2 s {words}"]
    gone = {"world": {}, "rooms": {"r": ops.set_structure(after["rooms"]["r"], "gate", move=None)}}
    assert authoring.summarize(after, gone) == ["r: structure 'gate' no longer moves"]
    both = {"world": {}, "rooms": {"r": ops.set_structure(after["rooms"]["r"], "gate", x=640, move={"to": {"x": -2.0}})}}
    lines = authoring.summarize(after, both)
    assert len(lines) == 2 and "moves structure 'gate'" in lines[0] and "x -2 m" in lines[1]


@pytest.mark.integration
def test_mesh_author_apply_writes_a_move_into_a_room(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO / "tooling"))
    import hd2d_floors_demo

    project = hd2d_floors_demo.build(tmp_path / "proj")
    from engine.authoring_session import open_project

    assert any(op["op"] == "set_structure" and any(p["name"] == "move" for p in op["params"]) for op in authoring.describe())
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps({"changes": [
        {"op": "set_structure", "structure_id": "crossing", "move": MOVE},
        {"op": "place_structure", "model": MODEL, "x": 224, "y": 640, "move": {"to": {"x": 2}, "seconds": 1}}]}),
        encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    run = subprocess.run([sys.executable, "-m", "mesh_cli", "author", "apply", str(changes), "--project", str(project)],
                         cwd=REPO, capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stdout + run.stderr
    found = ops.structures(open_project(project).scene())
    assert found[0]["move"] == MOVE and found[1]["move"] == {"to": {"x": 2}, "seconds": 1}
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"changes": [{"op": "set_structure", "structure_id": "crossing",
                                            "move": {"to": {"up": "high"}}}]}), encoding="utf-8")
    run = subprocess.run([sys.executable, "-m", "mesh_cli", "author", "apply", str(bad), "--project", str(project)],
                         cwd=REPO, capture_output=True, text=True, env=env)
    assert run.returncode != 0 and "(metres)" in run.stdout + run.stderr


@pytest.mark.integration
def test_validate_warns_of_a_move_that_goes_nowhere_and_does_not_guess_about_flags(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO / "tooling"))
    import hd2d_floors_demo

    from engine.authoring_session import open_project
    from engine.mcp_server import tools

    project = hd2d_floors_demo.build(tmp_path / "proj")
    session = open_project(project)
    path_text = session.rooms()[0][2]
    path = project / path_text
    room = ops.set_structure(session.scene(session.rooms()[0][0]), "crossing",
                             move={"to": {"up": 2}, "when": {"require_flags": ["gate_open"]}})
    path.write_text(json.dumps(room), encoding="utf-8")
    warned = tools.validate_scene(None, str(project))["data"]["warnings"]
    assert not any("gate_open" in w for w in warned), "a flag the game's own code sets is not guessed at"
    nowhere = ops.set_structure(room, "crossing", move={"to": {"up": 0}})
    path.write_text(json.dumps(nowhere), encoding="utf-8")
    warned = tools.validate_scene(path_text, str(project))["data"]["warnings"]
    assert any("its move goes nowhere" in w for w in warned), warned


# ---------------------------------------------------------------- Studio: what the person is shown, undo, save, the play-test
from tests.test_ai_preview_player_summary import _propose, root, studio  # noqa: E402,F401,I001  (fixtures: a real StudioAIHost)


@pytest.mark.integration
def test_an_ais_move_is_shown_in_words_applies_undoes_saves_and_is_what_the_play_test_reads(root: Path, studio: tuple) -> None:  # noqa: F811
    person, host = studio
    project = person.project
    room = project.current
    label = project.label(room)
    structure = ops.structures(project.scene(room))[0]["id"]
    proposal = _propose(root, host, [{"op": "set_structure", "structure_id": structure, "move": MOVE}])
    assert proposal.summary == [f"{label}: structure '{structure}' rises 3 m in 2 s when gate_open is set"]
    assert "move" not in _st(project.scene(room), structure), "a proposal changes nothing until it is accepted"
    assert host.accept(proposal)["ok"]
    assert _st(project.scene(room), structure)["move"] == MOVE and project.is_dirty  # (what the play-test reads)
    assert project.undo() and "move" not in _st(project.scene(room), structure)
    assert project.redo() and _st(project.scene(room), structure)["move"] == MOVE
    project.save()
    on_disk = json.loads((root / project.world["scenes"][room]["path"]).read_text(encoding="utf-8"))
    assert _st(on_disk, structure)["move"] == MOVE
