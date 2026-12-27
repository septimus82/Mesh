"""A room whose ``variant_id`` is a list or an object (not a name) is skipped by the Controls page, not fatal."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests.test_skill_keys_reading import _keys_of

pytestmark = [pytest.mark.fast]

KEY = optional_arcade.arcade.key


@pytest.mark.parametrize("variant", [["a"], {"a": 1}, 5, None])
def test_a_variant_that_is_no_name_does_not_end_the_game(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variant: Any) -> None:
    rooms = [{"prefab_id": "hero", "variant_id": variant, "behaviours": ["AutoAttack"]}]
    prefabs = '[{"id": "hero", "display_name": "Hero", "tags": [], "entity": {"behaviours": ["AutoAttack"]}}]'
    assert _keys_of(tmp_path, monkeypatch, rooms, prefabs) == {KEY.F: "Heavy Strike", KEY.LSHIFT: "Guard"}
