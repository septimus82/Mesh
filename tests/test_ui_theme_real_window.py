"""UI theming (#806) in a real (hidden) game window: a generated project with a ``ui_theme`` of generated frame pictures
draws its toasts, HUD counter, HP/XP bars, objective, interaction prompt, Quest Log, dialogue box and pause menu in
those frames, through
arcade's real textures and atlas; only the game HUD reads the theme (Studio's chrome never does), and the bounded
frame cache lets arcade's atlas free what it drops."""

from __future__ import annotations

import gc
import json
import sys
import time
import weakref
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine.project_scaffold import create_project
from engine.ui_overlays import game_theme
from tests._game_window_live import dispose_game_window

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)"),
              pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function")]

START = "packs/core_regions/scenes/start.json"
QUESTS = [{"id": "net", "title": "The Lost Net", "auto_start": False,
           "stages": [{"id": "find", "title": "Find the net", "text": "Old Bram left it on the shore"}]}]
THEME = {
    "text": [250, 244, 226], "text_dim": [150, 136, 118], "accent": [232, 190, 110],
    "frames": {"panel": {"image": "assets/ui/panel.png", "slice": [8, 8, 8, 8]},
               "thin": {"image": "assets/ui/thin.png", "slice": [6, 6, 6, 6]},
               "bar": {"image": "assets/ui/bar.png", "slice": [6, 6, 4, 4]}},
    "toast": {"frame": "thin", "pad": [18, 10], "top": 150},
    "objective": {"frame": "thin", "pad": [14, 12]},
    "hud": {"bar_frame": "bar", "hp_fill": [179, 64, 47], "xp_fill": [60, 140, 130]},
    "prompt": {"frame": "thin", "anchor": "bottom_center", "keycap": True},
    "quest_log": {"frame": "panel", "pad": [36, 30], "selected_fill": [30, 40, 60], "selected_outline": [232, 190, 110]},
    "dialogue": {"frame": "panel", "pad": [30, 22], "speaker": [232, 190, 110], "speaker_font_size": 18,
                 "speaker_frame": "thin", "selected_fill": [30, 40, 60]},
    "pause_menu": {"frame": "panel", "pad": [30, 24], "selected_outline": [232, 190, 110]},
}


def _project(root: Path) -> Path:
    from PIL import Image, ImageDraw

    create_project(root, "Game", template_id="blank")
    (root / "assets" / "data").mkdir(parents=True, exist_ok=True)
    (root / "assets" / "data" / "quests.json").write_text(json.dumps({"quests": QUESTS}), encoding="utf-8")
    prefabs = json.loads((root / "assets" / "prefabs.json").read_text(encoding="utf-8"))
    player = next(p for p in prefabs if p["id"] == "player")["entity"]
    player["behaviours"] = [*player["behaviours"], "Health"]
    player["behaviour_config"]["Health"] = {"max_hp": 10, "hp": 6}
    (root / "assets" / "prefabs.json").write_text(json.dumps(prefabs), encoding="utf-8")
    (root / "assets" / "ui").mkdir(parents=True, exist_ok=True)
    for name, size in (("panel", (40, 40)), ("thin", (30, 30)), ("bar", (30, 16))):
        image = Image.new("RGBA", size, (40, 28, 18, 255))
        ImageDraw.Draw(image).rectangle((2, 2, size[0] - 3, size[1] - 3), outline=(200, 150, 70, 255), width=2)
        image.save(root / "assets" / "ui" / f"{name}.png")
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config.update(ui_theme=THEME, hud_counter={})
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    return root


