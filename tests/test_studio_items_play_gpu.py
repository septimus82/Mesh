"""F3: the game inside Mesh Studio uses the items as they are edited, saved or not, and stopping a play-test puts nothing
of the game into the items file.

A real hidden Studio over a fresh project (tests/test_room_entry_transactional's ``studio`` fixture); GL-gated
(MESH_GL_SMOKE=1, the gpu lane)."""

from __future__ import annotations

import json
import os
from typing import Any

import pytest

from engine import optional_arcade, paths
from engine.inventory import load_item_database
from tests import test_room_entry_transactional as s1

pytestmark = [pytest.mark.integration,  # (a real hidden window: the gpu lane runs this, TD0 D-05)
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens a real hidden window: the gpu lane runs this on MESH_GL_SMOKE=1"),
              pytest.mark.filterwarnings("ignore:UIInputText is now a UIStyledWidget:DeprecationWarning")]

studio = s1.studio  # (S1's fixture: a Studio over a fresh project, an unsaved crate added)
ITEMS = "assets/data/items.json"


@pytest.fixture(autouse=True)
def _no_items_left_behind() -> Any:
    """Studio keeps its project's items as the game's item database; the next test (or project) starts without them."""
    yield
    paths._project_changed()


def test_play_uses_unsaved_items_and_stop_writes_nothing_to_the_file(studio: Any) -> None:
    items = studio.project.root / ITEMS
    on_disk = items.read_bytes()
    studio.project.add_item("Wolf Pelt", carry=7)
    studio._reload()  # (what every edit does)
    assert load_item_database().get("wolf_pelt") is not None, "the room being edited sees the new item"
    studio.play()
    try:
        assert studio.mode == "play"
        found = load_item_database().get("wolf_pelt")
        assert found is not None and found.max_stack == 7, "the play-test uses the item as edited, not as saved"
    finally:
        studio.stop()
    assert studio.mode == "edit"
    assert items.read_bytes() == on_disk, "nothing of the game, or of the unsaved item, is in the file"
    assert studio.project.is_dirty and "wolf_pelt" in [e["id"] for e in studio.project.data[ITEMS]["items"]]
    studio.project.save()
    assert [e["id"] for e in json.loads(items.read_text(encoding="utf-8"))["items"]][-1] == "wolf_pelt"
