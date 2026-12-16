"""A shared content root outside the project stays its own project; Studio on the project doesn't save into it
(TD3-T1c-2, #917, owner decision D-6). Its refusal says so, and nothing is written."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from engine import project_ownership as po
from engine.project_save import SaveError
from engine.project_scaffold import create_project
from engine.studio_project import Project

pytestmark = pytest.mark.integration


def test_a_room_of_a_shared_root_is_refused_as_a_separate_content_root(tmp_path: Path) -> None:
    """Failed at the base: the refusal called it "another Mesh project", with no word on shared roots."""
    project = tmp_path / "P"
    create_project(project, "P")
    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    shared = tmp_path / "shared" / "scenes"
    shared.mkdir(parents=True)
    (tmp_path / "shared" / "packs").mkdir()
    shutil.copy(project / config["start_scene"], shared / "s.json")
    world = project / config["world_file"]
    doc = json.loads(world.read_text(encoding="utf-8"))
    doc["scenes"]["shared_room"] = {"label": "Shared", "path": "../../../../shared/scenes/s.json"}
    world.write_text(json.dumps(doc), encoding="utf-8")
    opened = Project.open(project, config["world_file"])
    assert opened is not None
    before = hashlib.sha256((shared / "s.json").read_bytes()).hexdigest()
    opened.scene("shared_room")  # (loads it)
    opened.dirty.add("shared_room")
    with po.acquire(project, po.STUDIO) as held:
        with pytest.raises(SaveError) as refused:
            opened.save(owner=held)
    assert "separate content root outside the project held" in str(refused.value)
    assert hashlib.sha256((shared / "s.json").read_bytes()).hexdigest() == before
