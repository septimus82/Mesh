"""TD3-T2a-3: game flow (``engine.game_runtime.scene_flow``) and the one start-room rule (``scene_flow.resolve_game_start_scene``).

Owner decision 2026-12-17, "world first, everywhere": a game starts in its world's start room when it names a real one,
else in ``config.start_scene``. Here a project whose ``config.start_scene`` (A) and world start (B) disagree starts in B on
every routed path (the main-menu overlay, the main-menu behaviour, the runtime-only entry, the web entry, and the export
check). Studio's ``start_key`` ("world, else first room") is the authoring concept; ``mesh_net`` keeps its own."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine.session_state import SessionState
from tests._typing import as_any

pytestmark = [pytest.mark.integration]

B = "packs/core_regions/scenes/start.json"  # the world's start room
A = "packs/core_regions/scenes/config_start.json"  # config.start_scene


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    from engine.paths import reset_path_caches
    from engine.project_scaffold import create_project

    root = tmp_path / "game"
    create_project(root, "Game", template_id="blank")
    shutil.copy(root / B, root / A)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config["start_scene"] = A
    (root / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_REPO_ROOT", str(root))
    reset_path_caches()
    yield root
    reset_path_caches()


def _world_window(root: Path) -> SimpleNamespace:
    from engine.config import load_config
    from engine.world_controller import WorldController

    config = load_config(str(root / "config.json"))
    world = WorldController(json.loads((root / config.world_file).read_text(encoding="utf-8")))
    asked: list[str] = []
    return SimpleNamespace(engine_config=config, world_controller=world, scene_changes=asked, width=800, height=600,
                           request_scene_change=asked.append)


def test_the_rule_prefers_the_world_and_falls_back_to_config(project: Path) -> None:
    from engine.game_runtime.scene_flow import resolve_game_start_scene
    from engine.world_controller import choose_start_scene

    window = _world_window(project)
    assert resolve_game_start_scene(engine_config=window.engine_config, world_controller=window.world_controller) == B
    assert resolve_game_start_scene(engine_config=window.engine_config, world_controller=None) == A
    assert choose_start_scene("w", "c") == "w" and choose_start_scene(None, "c") == "c" and choose_start_scene(None, None) is None


def test_the_overlays_new_game_starts_in_the_worlds_room(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    monkeypatch.setattr("engine.game_state_controller.reset_session", lambda _w: None)
    window = _world_window(project)
    MainMenuOverlay(as_any(window))._handle_start_game_impl()
    assert window.scene_changes == [B]


def test_the_behaviours_new_game_starts_in_the_worlds_room(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """At base this started config.start_scene (A) whatever the world said."""
    from engine.behaviours.main_menu import MainMenuBehaviour

    monkeypatch.setattr("engine.game_state_controller.reset_session", lambda _w: None)
    window = _world_window(project)
    MainMenuBehaviour(SimpleNamespace(), as_any(window))._start_new_game_impl()
    assert window.scene_changes == [B]


def test_the_runtime_only_entry_starts_in_the_worlds_room_but_an_explicit_scene_wins(project: Path, tmp_path: Path) -> None:
    """At base this requested config.start_scene (A). An explicit scene is a request, not the start-room rule."""
    from engine.runtime_only.entry import run_runtime_scene

    def requested(**kwargs: Any) -> str:
        artifact = tmp_path / "diag.json"
        run_runtime_scene(config_path=str(project / "config.json"), diagnostics_artifact=str(artifact), quiet=True, **kwargs)
        return str(json.loads(artifact.read_text(encoding="utf-8"))["context"]["scene_requested"])

    assert requested() == B
    assert requested(scene_path=A) == A


@pytest.mark.parametrize("broken", ["[1, 2]", "42", "{}", '{"scenes": 3}', "not json"])
def test_the_runtime_only_entry_falls_back_to_config_when_the_world_is_broken(project: Path, tmp_path: Path, broken: str) -> None:
    """#934 review P3-3: the game logs a world it can't read and starts config.start_scene; so does this entry."""
    from engine.runtime_only.entry import run_runtime_scene

    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    (project / config["world_file"]).write_text(broken, encoding="utf-8")
    artifact = tmp_path / "diag.json"
    code = run_runtime_scene(config_path=str(project / "config.json"), diagnostics_artifact=str(artifact), quiet=True)
    assert json.loads(artifact.read_text(encoding="utf-8"))["context"]["scene_requested"] == A and code == 0


