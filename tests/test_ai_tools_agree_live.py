"""The interaction debugger resolves a reference as every other AI tool does (see ``tests/test_ai_tools_agree.py``):
the id first, then a name only one object has; a reference that could mean two objects is refused, naming both."""

from __future__ import annotations

from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine import runtime_diagnose
from engine.editor.editor_live_ops_controller import _find_scene_entity
from tests.test_runtime_diagnose import GUIDE, HERO, PICTURE, made  # noqa: F401

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

NAMED_LIKE_THE_GUIDES_ID = {"id": "person_2", "name": "guide", "x": 700, "y": 400, "sprite": PICTURE,
                            "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {
                                "once": False, "dialogue": {"start": "a", "nodes": {"a": {"text": "Hi."}}}}}}


def _twin(entity_id: str, x: int) -> dict[str, Any]:
    return {**NAMED_LIKE_THE_GUIDES_ID, "id": entity_id, "name": "Twin", "x": x}


def test_the_debugger_reaches_the_object_an_id_names_before_one_called_that(made: Any) -> None:  # noqa: F811
    studio = made(HERO, GUIDE, NAMED_LIKE_THE_GUIDES_ID)
    assert runtime_diagnose.diagnose(studio, "guide")["entity"]["name"] == "Guide"  # (not the one only called "guide")
    assert runtime_diagnose.diagnose(studio, "Guide")["entity_id"] == "guide"  # (a name only one has)
    assert runtime_diagnose.diagnose(studio, "person_2")["entity"]["name"] == "guide"


def test_the_debugger_refuses_a_name_two_objects_have_and_names_both(made: Any) -> None:  # noqa: F811
    studio = made(HERO, _twin("twin_a", 600), _twin("twin_b", 700))
    out = runtime_diagnose.diagnose(studio, "Twin")
    assert out["ok"] is False and out["reason"] == "ambiguous_reference"
    assert "twin_a" in out["message"] and "twin_b" in out["message"]
    studio.mode = "edit"  # (the same refusal while only editing)
    out = runtime_diagnose.diagnose(studio, "Twin")
    assert out["ok"] is False and out["reason"] == "ambiguous_reference"


def test_a_live_proposals_staged_room_resolves_a_reference_the_same_way() -> None:
    room = {"entities": [GUIDE, NAMED_LIKE_THE_GUIDES_ID, _twin("twin_a", 1), _twin("twin_b", 2)]}
    assert _find_scene_entity(room, "guide")["name"] == "Guide"
    assert _find_scene_entity(room, "Guide")["id"] == "guide"
    assert _find_scene_entity(room, "Twin") is None  # (two objects: no reference)
