"""#719 / TD0 B-03, B-12 (TD2-S2): after a project switch, what was read from the first project is read again.

Each test switches the legacy main menu (``MainMenuOverlay._apply_project_root``, the one in-window project switch)
from project A to project B, the current folder left at A, and checks that one cache or window-owned object serves
B's data: the module-level caches through ``engine.paths._project_changed``, the window's objects through
``GameWindow.on_project_switched``. The scan that keeps new module-level caches registered:
tests/test_project_cache_contract.py.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import MethodType, SimpleNamespace
from typing import Any, Iterator

import pytest

from tests._typing import as_any

pytestmark = [pytest.mark.fast]

_MOD = """from engine.plugin_system import MeshPlugin


class _Mod(MeshPlugin):
    def on_enable(self, ctx):
        ctx._window.mods_log.append("enable {tag}")

    def on_disable(self, ctx):
        ctx._window.mods_log.append("disable {tag}")


def create_plugin():
    return _Mod()
"""

# Project A's and B's own settings (config.json): lighting and day/night.
_LIGHTING = {"a": {"lighting_ambient_color": [11, 12, 13, 255], "lighting_max_static_lights": 7,
                   "lighting_shadows_mode": "none", "day_night_cycle_length_seconds": 100.0},
             "b": {"lighting_ambient_color": [91, 92, 93, 255], "lighting_max_static_lights": 9,
                   "lighting_shadows_mode": "hard", "day_night_cycle_length_seconds": 900.0}}


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _project(root: Path, tag: str) -> Path:
    """A project whose translation, theme, prefab, perk, effect preset and mod all carry ``tag``."""
    _write(root / "config.json", {"title": f"Game {tag}", "game_id": f"game-{tag}-0000",
                                  "start_scene": "scenes/start.json", "width": 320, "height": 200, "vsync": False,
                                  "fullscreen": False, "main_menu_scene": None, **_LIGHTING[tag]})
    _write(root / "scenes" / "start.json", {"name": "Start", "schema_version": 1, "version": 1, "layers": [],
                                            "entities": []})
    _write(root / "locales" / "en.json", {"s2.probe": f"Project {tag}"})
    _write(root / "assets" / "data" / "themes.json", {f"theme_{tag}": {"description": tag}})
    _write(root / "assets" / "prefabs.json", [{"id": f"prefab_{tag}", "display_name": f"Prefab {tag}",
                                               "entity": {"name": f"thing_{tag}"}}])
    _write(root / "packs" / f"pack_{tag}" / "perks.json", {"perks": [{"id": f"perk_{tag}"}]})
    _write(root / "fx" / "presets.json", {"schema_version": 1, "presets": {f"spark_{tag}": {"rate": 1}}})
    _write(root / "mods" / f"mod_{tag}" / "mod.json", {"id": f"mod_{tag}", "entry_point": "main"})
    _write(root / "mods" / f"mod_{tag}" / "main.py", _MOD.format(tag=tag))
    return root.resolve()


@pytest.fixture()
def projects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, Path]]:
    """Projects A and B; the current folder is A's (as after ``mesh edit A``), and stays there. The caches these
    tests fill are fresh ones, put back afterwards, whatever the switch clears."""
    import engine.behaviour_event_router as event_router
    import engine.behaviours.animator as animator
    import engine.command_palette as command_palette
    import engine.editor_controller as editor_controller
    import engine.encounter_sets as encounter_sets
    import engine.i18n as i18n
    import engine.input_hints as input_hints
    import engine.monster.battle_sprite_view as battle_sprite_view
    import engine.scene_lifecycle_controller as scene_lifecycle
    import engine.ui_overlays.game_theme as game_theme
    import engine.ui_theme as ui_theme

    for module, name, fresh in ((i18n, "_LOCALE_CACHE", dict), (i18n, "_ACTIVE_LOCALE", lambda: "en"),
                                (encounter_sets, "_THEME_MANAGER", lambda: None),
                                (editor_controller, "PREFAB_PALETTE", lambda: None),
                                (input_hints, "_KEYBOARD_HINTS", dict),
                                (battle_sprite_view, "_CLIP_SHEET_TEXTURE_CACHE", dict),
                                (scene_lifecycle, "_MUSIC_WARNED", set), (ui_theme, "_warned", set),
                                (game_theme, "_warned", set), (animator, "_missing_layer_sheets", set),
                                (event_router, "_UNRESOLVED_WARNED", set)):
        monkeypatch.setattr(module, name, fresh())
    command_palette._list_prefab_ids_from_assets.cache_clear()
    for name in ("MESH_SAVE_DIR", "MESH_SHADOWS_MODE", "MESH_SHADOWCAST_DEBUG"):
        monkeypatch.delenv(name, raising=False)
    a, b = _project(tmp_path / "project_a", "a"), _project(tmp_path / "project_b", "b")
    monkeypatch.chdir(a)
    monkeypatch.setenv("MESH_REPO_ROOT", str(a))
    yield a, b
    command_palette._list_prefab_ids_from_assets.cache_clear()
    for key in [key for key in sys.modules if key.startswith(("mods.mod_a", "mods.mod_b"))]:
        sys.modules.pop(key, None)


def _window(root: Path) -> Any:
    """A game window open on project ``root`` with the objects GameWindow builds from the project: effect presets,
    perks, lighting and day/night, mods. (Its ``on_project_switched`` is GameWindow's.)"""
    from engine.config import load_config
    from engine.day_night import DayNightCycle
    from engine.fx_presets import build_fx_preset_registry
    from engine.game import GameWindow
    from engine.lighting import LightManager
    from engine.paths import pin_config
    from engine.perks import PerkManager
    from engine.plugin_system import PluginManager

    config = load_config(str(root / "config.json"))
    pin_config(config)
    window = SimpleNamespace(engine_config=config, editor_controller=SimpleNamespace(active=False),
                             world_controller=None, paused=False, width=320, height=200, mods_log=[])
    window.fx_presets = build_fx_preset_registry()
    perks = PerkManager()
    perks.load_perks()
    window.game_state_controller = SimpleNamespace(perk_manager=perks)
    window.lighting = LightManager(window, ambient_color=tuple(config.lighting_ambient_color),
                                   max_static_lights=config.lighting_max_static_lights,
                                   shadows_mode=config.lighting_shadows_mode)
    window.lighting.base_ambient_color = window.lighting.ambient_color
    window.day_night = DayNightCycle(window.lighting, enabled=False,
                                     cycle_length_seconds=config.day_night_cycle_length_seconds)
    window.plugin_manager = PluginManager()
    window.plugin_manager.load_all(window, root / "mods")
    window.plugin_manager.enable_all()
    for name in ("on_project_switched", "_load_mods"):  # (the seam, and the mod loading it shares with GameWindow)
        method = getattr(GameWindow, name, None)
        if method is not None:
            setattr(window, name, MethodType(method, window))
    return window


def _switch(window: Any, root: Path) -> None:
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    MainMenuOverlay(as_any(window))._apply_project_root(str(root))


# --- module-level caches (engine.paths._project_changed) ---------------------------------------------------------


def test_translations(projects: tuple[Path, Path]) -> None:
    from engine.i18n import tr

    a, b = projects
    window = _window(a)
    assert tr("s2.probe") == "Project a"
    _switch(window, b)
    assert tr("s2.probe") == "Project b", "the first project's translations were kept (i18n._LOCALE_CACHE)"


def test_themes_and_encounter_sets(projects: tuple[Path, Path]) -> None:
    from engine.encounter_sets import get_theme_manager

    a, b = projects
    window = _window(a)
    get_theme_manager().load_data()
    assert set(get_theme_manager().themes) == {"theme_a"}
    _switch(window, b)
    get_theme_manager().load_data()
    assert set(get_theme_manager().themes) == {"theme_b"}, "the first project's themes were kept (_THEME_MANAGER)"


def test_command_palette_prefab_ids(projects: tuple[Path, Path]) -> None:
    from engine.command_palette import _list_prefab_ids_from_assets

    a, b = projects
    window = _window(a)
    assert _list_prefab_ids_from_assets() == ("prefab_a",)
    _switch(window, b)
    assert _list_prefab_ids_from_assets() == ("prefab_b",), "the palette offered the first project's prefabs"


def test_legacy_editor_prefab_palette(projects: tuple[Path, Path]) -> None:
    from engine.editor_controller import get_prefab_palette

    a, b = projects
    window = _window(a)
    assert [row.get("id") for row in get_prefab_palette()] == ["prefab_a"]
    _switch(window, b)
    assert [row.get("id") for row in get_prefab_palette()] == ["prefab_b"], "PREFAB_PALETTE kept the first project's"


def test_input_hints(projects: tuple[Path, Path]) -> None:
    """A's controls bind interact to F; B's bind nothing yet (its help screen sets them as it draws): B's prompt
    shows the default key, not A's."""
    from engine.input_hints import get_action_hint, set_keyboard_hints

    a, b = projects
    window = _window(a)
    set_keyboard_hints({"interact": ["F"]})
    assert get_action_hint("interact", "keyboard") == "F"
    _switch(window, b)
    assert get_action_hint("interact", "keyboard") == "E", "the first project's key labels were kept"


def test_monster_battle_sprite_textures(projects: tuple[Path, Path]) -> None:
    """The same sheet path in two projects is two pictures."""
    from engine.monster.battle_model import BattleSprite, BattleSpriteClip
    from engine.monster.battle_sprite_view import _load_battle_sprite_texture_pools
    from engine.paths import project_root

    def frames(spec: Any) -> Any:
        return SimpleNamespace(frames=[f"{project_root().name}:{spec.path}"])

    def sheet_frames(path: str, *_size: int) -> list[str]:
        return [f"{project_root().name}:{path}"]

    sprite = BattleSprite(sheet="sprites/beast.png", columns=1, rows=1, frame_width=16, frame_height=16,
                          clips={"idle": BattleSpriteClip(frames=(0,)),
                                 "attack": BattleSpriteClip(frames=(0,), sheet="sprites/beast_attack.png")})
    a, b = projects
    window = _window(a)
    window.animation_factory = SimpleNamespace(sheets=SimpleNamespace(get_or_build=frames))
    window.assets = SimpleNamespace(load_sprite_sheet=sheet_frames)
    assert {pool[0] for pool in _load_battle_sprite_texture_pools(window, sprite).values()} == {
        "project_a:sprites/beast.png", "project_a:sprites/beast_attack.png"}
    _switch(window, b)
    assert {pool[0] for pool in _load_battle_sprite_texture_pools(window, sprite).values()} == {
        "project_b:sprites/beast.png", "project_b:sprites/beast_attack.png"}, "the first project's pictures"


@pytest.mark.parametrize("module_name, attr", [
    ("engine.scene_lifecycle_controller", "_MUSIC_WARNED"),
    ("engine.ui_theme", "_warned"),
    ("engine.ui_overlays.game_theme", "_warned"),
    ("engine.behaviours.animator", "_missing_layer_sheets"),
    ("engine.behaviour_event_router", "_UNRESOLVED_WARNED"),
])
def test_warn_once_sets(projects: tuple[Path, Path], module_name: str, attr: str) -> None:
    """B-12: a warning given once in the first project (keyed by the message, a project-relative path or a
    behaviour's names) is given again in the second, which has the same mistake."""
    import importlib

    a, b = projects
    window = _window(a)
    warned = getattr(importlib.import_module(module_name), attr)
    warned.add("s2-probe")
    _switch(window, b)
    assert "s2-probe" not in getattr(importlib.import_module(module_name), attr), \
        f"{module_name}.{attr} hides the second project's warning"


# --- window-owned objects (GameWindow.on_project_switched) --------------------------------------------------------


def test_effect_presets(projects: tuple[Path, Path]) -> None:
    a, b = projects
    window = _window(a)
    assert window.fx_presets.resolve("spark_a") == {"rate": 1}
    _switch(window, b)
    assert window.fx_presets.resolve("spark_b") == {"rate": 1}, "the first project's effect presets were kept"
    with pytest.raises(ValueError):
        window.fx_presets.resolve("spark_a")


def test_perks_follow_the_project_not_the_current_folder(projects: tuple[Path, Path]) -> None:
    """#675 too: the perks of the project's ``packs``, not of the current folder's (A's here)."""
    a, b = projects
    window = _window(a)
    assert window.game_state_controller.perk_manager.get_perk("perk_a") is not None
    _switch(window, b)
    perks = window.game_state_controller.perk_manager
    assert (perks.get_perk("perk_a"), perks.get_perk("perk_b") is not None) == (None, True), \
        "the perks are the first project's (or the current folder's packs)"


def test_lighting(projects: tuple[Path, Path]) -> None:
    a, b = projects
    window = _window(a)
    _switch(window, b)
    lighting = window.lighting
    assert (lighting.base_ambient_color, lighting._max_static_lights, lighting.shadows_mode) == (
        (91, 92, 93, 255), 9, "hard"), "the lighting keeps the first project's settings"


def test_day_night(projects: tuple[Path, Path]) -> None:
    a, b = projects
    window = _window(a)
    _switch(window, b)
    assert window.day_night._cycle_length_seconds == 900.0, "the day/night clock keeps the first project's day"


def test_mods(projects: tuple[Path, Path]) -> None:
    a, b = projects
    window = _window(a)
    assert window.mods_log == ["enable a"]
    _switch(window, b)
    assert (window.plugin_manager.loaded_ids, window.mods_log) == (["mod_b"], ["enable a", "disable a", "enable b"]), \
        "the first project's mods kept running, and the second's never loaded"


def test_a_switch_leaves_none_of_the_first_project_s_mod_behaviours(projects: tuple[Path, Path]) -> None:
    """TD4-M1 (owner D4): a behaviour project A's mod registered is gone once B is open; B's mod's is there."""
    from engine.behaviours.registry import BEHAVIOUR_REGISTRY, unregister_behaviours_from

    a, b = projects
    for root, tag in ((a, "a"), (b, "b")):
        _write(root / "mods" / f"mod_{tag}_behaviours" / "mod.json", {"id": f"mod_{tag}_behaviours"})
        _write(root / "mods" / f"mod_{tag}_behaviours" / "main.py",
               "from engine.behaviours.base import Behaviour\nfrom engine.behaviours.registry import register_behaviour\n"
               "from engine.plugin_system import MeshPlugin\n\n\n"
               f"@register_behaviour('td4_m1_mod_{tag}', description='project {tag}')\nclass Probe(Behaviour):\n"
               "    pass\n\n\ndef create_plugin():\n    return MeshPlugin()\n")
    try:
        window = _window(a)
        assert "td4_m1_mod_a" in BEHAVIOUR_REGISTRY
        _switch(window, b)
        assert ("td4_m1_mod_a" in BEHAVIOUR_REGISTRY, "td4_m1_mod_b" in BEHAVIOUR_REGISTRY) == (False, True), \
            "project A's mod behaviour is still registered after the switch to B"
    finally:
        unregister_behaviours_from("mods")


def test_mods_that_fail_to_load_are_reported_under_their_own_code(projects: tuple[Path, Path]) -> None:
    """TD4-M1 (audit defect 6): the mods loading swallow has its own code, GAME-011 (it shared GAME-004 with the
    project lighting's ambient alpha)."""
    from engine.game import GameWindow
    from engine.swallowed_exceptions import read_counts

    def broken(*_args: Any) -> None:
        raise RuntimeError("mods unreadable")

    window = SimpleNamespace(plugin_manager=SimpleNamespace(load_all=broken))
    before = read_counts()
    GameWindow._load_mods(as_any(window))
    after = read_counts()
    assert (after.get("GAME-011", 0) - before.get("GAME-011", 0), after.get("GAME-004", 0) - before.get("GAME-004", 0)) \
        == (1, 0)


def test_choosing_the_open_project_keeps_the_window_s_objects(projects: tuple[Path, Path]) -> None:
    """Choosing the project already open keeps the game going: nothing is rebuilt or set again, its mods aren't
    restarted. (Lighting and day/night are set in place on a switch, so they are watched for the call.)"""
    a, _b = projects
    window = _window(a)
    objects = (window.fx_presets, window.game_state_controller.perk_manager)
    set_again: list[str] = []
    window.lighting.apply_project_settings = lambda **_settings: set_again.append("lighting")
    window.day_night.set_cycle_length_seconds = lambda _seconds: set_again.append("day/night")
    _switch(window, a)
    kept = (window.fx_presets, window.game_state_controller.perk_manager) == objects
    assert (set_again, window.mods_log, kept) == ([], ["enable a"], True)


def test_a_project_file_that_cannot_be_read_does_not_stop_the_switch(projects: tuple[Path, Path],
                                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """#890 review: B's effect presets can't be built (#890 used a pack manifest that is a JSON list; load_pack reads
    that as unreadable since S12, so the build fails here directly). The switch still ends: B's room is asked for, the
    rest is B's, and the failure is reported under its code (GAME-007)."""
    from engine.swallowed_exceptions import read_counts

    def unreadable() -> None:
        raise OSError("effect presets unreadable")

    a, b = projects
    window = _window(a)
    # (the globals the switch's code reads: a test that reimports engine.game leaves ``engine.game`` another module)
    monkeypatch.setitem(window.on_project_switched.__func__.__globals__, "build_fx_preset_registry", unreadable)
    requested: list[str] = []
    window.request_scene_change = requested.append
    before = read_counts().get("GAME-007", 0)
    _switch(window, b)
    assert (window.switch_room_pending, requested) == (True, ["scenes/start.json"])
    assert read_counts().get("GAME-007", 0) == before + 1
    assert window.game_state_controller.perk_manager.get_perk("perk_b") is not None
    assert (window.plugin_manager.loaded_ids, window.lighting.base_ambient_color) == (["mod_b"], (91, 92, 93, 255))
