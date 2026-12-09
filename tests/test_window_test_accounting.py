"""Window-test accounting (TD0 D-05): a ratchet whose allowlist may only shrink.

A test module that constructs a window (``GameWindow(``, ``arcade.Window(``, ``HiddenGame(`` or
``pyglet.window.Window(``) is GL-gated the suite's way, a skipif naming MESH_GL_SMOKE (tests/conftest.py then gives its
tests the ``gl`` marker and the gpu lane, where MESH_REQUIRE_GL=1 turns a GL skip into a failure), or it is listed
below. Static text scan of tests/, nothing imported. A module counts as gated when its text names MESH_GL_SMOKE or
``pytest.mark.gl`` anywhere, so a module whose window test is gated hides an ungated one beside it (known gap).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

TESTS = Path(__file__).resolve().parent
WINDOW = re.compile(r"\b(?:GameWindow|HiddenGame)\(|\barcade\.Window\(|\bpyglet\.window\.Window\(")
GATE = re.compile(r"MESH_GL_SMOKE|pytest\.mark\.gl\b")
# (module-level: a test function whose own source names the variable reads, to conftest, as a GL gate made another way)
_HOW_TO_GATE = "Gate the window tests with a skipif naming MESH_GL_SMOKE (they then run in the gpu lane); "
_GATED_SAMPLE = 'reason="set MESH_GL_SMOKE=1"'

_REAL = "D-05: opens a real (hidden) window in the default lane, no gl gate"
_STAND_IN = ("D-05: GameWindow over a stand-in base or a patched Window.__init__ (no real window); the text scan "
             "can't tell")
# Today's ungated window modules -> reason. Gate one (or stop it making a window), then delete its line here (a stale
# line fails). Never add one: gate the new module instead.
ALLOWED_UNGATED: dict[str, str] = {
    "test_content_episode_scaffold_loads.py": _REAL,
    "test_cwd_leftovers_real_window.py": _REAL,
    "test_door_arrival_real_window.py": _REAL,
    "test_editor_launch_no_menu.py": _STAND_IN,
    "test_encounter_overlay_hud_integration.py": _STAND_IN,
    "test_entity_facts.py": _REAL,
    "test_game_loop.py": _STAND_IN,
    "test_game_window_close_keeps_active.py": _REAL,
    "test_game_window_init_order_contract.py": _STAND_IN,
    "test_game_window_resize_contract.py": _STAND_IN,
    "test_hot_reload_preflight.py": _REAL,
    "test_hud_objective_and_layout_real_window.py": _REAL,
    "test_integration.py": _STAND_IN,
    "test_legacy_editor_gate_real_window.py": _REAL,
    "test_legacy_file_ops_real_window.py": _REAL,
    "test_optional_arcade_fallback_contract.py": _STAND_IN,
    "test_preset_header_toast.py": _STAND_IN,
    "test_project_root_contract.py": _REAL,
    "test_quest_log_wrap_real_window.py": _REAL,
    "test_quests_follow_project_switch_real_window.py": _REAL,
    "test_room_bounds_real_window.py": _REAL,
    "test_runtime_diagnose.py": _REAL,
    "test_save_after_project_switch_real_window.py": _REAL,
    "test_scene_persist_authored_real_window.py": _REAL,
    "test_sell_equipped_item.py": _REAL,
    "test_state_lifecycle.py": _REAL,
    "test_ui_theme_real_window.py": _REAL,
    "test_window_settings.py": _STAND_IN,
}


def _ungated_window_modules() -> set[str]:
    found = set()
    for path in TESTS.rglob("test_*.py"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        if WINDOW.search(text) and not GATE.search(text):
            found.add(path.relative_to(TESTS).as_posix())
    return found


def test_window_modules_are_gl_gated_or_allowlisted() -> None:
    found = _ungated_window_modules()
    new = sorted(found - ALLOWED_UNGATED.keys())
    stale = sorted(ALLOWED_UNGATED.keys() - found)
    problems = []
    if new:
        problems.append("Test modules construct a window with no gl gate (TD0 D-05):\n" + "\n".join(f"  {m}" for m in new)
                        + "\n" + _HOW_TO_GATE + "don't add them to ALLOWED_UNGATED.")
    if stale:
        problems.append("Allowlisted modules that are gated or make no window any more: remove them from ALLOWED_UNGATED "
                        "in tests/test_window_test_accounting.py:\n" + "\n".join(f"  {m}" for m in stale))
    assert not problems, "\n\n".join(problems)


def test_the_scan_sees_each_window_kind_and_the_gate() -> None:
    for call in ("GameWindow(", "arcade.Window(", "HiddenGame(", "pyglet.window.Window("):
        assert WINDOW.search(f"    window = {call}800, 600)"), call
    for fake in ("FakeGameWindow(", "_GameWindow(", "MockGameWindow()", "class W(GameWindow):"):
        assert not WINDOW.search(fake), fake
    assert GATE.search(_GATED_SAMPLE) and GATE.search("@pytest.mark.gl\n")