def test_the_web_entry_starts_in_the_worlds_room(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """At base the web entry asked the world for the room without checking that it exists; both agree on a real one.
    Since #812 it opens on the menu room first when there is one, as ``main.py`` does (it put the world before it)."""
    import web_main

    window = _world_window(project)
    window.game_state_controller = SimpleNamespace(set_var=lambda *_a: None)
    spawns: list[str] = []
    window.set_next_spawn_point, window.world_controller._start_spawn = spawns.append, "gate"
    first: list[str] = []
    window.load_scene, window.run = first.append, lambda: None
    monkeypatch.setattr("engine.config.load_config", lambda *_a: window.engine_config)
    monkeypatch.setattr(web_main, "create_window", lambda **_k: window)
    web_main.main()
    assert first.pop() == B and spawns == ["gate"]
    window.engine_config.main_menu_scene = A
    web_main.main()
    assert first.pop() == A
    window.engine_config.main_menu_scene = None
    window.world_controller = None  # no world: config.start_scene
    web_main.main()
    assert first.pop() == A


def test_the_export_check_validates_the_room_the_game_starts_in(project: Path) -> None:
    """The world's start room is the one the game starts in, so a dangling config.start_scene no longer fails an export
    whose world is fine (at base it did)."""
    from engine.tooling.export_bundle import compute_export_plan

    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    config["start_scene"] = "packs/core_regions/scenes/gone.json"
    (project / "config.json").write_text(json.dumps(config), encoding="utf-8")
    assert compute_export_plan(project).ok


# ------------------------------------------------------------------------------------------------ game flow
def test_new_game_refused_when_the_reset_fails_starts_nothing(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import diagnostics
    from engine.game_runtime.scene_flow import new_game

    def boom(_w: Any) -> None:
        raise OSError("x")

    reported: list[str] = []
    monkeypatch.setattr("engine.game_state_controller.reset_session", boom)
    monkeypatch.setattr(diagnostics, "error", lambda code, _m, source, **_k: reported.append(f"{code}@{source}"))
    window = _world_window(project)
    result = new_game(as_any(window), source="engine.behaviours.main_menu")
    assert (result.refused, result.started) == (True, False) and window.scene_changes == []
    assert reported == ["main_menu.new_game_refused@engine.behaviours.main_menu"]


def test_continue_game_loads_the_slot_into_the_session() -> None:
    from engine.game_runtime.scene_flow import continue_game

    loaded: list[str] = []
    saves = SimpleNamespace(load_game=lambda slot: loaded.append(slot) or slot == "ok")
    assert continue_game(as_any(saves), "ok") is True and continue_game(as_any(saves), "bad") is False
    assert loaded == ["ok", "bad"]


def test_every_new_game_and_reset_goes_through_game_flow() -> None:
    """The call-site table of TD3-T2a-3, as a contract: nothing under ``engine/`` but ``engine.game_runtime.scene_flow`` (and
    the reset's own module) imports ``game_state_controller.reset_session``. (The start-room rule is checked by the path
    tests above.)"""
    repo = Path(__file__).resolve().parents[1]
    allowed = {"engine/game_runtime/scene_flow.py", "engine/game_state_controller.py"}
    found = []
    for path in (repo / "engine").rglob("*.py"):
        rel = path.relative_to(repo).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        if rel not in allowed and ("import reset_session" in text and "game_state_controller import reset_session" in text):
            found.append(rel)
    assert found == []


# ------------------------------------------------------------------------------------ #933 review r2, P4-a
def test_the_overlay_clears_its_error_and_continue_flag_when_the_switch_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    def explode(*_a: Any, **_k: Any) -> None:
        raise RuntimeError("a step failed after the selection changed")

    monkeypatch.setattr("engine.projects.switch_project", explode)
    menu = MainMenuOverlay(as_any(SimpleNamespace()))
    menu._project_error, menu._continue_found = "an old refusal", True
    with pytest.raises(RuntimeError):
        menu._apply_project_root("anywhere")
    assert menu._project_error == "" and menu._continue_found is False


def test_a_failed_continue_with_no_room_falls_back_to_the_worlds_room(project: Path, tmp_path: Path) -> None:
    """TD3-T2a-4 (#934 review P3-C): both ``_fallback_to_start_scene`` copies asked for config.start_scene (A) at base."""
    from engine.save_manager import SaveManager
    from engine.savegame import LOAD_NOT_FOUND, _fallback_to_start_scene

    window = _world_window(project)
    window.scene_controller = SimpleNamespace(current_scene_path=None)
    SaveManager(as_any(window), save_dir=tmp_path / "saves")._fallback_to_start_scene(
        slot_name="slot", failed_path=tmp_path / "none.json", reason_code=LOAD_NOT_FOUND)
    assert window.scene_changes == [B]
    window.scene_changes.clear()
    _fallback_to_start_scene(window, reason_code=LOAD_NOT_FOUND, failed_path="none.json")
    assert window.scene_changes == [B]


def test_the_controls_hint_shows_in_the_worlds_start_room_not_the_configs(project: Path) -> None:
    from engine.ui_overlays.hud import PlayerHUD

    window = _world_window(project)
    window.session_state = SessionState()
    assert PlayerHUD.maybe_show_controls_hint(window, scene_id=A) is None
    assert PlayerHUD.maybe_show_controls_hint(window, scene_id=B) is not None