def _window(root: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from engine.config import load_config
    from engine.game import GameWindow

    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_SAVE_DIR", str(root.parent / "saves"))
    config = load_config(str(root / "config.json"))
    config.tour_completed = True
    window = GameWindow(width=1280, height=720, title=config.title, vsync=False, config=config)
    window.load_scene(START)
    if window.main_menu_overlay.visible:
        window.main_menu_overlay.close()
    return window


def test_a_themed_game_draws_its_dialogue_box_and_pause_menu_in_the_frames(tmp_path: Path,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    window = _window(_project(tmp_path / "game"), monkeypatch)
    drawn: list[tuple[str, tuple[float, ...], bool]] = []
    real_draw = game_theme.draw_frame

    def draw_frame(win: Any, frame: Any, *rect: float, **kw: Any) -> bool:
        ok = real_draw(win, frame, *rect, **kw)
        drawn.append((frame.image if frame else "", tuple(rect), ok))
        return ok

    monkeypatch.setattr(game_theme, "draw_frame", draw_frame)
    try:
        box = window.ui_controller.dialogue_box
        box.play([{"speaker": "Old Bram", "text": "The net is past the drying racks.", "choices": ["Thanks", "Bye"]}],
                 owner="test")
        window.on_draw()
        lay = box._current_layout()
        assert ("assets/ui/panel.png", (lay.left, lay.bottom, lay.right, lay.top), True) in drawn, drawn
        plaques = [rect for image, rect, ok in drawn if image == "assets/ui/thin.png" and ok and lay.bottom <= rect[1]
                   and rect[3] <= lay.top]  # (in the box: the objective's is too)
        assert len(plaques) == 1 and plaques[0][0] == lay.left + 30 - 15 and plaques[0][3] == lay.speaker_y + 22 / 4
        name = box._speaker_text
        assert (name.font_size, tuple(name.color)[:3]) == (18, (232, 190, 110)), "the name restyled"
        assert tuple(box._body_text.color)[:3] == (250, 244, 226), "the text in the theme's colour"
        box.clear()

        drawn.clear()
        menu = window.pause_menu
        window.paused = True
        menu.toggle()
        window.on_draw()
        panel = menu._panel_bounds()
        assert ("assets/ui/panel.png", (panel.left, panel.bottom, panel.right, panel.top), True) in drawn, drawn
        assert menu.layout_current_state().hit_targets[0].rect.left == panel.left + 30, "its themed padding"
    finally:
        dispose_game_window(window)


def test_a_themed_game_draws_its_hud_in_the_frames(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    window = _window(_project(tmp_path / "game"), monkeypatch)
    drawn: list[tuple[str, tuple[float, ...], bool]] = []  # (frame image, rectangle, drawn)
    callers: set[str] = set()
    real_draw, real_state = game_theme.draw_frame, game_theme._state

    def draw_frame(win: Any, frame: Any, *rect: float, **kw: Any) -> bool:
        ok = real_draw(win, frame, *rect, **kw)
        drawn.append((frame.image if frame else "", tuple(rect), ok))
        return ok

    def state(win: Any) -> Any:  # (who asked for the theme: the first caller outside game_theme and this test)
        caller = sys._getframe(1)
        while caller.f_globals.get("__name__") in ("engine.ui_overlays.game_theme", __name__):
            caller = caller.f_back
        callers.add(str(caller.f_globals.get("__name__")))
        return real_state(win)

    monkeypatch.setattr(game_theme, "draw_frame", draw_frame)
    monkeypatch.setattr(game_theme, "_state", state)
    try:
        hud = window.player_hud
        assert window.quest_manager.start_quest("net") is True
        window.add_counter("gold", 40)
        hud.enqueue_toast("Game saved", seconds=30.0)
        window.interact_prompt_overlay.provider = None  # (the prompt from the label the game would set)
        window.current_interactable_label = "Old Chest"
        window.on_update(1 / 60)
        window.on_draw()
        frames = {rect: image for image, rect, ok in drawn if ok}
        assert all(ok for _, _, ok in drawn), "every frame drawn with its real texture"
        for kind in ("toast:0", "counter", "objective"):
            rect = tuple(float(v) for v in hud.drawn[kind][1:])
            assert frames.get(rect) == "assets/ui/thin.png", f"{kind} {rect} not in its frame: {frames}"
        assert hud.drawn["toast:0"][4] == 720 - 150
        hp = hud.drawn["hp"][1:]
        assert frames.get(tuple(float(v) for v in hp)) == "assets/ui/bar.png" and hp[3] - hp[1] == 20 + 4 + 4
        assert sum(1 for image in frames.values() if image == "assets/ui/bar.png") == 2, "the HP and XP bars"
        prompt = [rect for rect, image in frames.items() if image == "assets/ui/thin.png" and rect[1] == 150.0]
        assert len(prompt) == 1 and prompt[0][0] + prompt[0][2] == 1280, "the prompt centred at the foot"

        drawn.clear()
        log = window.ui_controller.quest_log
        log.set_visible(True)
        window.on_draw()
        assert ("assets/ui/panel.png", log.drawn_panel, True) in drawn, "the Quest Log in its frame"
        assert log.drawn_lines and log.drawn_lines[0][2] == log.drawn_panel[0] + 36, "its themed padding"
        assert callers == {"engine.ui_overlays.hud"}, f"only the game HUD reads the theme: {callers}"

        # The frame cache: bounded, and what it drops leaves arcade's atlas (measured, not assumed).
        atlas = window.ctx.default_atlas
        frame = game_theme.style(window, "toast").frame
        theme = real_state(window)
        removed, images = atlas._textures_removed, len(atlas._images)
        refs = []
        started = time.perf_counter()
        for width in range(200, 200 + 2 * game_theme.FRAME_CACHE_SIZE):
            assert real_draw(window, frame, 10, 10, 10 + width, 70)
            refs.append(weakref.ref(theme.textures[(frame, width, 60)]))
        window.ctx.finish()
        per_frame = (time.perf_counter() - started) / (2 * game_theme.FRAME_CACHE_SIZE)
        gc.collect()
        assert len(theme.textures) == game_theme.FRAME_CACHE_SIZE
        assert sum(ref() is None for ref in refs) == game_theme.FRAME_CACHE_SIZE, "the dropped textures are freed"
        assert atlas._textures_removed - removed >= game_theme.FRAME_CACHE_SIZE, "and leave the atlas"
        assert len(atlas._images) - images <= game_theme.FRAME_CACHE_SIZE, "the atlas holds only the cached ones"
        started = time.perf_counter()
        for _ in range(200):
            real_draw(window, frame, 10, 10, 10 + 200 + 2 * game_theme.FRAME_CACHE_SIZE - 1, 70)
        window.ctx.finish()
        cached = (time.perf_counter() - started) / 200
        from engine.ui_overlays.common import _draw_rectangle_filled, _draw_tb_rectangle_outline

        started = time.perf_counter()
        for _ in range(200):  # (the plain box it replaces: fill and outline)
            _draw_rectangle_filled(center_x=100, center_y=40, width=180, height=60, color=(0, 0, 0, 170))
            _draw_tb_rectangle_outline(10, 190, 70, 10, (135, 206, 235, 255), 2)
        window.ctx.finish()
        plain = (time.perf_counter() - started) / 200
        print(f"[ui_theme] bake+draw a new 9-slice size: {per_frame * 1000:.2f} ms; a cached one: {cached * 1000:.3f} ms;"
              f" the plain box: {plain * 1000:.3f} ms")
    finally:
        dispose_game_window(window)
