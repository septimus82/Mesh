"""The keys of Heavy Strike and Guard as the game's room files write them: the engine's own reading of a behaviours list
(names or objects, nonsense skipped), and the Controls page asking for them when a key is chosen."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests._typing import as_any

pytestmark = [pytest.mark.fast]

KEY = optional_arcade.arcade.key


def _keys_of(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rooms: list[Any], prefabs: str = "[]") -> dict[int, str]:
    from engine import prefabs as engine_prefabs
    from engine.behaviours import auto_attack
    from engine.paths import reset_path_caches

    (tmp_path / "assets").mkdir()
    (tmp_path / "packs" / "a" / "scenes").mkdir(parents=True)
    (tmp_path / "config.json").write_text(json.dumps({"content_roots": ["."]}), encoding="utf-8")
    (tmp_path / "assets" / "prefabs.json").write_text(prefabs, encoding="utf-8")
    (tmp_path / "packs" / "a" / "scenes" / "room.json").write_text(json.dumps({"entities": rooms}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    monkeypatch.setattr(engine_prefabs, "_instance", engine_prefabs.PrefabManager())
    reset_path_caches()
    try:
        return auto_attack.skill_keys_of_the_game()
    finally:
        reset_path_caches()


def test_a_behaviour_written_as_an_object_is_seen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    room = [{"name": "Player", "behaviours": [{"type": "AutoAttack", "heavy_key": "G"}]}]
    assert _keys_of(tmp_path, monkeypatch, room) == {KEY.G: "Heavy Strike", KEY.LSHIFT: "Guard"}


def test_a_room_with_wrong_shapes_is_skipped_not_fatal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rooms = [{"behaviours": 5, "q": ["AutoAttack"]}, {"prefab_id": ["a"], "behaviours": ["AutoAttack"]},
             {"behaviours": [3, None, "AutoAttack"]}]
    assert _keys_of(tmp_path, monkeypatch, rooms) == {KEY.F: "Heavy Strike", KEY.LSHIFT: "Guard"}


def test_the_page_hands_the_skills_keys_to_the_choice(monkeypatch: pytest.MonkeyPatch) -> None:
    """Choosing a key asks for the keys of the game's skills and gives them to ``SavedKeys.choose``."""
    from engine.ui_overlays.pause_menu import PauseMenu

    seen: list[dict[int, str]] = []

    class _Saved:
        def choose(self, action: str, key: int, others: dict[int, str]) -> tuple[bool, str]:
            seen.append(others)
            return True, "done"

    monkeypatch.setattr("engine.behaviours.auto_attack.skill_keys_of_the_game", lambda: {KEY.G: "Heavy Strike"})
    menu = PauseMenu.__new__(PauseMenu)
    menu.window = as_any(SimpleNamespace(scene_controller=None))
    menu._saved_keys = _Saved()
    menu._waiting_for = "attack"
    monkeypatch.setattr(PauseMenu, "_show_controls", lambda self, note="": None)
    menu._choose_key(KEY.G)
    assert seen == [{KEY.G: "Heavy Strike"}]
