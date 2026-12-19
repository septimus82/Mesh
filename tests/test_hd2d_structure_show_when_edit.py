"""E41 (#806): a structure's ``show_when`` is a room edit (place_structure / set_structure), so it goes through
``mesh author apply``, the MCP authoring tools and Studio like the other room edits."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine import authoring
from engine import project_ops as ops
from engine.studio_hd2d import Hd2dView

MODEL = "assets/models/stone_crossing.glb"
REPO = Path(__file__).resolve().parents[1]
RULE = {"require_flags": ["raid"], "forbid_flags": ["burned"]}


def _room() -> dict:
    return {"name": "t", "entities": [], "settings": {"hd2d": {
        "structures": [{"id": "crossing", "model": MODEL, "x": 512, "y": 384}], "ground": {"to": [1024, 768]}}}}


def _rule(room: dict, sid: str = "crossing") -> object:
    return ops.find_structure(room, sid).get("show_when", "absent")


@pytest.mark.fast
def test_set_clear_and_refuse_show_when() -> None:
    room = ops.set_structure(_room(), "crossing", show_when=RULE)
    assert _rule(room) == RULE
    assert _rule(ops.set_structure(room, "crossing", x=600)) == RULE, "other edits keep it"
    assert _rule(ops.set_structure(room, "crossing", show_when=None)) == "absent"
    assert _rule(ops.set_structure(room, "crossing", show_when={})) == "absent"
    for bad, text in (("raid", "must be an object"), ({"require_flags": "raid"}, "must be a list of flag names"),
                      ({"nope": []}, "unknown keys: nope")):
        with pytest.raises(ops.OpError, match=text):
            ops.set_structure(_room(), "crossing", show_when=bad)


@pytest.mark.fast
def test_place_structure_takes_show_when() -> None:
    room, sid = ops.place_structure(_room(), MODEL, 64, 64, show_when=RULE)
    assert _rule(room, sid) == RULE
    room, sid = ops.place_structure(_room(), MODEL, 64, 64, show_when={})
    assert _rule(room, sid) == "absent"
    with pytest.raises(ops.OpError, match="unknown keys: nope"):
        ops.place_structure(_room(), MODEL, 64, 64, show_when={"nope": 1})


@pytest.mark.fast
def test_a_studio_move_keeps_show_when() -> None:
    state = {"scene": ops.set_structure(_room(), "crossing", show_when=RULE)}

    def edit(change, _ok):
        state["scene"] = change(state["scene"])
        return True

    view = SimpleNamespace(structure="crossing", studio=SimpleNamespace(_edit=edit), timings=defaultdict(list))
    assert Hd2dView.set_fields(view, "moved", x=700.0, rotation=90.0)
    assert ops.find_structure(state["scene"], "crossing")["x"] == 700.0
    assert _rule(state["scene"]) == RULE


@pytest.mark.integration
def test_mesh_author_apply_writes_show_when_into_a_room(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO / "tooling"))
    import hd2d_floors_demo

    project = hd2d_floors_demo.build(tmp_path / "proj")
    from engine.authoring_session import open_project

    assert any(op["op"] == "set_structure" and "show_when" in str(op) for op in authoring.describe())
    changes = tmp_path / "changes.json"
    changes.write_text(json.dumps({"changes": [
        {"op": "set_structure", "structure_id": "crossing", "show_when": RULE},
        {"op": "place_structure", "model": MODEL, "x": 224, "y": 640, "show_when": {"forbid_flags": ["burned"]}}]}),
        encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(REPO)}
    run = subprocess.run([sys.executable, "-m", "mesh_cli", "author", "apply", str(changes), "--project", str(project)],
                         cwd=REPO, capture_output=True, text=True, env=env)
    assert run.returncode == 0, run.stdout + run.stderr
    found = ops.structures(open_project(project).scene())
    assert found[0]["show_when"] == RULE and found[1]["show_when"] == {"forbid_flags": ["burned"]}
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"changes": [{"op": "set_structure", "structure_id": "crossing",
                                            "show_when": {"nope": 1}}]}), encoding="utf-8")
    run = subprocess.run([sys.executable, "-m", "mesh_cli", "author", "apply", str(bad), "--project", str(project)],
                         cwd=REPO, capture_output=True, text=True, env=env)
    assert run.returncode != 0 and "unknown keys: nope" in run.stdout + run.stderr
