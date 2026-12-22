"""docs/capabilities.md names every behaviour, every settings.hd2d key and every room and project edit, so agents building games
on Mesh can find what the engine already does. Add a line there when this fails."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.authoring import operations
from engine.behaviours import list_behaviours, load_builtin_behaviours
from engine.hd2d.settings import KEYS as HD2D_KEYS

pytestmark = [pytest.mark.integration]

CATALOGUE = Path(__file__).resolve().parents[1] / "docs" / "capabilities.md"


def _missing(names: set[str], spell: str = "`{}`") -> list[str]:
    text = CATALOGUE.read_text(encoding="utf-8")
    return sorted(n for n in names if spell.format(n) not in text)


def test_every_behaviour_is_in_the_catalogue() -> None:
    load_builtin_behaviours()
    assert _missing({info.name for info in list_behaviours()}) == []


def test_every_hd2d_room_key_is_in_the_catalogue() -> None:
    assert _missing(set(HD2D_KEYS), "`settings.hd2d.{}`") == []


def test_every_room_and_project_edit_is_in_the_catalogue() -> None:
    assert _missing(set(operations())) == []


def test_project_mods_are_in_the_catalogue() -> None:
    """TD4-M1 (owner D4: mods are kept): the catalogue says what `mods/` does and its limits, and no longer that there
    is no plugin system."""
    text = CATALOGUE.read_text(encoding="utf-8")
    assert ("**Project mods (`mods/`)**" in text, "No plugin system" in text) == (True, False)
