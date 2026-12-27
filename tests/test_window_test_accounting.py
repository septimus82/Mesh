"""Window-test accounting (TD0 D-05): a ratchet whose allowlist may only shrink.

A test module that constructs a window (``GameWindow(``, ``arcade.Window(``, ``HiddenGame(``,
``pyglet.window.Window(`` or ``make_window(``, tests/_b01_arena.py's hidden GameWindow) is GL-gated the suite's way,
a ``skipif`` whose condition or reason names MESH_GL_SMOKE (tests/conftest.py then gives its tests the ``gl`` marker
and the gpu lane, where MESH_REQUIRE_GL=1 turns a GL skip into a failure), or it is listed below. Static scan of
tests/, nothing imported: the window by text, the gate by the module's AST (a comment or a docstring naming the
variable is not a gate).

Known gaps:
- a window built through any other helper is not seen (``launch_editor`` in test_map_collision_paint.py, workers
  started in a subprocess, a helper module's own factory under another name);
- gating counts per module, so one gated test hides an ungated window test in the same module;
- a module whose helper is called ``make_window`` but builds no real window would be listed (none today).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from tests._sources import python_files, text

pytestmark = [pytest.mark.fast]

TESTS = Path(__file__).resolve().parent
WINDOW = re.compile(r"\b(?:GameWindow|HiddenGame|make_window)\(|\barcade\.Window\(|\bpyglet\.window\.Window\(")
# (module-level: a test function whose own source names the variable reads, to conftest, as a GL gate made another way)
GL_VAR = "MESH_GL_SMOKE"
_HOW_TO_GATE = "Gate the window tests with a skipif naming MESH_GL_SMOKE (they then run in the gpu lane); "
_GATED = ('pytestmark = [pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1", reason="opt-in")]\n'
          "window = GameWindow(1, 2)\n")
_GATED_BY_CONSTANT = ('REASON = "set MESH_GL_SMOKE=1"\n@pytest.mark.skipif(not ok, reason=REASON)\n'
                      "def test_x():\n    GameWindow(1, 2)\n")
_COMMENT_ONLY = "# see MESH_GL_SMOKE docs\ndef test_x():\n    GameWindow(1, 2)\n"
_DOCSTRING_ONLY = '"""Needs MESH_GL_SMOKE=1."""\n@pytest.mark.skipif(not ok, reason="no arcade")\ndef test_x():\n    GameWindow(1, 2)\n'

_REAL = "D-05: opens a real (hidden) window in the default lane, no gl gate"
_ARENA = "D-05: tests/_b01_arena.make_window() opens a real hidden GameWindow in the default lane, no gl gate"
_STAND_IN = ("D-05: GameWindow over a stand-in base or a patched Window.__init__ (no real window); the text scan "
             "can't tell")
# Today's ungated window modules -> reason (existing violations, baselined). Gate one (or stop it making a window),
# then delete its line here (a stale line fails). Never add one: gate the new module instead.
ALLOWED_UNGATED: dict[str, str] = {
    "test_622_runtime_wiring.py": _ARENA,
    "test_as2_future_schema_slot.py": _ARENA,
    "test_b01_save_identity.py": _ARENA,
    "test_b01_save_recovery.py": _ARENA,
    "test_b02_primary_tag.py": _ARENA,
    "test_b03_death_counts_once.py": _ARENA,
    "test_b04_hit_particles.py": _ARENA,
    "test_b04b_collect_particles.py": _ARENA,
    "test_b08_fast_move_tunneling.py": _ARENA,
    "test_behaviour_teardown_on_delete_paths.py": _ARENA,
    "test_behaviour_teardown_on_entity_removal.py": _ARENA,
    "test_coin_drops.py": _ARENA,
    "test_content_episode_scaffold_loads.py": _REAL,
    "test_cwd_leftovers_real_window.py": _REAL,
    "test_day_night_world_clock_save.py": _ARENA,
    "test_death_player_rule.py": _ARENA,
    "test_defeat_respawn_window.py": _ARENA,
    "test_door_arrival_real_window.py": _REAL,
    "test_door_arrival_retrigger_window.py": _ARENA,
    "test_e31_touch_door_fade.py": _ARENA,
    "test_editor_launch_no_menu.py": _STAND_IN,
    "test_encounter_overlay_hud_integration.py": _STAND_IN,
    "test_entity_facts.py": _REAL,
    "test_fake_only_window_attributes.py": _ARENA,
    "test_game_loop.py": _STAND_IN,
    "test_game_window_close_keeps_active.py": _REAL,
    "test_game_window_init_order_contract.py": _STAND_IN,
    "test_game_window_resize_contract.py": _STAND_IN,
    "test_hot_reload_preflight.py": _REAL,
    "test_hud_objective_and_layout_real_window.py": _REAL,
    "test_integration.py": _STAND_IN,
    "test_interact_next_window.py": _ARENA,
    "test_legacy_editor_gate_real_window.py": _REAL,
    "test_legacy_file_ops_real_window.py": _REAL,
    "test_minimap_window.py": _ARENA,
    "test_n1_player_hp_across_rooms.py": _ARENA,
    "test_n3_attack_trace_once.py": _ARENA,
    "test_optional_arcade_fallback_contract.py": _STAND_IN,
    "test_patrol_hd2d_window.py": _ARENA,
    "test_preset_header_toast.py": _STAND_IN,
    "test_project_root_contract.py": _REAL,
    "test_quest_log_wrap_real_window.py": _REAL,
    "test_quests_follow_project_switch_real_window.py": _REAL,
    "test_quiet_save.py": _ARENA,
    "test_removed_entities_stop_listening.py": _ARENA,
    "test_retry_refused_reload.py": _ARENA,
    "test_room_bounds_real_window.py": _REAL,
    "test_runtime_diagnose.py": _REAL,
    "test_rv1_carried_room.py": _ARENA,
    "test_scene_loaded_and_window_player.py": _ARENA,
    "test_scene_persist_authored_real_window.py": _REAL,
    "test_sell_equipped_item.py": _REAL,
    "test_sl1_damage_on_touch_health.py": _ARENA,
    "test_sl2_quest_event_once.py": _ARENA,
    "test_sound_emitter_teardown.py": _ARENA,
    "test_state_lifecycle.py": _REAL,
    "test_ui_theme_real_window.py": _REAL,
    "test_window_settings.py": _STAND_IN,
}


def _gated(source: str) -> bool:
    """A ``skipif(...)`` call whose text, or a module-level string constant it names, mentions the GL variable."""
    tree = ast.parse(source)
    constants = {target.id: node.value.value for node in tree.body if isinstance(node, ast.Assign)
                 and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                 for target in node.targets if isinstance(target, ast.Name)}
    for node in ast.walk(tree):
        func = node.func if isinstance(node, ast.Call) else None
        if getattr(func, "attr", getattr(func, "id", None)) != "skipif":
            continue
        named = " ".join(constants.get(n.id, "") for n in ast.walk(node) if isinstance(n, ast.Name))
        if GL_VAR in ast.unparse(node) or GL_VAR in named:
            return True
    return False


def _makes_ungated_window(source: str) -> bool:
    return bool(WINDOW.search(source)) and not _gated(source)


def _ungated_window_modules() -> set[str]:
    found, this_file = set(), Path(__file__).resolve()  # (TESTS is resolved too, so its files compare as they are)
    for path in python_files(TESTS):
        if path == this_file or not path.name.startswith("test_"):  # (its samples name windows; it makes none)
            continue
        if _makes_ungated_window(text(path)):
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
    for call in ("GameWindow(", "arcade.Window(", "HiddenGame(", "pyglet.window.Window(", "make_window("):
        assert WINDOW.search(f"    window = {call}800, 600)"), call
    for fake in ("FakeGameWindow(", "_GameWindow(", "MockGameWindow()", "class W(GameWindow):", "remake_window("):
        assert not WINDOW.search(fake), fake
    assert not _makes_ungated_window(_GATED)
    assert not _makes_ungated_window(_GATED_BY_CONSTANT)
    # A comment or a docstring naming the variable gates nothing (the old text match let both through).
    assert _makes_ungated_window(_COMMENT_ONLY)
    assert _makes_ungated_window(_DOCSTRING_ONLY)
