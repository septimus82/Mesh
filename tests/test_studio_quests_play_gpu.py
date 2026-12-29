"""F5: the game inside Mesh Studio uses the quests as they are edited, saved or not, and stopping a play-test puts nothing
of the game into the quests file.

A real hidden Studio over a fresh project (tests/test_room_entry_transactional's ``studio`` fixture); GL-gated
(MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest

from engine import optional_arcade
from tests import test_room_entry_transactional as s1

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this, TD0 D-05)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

studio = s1.studio  # (S1's fixture: a Studio over a fresh project, an unsaved crate added)
QUESTS = "assets/data/quests.json"


def test_play_uses_unsaved_quests_and_stop_writes_nothing_to_the_file(studio: Any) -> None:
    quests = studio.project.root / QUESTS
    on_disk = quests.read_bytes() if quests.exists() else None
    studio.project.add_quest("Wolf Pelts", steps=["Bring", "Return"], start="game")
    studio._reload()  # (what every edit does)
    manager = studio.window.quest_manager
    assert "wolf_pelts" in manager._definitions, "the room being edited sees the new quest"
    studio.play()
    try:
        assert studio.mode == "play"
        assert "wolf_pelts" in studio.window.quest_manager._definitions, "the play-test uses the quest as edited, not as saved"
    finally:
        studio.stop()
    assert studio.mode == "edit"
    assert (quests.read_bytes() if quests.exists() else None) == on_disk, "nothing of the game, or of the unsaved quest, is in the file"
    assert studio.project.is_dirty and "wolf_pelts" in [q["id"] for q in studio.project.data[QUESTS]["quests"]]
    studio.project.save()
    assert [q["id"] for q in json.loads(quests.read_text(encoding="utf-8"))["quests"]][-1] == "wolf_pelts"
