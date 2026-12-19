"""E43 (#806): the HUD counter (config ``hud_counter``): gold, with an icon, always or when it changes."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine.ui_overlays.hud import COUNTER_FADE_S, COUNTER_SHOW_S, CounterFade, HudCounter, format_counter, parse_hud_counter

ROOM = "packs/core_regions/scenes/start.json"
ICON = "assets/ui/coin.png"


@pytest.mark.fast
def test_the_setting_is_off_unless_an_object_and_fills_in_defaults() -> None:
    assert parse_hud_counter(None) is None and parse_hud_counter(True) is None
    assert parse_hud_counter({}) == HudCounter("gold", None, "always")
    assert parse_hud_counter({"counter": "shells", "icon": ICON, "show": "on_change"}) == \
        HudCounter("shells", ICON, "on_change")
    assert parse_hud_counter({"counter": " ", "icon": "", "show": "sometimes"}) == HudCounter()


@pytest.mark.fast
def test_on_change_shows_after_a_change_then_fades_and_the_first_value_is_no_change() -> None:
    fade = CounterFade()
    assert fade.tick(10, 0.1) == 0.0  # (the game starting with 10 gold: nothing to announce)
    assert fade.tick(10, 5.0) == 0.0
    assert fade.tick(35, 0.1) == 1.0  # (a drop paid 25)
    assert fade.tick(35, COUNTER_SHOW_S - 0.1) == 1.0
    assert fade.tick(35, COUNTER_FADE_S / 2) == pytest.approx(0.5, abs=0.25)
    assert fade.tick(35, COUNTER_FADE_S) == 0.0
    assert fade.tick(-15, 0.1) == 1.0  # (a fee; counters may go below 0)


@pytest.mark.fast
def test_values_are_written_without_a_point_when_whole() -> None:
    assert (format_counter(120.0), format_counter(-5.0), format_counter(2.5)) == ("120", "-5", "2.5")


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A generated project with ``hud_counter`` in its config and a coin icon."""
    from mesh_cli.main import main as mesh

    dest = tmp_path_factory.mktemp("e43")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        assert mesh(["new", "game", "--template", "blank", "--dest", str(dest)]) == 0
    root = (dest / "game").resolve()
    from PIL import Image

    (root / ICON).parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (16, 16), (240, 200, 40, 255)).save(root / ICON)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config["hud_counter"] = {"counter": "gold", "icon": ICON, "show": "on_change"}
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return root


@pytest.mark.integration  # (a generated project in a temporary folder; a hidden game window)
@pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")
def test_the_counter_draws_in_a_real_game_frame_with_its_icon_when_gold_changes(
        project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.game import GameWindow
    from engine.public_api import run_game
    from tests._game_window_live import dispose_game_window

    seen: dict[str, Any] = {}

    def play(window: Any) -> None:  # (in place of window.run())
        try:
            hud = window.player_hud
            icons: list[Any] = []
            pixel: list[Any] = []  # (each icon draw's pixelated flag)
            seen["pixel"] = pixel
            real = optional_arcade.draw_texture_rect_compat
            monkeypatch.setattr(optional_arcade, "draw_texture_rect_compat",
                                lambda *a, **k: (icons.append(a[4]), pixel.append(k.get("pixelated")),
                                                 real(*a, **k))[2])

            def frame(dt: float = 1 / 60) -> Any:
                icons.clear()
                window.on_update(dt)
                window.on_draw()  # the real frame draw: PlayerHUD.draw -> _draw_counter
                drawn = hud.drawn.get("counter")
                return None if drawn is None else (drawn[0], len(icons))

            frame()
            seen["start"] = frame()  # (on_change: the starting gold is no change)
            window.add_counter("gold", 25)
            seen["paid"] = frame()
            window.on_update(COUNTER_SHOW_S + COUNTER_FADE_S)  # (the HUD's clock; one long frame)
            seen["faded"] = frame()
            room = window.scene_controller.room_path
            window.add_counter("gold", 75)  # (as a load or New Game changes gold: a fresh room, a new player)
            window.scene_controller.load_scene(str(room))
            frame()
            seen["reloaded"] = frame()
            window.engine_config.hud_counter = {"show": "always"}  # (no icon)
            seen["always"] = frame()
            window.engine_config.hud_counter = None
            seen["off"] = frame()
        finally:
            dispose_game_window(window)

    monkeypatch.setattr(GameWindow, "run", play)
    run_game(ROOM, project_root=project)
    assert seen["start"] is None
    assert seen["paid"] == ("25", 1), "the counter shows the new gold with its icon"
    assert seen["faded"] is None, "and fades once it has shown"
    assert seen["reloaded"] is None, "a room load (New Game, a load) is no change: the counter doesn't flash"
    assert seen["always"] == ("100", 0)
    assert seen["off"] is None
    assert seen["pixel"] and all(seen["pixel"]), "a pixel-art icon is drawn with hard pixels, not smoothed"
