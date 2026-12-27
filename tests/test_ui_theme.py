"""UI theming (#806): config ``ui_theme`` read (engine.ui_theme), drawn (engine.ui_overlays.game_theme) by the HUD
overlays, checked by ``mesh check`` and the export. Unthemed drawing: tests/test_ui_theme_defaults_unchanged.py; a
real game frame: tests/test_ui_theme_real_window.py."""

from __future__ import annotations

import gc
import math
import re
import time
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine import ui_theme
from engine.text_draw import set_text_scale
from engine.ui_overlays import game_theme
from engine.ui_theme import DEFAULTS, Frame, resolve
from tests._sources import python_files, text
from tests.test_ui_theme_defaults_unchanged import QUEST, _FakeArcade, _hud, _player, _summary, _window

REPO = Path(__file__).resolve().parents[1]
PANEL = {"image": "assets/ui/panel.png", "slice": [4, 4, 3, 3]}


@pytest.fixture
def warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The theme's warnings, each as logged (once)."""
    seen: list[str] = []
    for module in (ui_theme, game_theme):
        monkeypatch.setattr(module, "_warned", set())
        monkeypatch.setattr(module, "logger", SimpleNamespace(warning=lambda fmt, msg: seen.append(msg)))
    return seen


# --- reading ui_theme -------------------------------------------------------------------------------------------------

@pytest.mark.fast
def test_no_theme_is_the_engine_default_itself() -> None:
    for raw in (None, {}, "nonsense", []):
        for element in ui_theme.ELEMENTS:
            assert resolve(raw, element) is DEFAULTS[element]
    assert DEFAULTS["toast"].font == "Consolas" and DEFAULTS["toast"].pad == (12.0, 6.0) and DEFAULTS["toast"].top == 110.0
    assert DEFAULTS["quest_log"].fill == (8, 12, 22, 220) and DEFAULTS["objective"].fill is None


@pytest.mark.fast
def test_an_elements_value_wins_over_the_top_levels_which_wins_over_the_default(warnings: list[str]) -> None:
    raw = {"font": ["Georgia", "Times New Roman"], "text": [250, 244, 226], "accent": [232, 190, 110, 200],
           "frames": {"panel": PANEL},
           "toast": {"font_size": 13, "text": [1, 2, 3], "frame": "panel", "pad": [18, 10], "top": 150},
           "quest_log": {"selected_fill": None, "selected_outline": [232, 190, 110]}}
    toast = resolve(raw, "toast")
    assert toast.font == ("Georgia", "Times New Roman") and toast.font_size == 13.0
    assert toast.text == (1, 2, 3, 255), "the element's own colour, alpha filled in"
    assert toast.accent == (232, 190, 110, 200), "the top level's"
    assert toast.fill == DEFAULTS["toast"].fill and toast.outline_width == 2.0, "the element's default"
    assert toast.frame == Frame("assets/ui/panel.png", (4, 4, 3, 3)) and toast.pad == (18.0, 10.0) and toast.top == 150.0
    assert toast.explicit == {"font", "font_size", "text", "accent", "frame", "pad", "top"}
    log = resolve(raw, "quest_log")
    assert log.text == (250, 244, 226, 255) and log.selected_fill is None and log.selected_outline == (232, 190, 110, 255)
    assert resolve(raw, "objective").font_size == 12.0 and resolve(raw, "hud").font_size == 14.0
    assert warnings == []


@pytest.mark.fast
def test_a_bad_value_uses_the_default_with_one_warning(warnings: list[str]) -> None:
    raw = {"text": [300, 0, 0], "frames": {"panel": PANEL, "broken": {"image": "x.png", "slice": [1, 2]}},
           "toast": {"font_size": "big", "frame": "nope", "pad": [1], "anchor": "left"},
           "prompt": {"anchor": "left", "keycap": "yes"}, "hud": "red"}
    toast = resolve(raw, "toast")
    assert (toast.text, toast.font_size, toast.frame, toast.pad) == (DEFAULTS["toast"].text, 12.0, None, (12.0, 6.0))
    assert toast.explicit == frozenset(), "anchor is not a toast's key: ignored"
    prompt = resolve(raw, "prompt")
    assert (prompt.anchor, prompt.keycap) == ("default", False)
    assert resolve(raw, "hud") == DEFAULTS["hud"]
    for _ in range(3):  # (resolved again: a hot reload, every element)
        for element in ui_theme.ELEMENTS:
            resolve(raw, element)
    assert len(warnings) == len(set(warnings)) == 8, warnings
    assert any("ui_theme.toast.frame = 'nope'" in w and "no such frame" in w for w in warnings)
    assert any("ui_theme.frames.broken" in w for w in warnings)


@pytest.mark.fast
def test_frames_fonts_and_the_files_a_theme_names(warnings: list[str]) -> None:
    raw = {"fonts": ["assets/ui/Sea.ttf", "assets\\ui\\Sea.OTF", "assets/ui/readme.txt", 3],
           "frames": {"b": {"image": "assets/ui/b.png", "slice": [1, 1, 1, 1]}, "a": PANEL, "bad": {"image": ""}},
           "hud": {"bar_frame": "missing"}, "toast": {"frame": "a"}, "quest_log": {"frame": ["a"]}}
    assert ui_theme.parse_fonts(raw) == ("assets/ui/Sea.ttf", "assets/ui/Sea.OTF")
    assert list(ui_theme.parse_frames(raw)) == ["a", "b"]
    assert [path for _, path in ui_theme.theme_files(raw)] == ["assets/ui/Sea.ttf", "assets/ui/Sea.OTF",
                                                                 "assets/ui/panel.png", "assets/ui/b.png"]
    assert ui_theme.unknown_frames(raw) == [
        "ui_theme.hud.bar_frame names the frame 'missing', which ui_theme.frames hasn't",
        "ui_theme.quest_log.frame names the frame ['a'], which ui_theme.frames hasn't"]
    assert len(warnings) == 3  # (readme.txt, 3, frames.bad)


@pytest.mark.fast
def test_the_schema_takes_the_whole_element_list_and_refuses_unknown_keys() -> None:
    from engine.schema_validation import SchemaValidationError, validate

    good = {"fonts": ["assets/ui/Sea.ttf"], "font": "Georgia", "text": [1, 2, 3], "frames": {"panel": PANEL},
            **{element: {"font_size": 12, "frame": "panel", "pad": [1, 2]} for element in ui_theme.ELEMENTS}}
    good["toast"]["top"] = 150
    good["room_name"]["top"] = 40
    good["hud"].update(bar_frame="panel", hp_fill=[1, 2, 3], xp_fill=[1, 2, 3, 4])
    good["prompt"].update(anchor="bottom_center", keycap=True)
    good["quest_log"].update(selected_fill=None, selected_outline=[1, 2, 3])
    good["dialogue"].update(speaker=[1, 2, 3], speaker_font_size=18, speaker_frame="panel", choice_font_size=12,
                            selected_fill=None, disabled=[9, 9, 9])
    good["pause_menu"].update(backdrop=None, selected_fill=[1, 2, 3], selected_outline=None, row_fill=None,
                              slider_track=[1, 2, 3], slider_fill=[1, 2, 3], slider_knob=[1, 2, 3])
    assert all(set(keys) <= set(good[element]) for element, keys in ui_theme.ELEMENT_KEYS.items()), "all in the schema"
    validate({"ui_theme": good}, "config.schema.json", "config.json")
    for bad in ({"colour": [1, 2, 3]}, {"toast": {"keycap": True}}, {"text": [256, 0, 0]}, {"fonts": ["a.png"]},
                {"frames": {"p": {"image": "p.png"}}}, {"dialogue": {"top": 1}}, {"hud": {"pad": [1, 2, 3]}},
                {"pause_menu": {"speaker": [1, 2, 3]}}, {"dialogue": {"choice_font_size": 0}}):
        with pytest.raises(SchemaValidationError):
            validate({"ui_theme": bad}, "config.schema.json", "config.json")


# --- drawing it -------------------------------------------------------------------------------------------------------

@pytest.mark.fast
def test_nine_slice_keeps_corners_and_tiles_edges_and_middle() -> None:
    from PIL import Image

    src = Image.new("RGBA", (5, 4))
    for x in range(5):
        for y in range(4):
            src.putpixel((x, y), (x * 40, y * 60, 7, 255))
    out = game_theme.bake_nine_slice(src, (1, 1, 1, 1), 12, 9)  # (middle 3x2, tiled into 10x7)
    assert out.size == (12, 9)
    px = out.load()
    assert px[0, 0] == src.getpixel((0, 0)) and px[11, 8] == src.getpixel((4, 3)), "corners as drawn"
    assert px[11, 0] == src.getpixel((4, 0)) and px[0, 8] == src.getpixel((0, 3))
    assert [px[x, 0] for x in range(1, 11)] == [src.getpixel((1 + (x - 1) % 3, 0)) for x in range(1, 11)], "top edge tiled"
    assert [px[0, y] for y in range(1, 8)] == [src.getpixel((0, 1 + (y - 1) % 2)) for y in range(1, 8)], "left edge tiled"
    assert px[7, 4] == src.getpixel((1 + 6 % 3, 1 + 3 % 2)), "middle tiled, not stretched"


@pytest.mark.fast
def test_a_frame_smaller_than_its_borders_shrinks_them_and_keeps_its_size() -> None:
    from PIL import Image

    src = Image.new("RGBA", (9, 9))
    for x in range(9):
        for y in range(9):
            src.putpixel((x, y), (x * 20, y * 20, 7, 255))
    out = game_theme.bake_nine_slice(src, (4, 4, 4, 4), 5, 7)  # (borders 4 + 4: too many for 5 wide, 7 tall)
    assert out.size == (5, 7), "drawn at the size asked, not squashed from a bigger bake"
    px = out.load()
    assert [px[x, 0][0] for x in range(5)] == [0, 20, 80, 140, 160], "2 + 2 outer border columns, 1 middle one"
    assert [px[0, y][1] for y in range(7)] == [0, 20, 40, 80, 120, 140, 160], "3 + 3 outer border rows, 1 middle"
    assert game_theme.bake_nine_slice(src, (4, 4, 4, 4), 1, 1).size == (1, 1)
    assert game_theme.bake_nine_slice(src, (4, 4, 4, 4), 9, 9).tobytes() == src.tobytes(), "room enough: as drawn"


@pytest.mark.fast
def test_baking_a_big_frame_from_a_one_pixel_middle_is_quick() -> None:
    from PIL import Image

    src = Image.new("RGBA", (9, 9), (90, 60, 30, 255))
    best = 1.0
    for _ in range(3):
        start = time.perf_counter()
        out = game_theme.bake_nine_slice(src, (4, 4, 4, 4), 500, 600)  # (pasting it pixel by pixel took 0.5 s)
        best = min(best, time.perf_counter() - start)
    assert out.size == (500, 600) and out.getpixel((250, 300)) == (90, 60, 30, 255)
    assert best < 0.05, f"{best * 1000:.1f} ms (about 1 ms expected)"


class _Texture:
    def __init__(self, image: Any) -> None:
        self.size = image.size


def _themed(raw: dict[str, Any], **window: Any) -> Any:
    """A stand-in window of a project themed ``raw`` whose frame pictures are given (nothing is read from disk)."""
    from PIL import Image

    win = _window(**window)
    win.engine_config.ui_theme = raw
    win.engine_config._config_base_dir = str(REPO / "tests" / "no_such_project")
    game_theme._state(win).images.update({f"assets/ui/{name}.png": Image.new("RGBA", (12, 10), (90, 60, 30, 255))
                                          for name in ("panel", "bar", "thin")})
    return win


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> _FakeArcade:
    arcade = _FakeArcade()
    arcade.Texture = _Texture  # type: ignore[attr-defined]
    set_text_scale(1.0)
    monkeypatch.setattr(optional_arcade, "arcade", arcade)
    monkeypatch.setattr(optional_arcade, "has_arcade", lambda: False)  # (no fonts to register here)
    return arcade


@pytest.mark.fast
def test_the_frame_cache_is_bounded_and_drops_its_oldest_textures(fake: _FakeArcade) -> None:
    window = _themed({"frames": {"panel": PANEL}})
    frame = Frame("assets/ui/panel.png", (4, 4, 3, 3))
    first = weakref.ref(game_theme._state(window).texture(frame, 100, 30))
    for width in range(101, 101 + game_theme.FRAME_CACHE_SIZE):
        assert game_theme.draw_frame(window, frame, 10, 10, 10 + width, 40)
    textures = game_theme._state(window).textures
    assert len(textures) == game_theme.FRAME_CACHE_SIZE
    gc.collect()
    assert first() is None, "the evicted texture is let go (arcade's atlas frees a texture once it is collected)"
    again = game_theme._state(window).texture(frame, 120, 30)
    assert game_theme._state(window).texture(frame, 120, 30) is again, "a cached size is reused"
    drawn = [c for c in fake.calls if c[0] == "texture"]
    assert drawn[0][2] == (60.5, 25.0, 101, 30) and drawn[0][4] is True, "whole pixels, drawn pixelated"


@pytest.mark.fast
def test_styles_are_cached_per_config_object_and_a_new_config_is_read(fake: _FakeArcade) -> None:
    window = _themed({"toast": {"font_size": 20}})
    assert game_theme.style(window, "toast") is game_theme.style(window, "toast")
    assert game_theme.style(window, "toast").font_size == 20.0 and game_theme.configured(window)
    window.engine_config = SimpleNamespace(ui_theme={"toast": {"font_size": 9}}, _config_base_dir="nowhere")
    assert game_theme.style(window, "toast").font_size == 9.0, "a hot reload's config"
    window.engine_config = SimpleNamespace()
    assert game_theme.style(window, "toast") is DEFAULTS["toast"] and not game_theme.configured(window)


@pytest.mark.integration  # (a font file in a temporary folder)
def test_fonts_are_registered_and_a_missing_family_warns(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                         warnings: list[str]) -> None:
    if not optional_arcade.has_arcade():
        pytest.skip("needs pyglet")
    import pyglet

    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "Sea.ttf").write_bytes(b"not really a font")
    added: list[str] = []
    monkeypatch.setattr(game_theme, "_registered_fonts", set())
    monkeypatch.setattr(pyglet.font, "add_file", added.append)
    monkeypatch.setattr(pyglet.font, "have_font", lambda name: name == "Sea Shanty")
    raw = {"fonts": ["assets/Sea.ttf", "assets/Gone.otf"], "font": "Sea Shanty", "toast": {"font": ["Nope", "Arial"]}}
    window = SimpleNamespace(engine_config=SimpleNamespace(ui_theme=raw, _config_base_dir=str(tmp_path)))
    game_theme.register_fonts(window)
    game_theme.register_fonts(window)  # (cached: nothing again)
    window.engine_config = SimpleNamespace(ui_theme=dict(raw), _config_base_dir=str(tmp_path))
    game_theme.register_fonts(window)  # (a new config: the same file isn't added twice)
    assert added == [str((tmp_path / "assets" / "Sea.ttf").resolve())]
    assert len(warnings) == 2, warnings
    assert "'assets/Gone.otf' is missing" in warnings[0]
    assert "'Nope' is not installed" in warnings[1] and "the next one listed" in warnings[1]


@pytest.mark.integration  # (font files in a temporary folder)
def test_a_corrupt_font_file_warns_once_and_the_game_still_starts(monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
                                                                  warnings: list[str]) -> None:
    if not optional_arcade.has_arcade():
        pytest.skip("needs pyglet")
    import pyglet

    (tmp_path / "Bad.ttf").write_bytes(b"not a font")
    (tmp_path / "Good.ttf").write_bytes(b"also fine here")
    added: list[str] = []

    def add_file(path: str) -> None:
        if path.endswith("Bad.ttf"):
            raise OSError("not a font file")  # (what pyglet raises on Windows; FreeType raises FontException)
        added.append(path)

    monkeypatch.setattr(game_theme, "_registered_fonts", set())
    monkeypatch.setattr(pyglet.font, "add_file", add_file)
    monkeypatch.setattr(pyglet.font, "have_font", lambda _name: True)
    window = SimpleNamespace(engine_config=SimpleNamespace(ui_theme={"fonts": ["Bad.ttf", "Good.ttf"]},
                                                           _config_base_dir=str(tmp_path)))
    game_theme.register_fonts(window)  # (as the game starts: raising here stopped it)
    state = game_theme._state(window)
    game_theme.style(window, "toast")
    assert game_theme._state(window) is state and not hasattr(window, "_mesh_game_theme"), "the theme is kept: not re-read (and the font retried) every frame"
    assert added == [str((tmp_path / "Good.ttf").resolve())], "the next font is still registered"
    assert len(warnings) == 1 and "'Bad.ttf' can't be loaded as a font" in warnings[0]


@pytest.mark.fast
def test_the_game_registers_theme_fonts_before_any_overlay_is_made(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.game_parts import ui_dispatcher

    order: list[str] = []

    class _Made(Exception):
        pass

    def overlays(*_a: Any, **_k: Any) -> None:
        order.append("overlays")
        raise _Made  # (the rest needs a real window)

    monkeypatch.setattr(game_theme, "register_fonts", lambda _w: order.append("fonts"))
    monkeypatch.setattr(ui_dispatcher.game_ui_wiring, "init_default_overlays", overlays)
    with pytest.raises(_Made):
        ui_dispatcher.init_ui_dispatcher(SimpleNamespace())  # type: ignore[arg-type]
    assert order == ["fonts", "overlays"]


def _texture_draws(fake: _FakeArcade) -> list[Any]:
    return [c for c in fake.calls if c[0] == "texture"]


@pytest.mark.fast
def test_themed_toasts_and_counter_use_the_frame_font_colours_and_padding(fake: _FakeArcade) -> None:
    raw = {"font": "Georgia", "text": [250, 244, 226], "frames": {"thin": {"image": "assets/ui/thin.png", "slice": [3, 3, 3, 3]}},
           "toast": {"frame": "thin", "font_size": 13, "pad": [18, 10], "top": 150}}
    window = _themed(raw, player=_player(0.0, 0.0), counter={})
    hud = _hud(window, [("Game saved", 1.0), ("Gone soon", 0.5)])
    hud.update(0.1)
    hud.draw()
    assert not [c for c in fake.calls if c[0] in ("fill", "outline")], "the frame, not the plain boxes"
    frames = _texture_draws(fake)
    assert len(frames) == 3 and [f[3] for f in frames] == [255, 255, 128], "the counter's and each toast's, faded"
    toast = hud.drawn["toast:0"]
    assert toast[4] == 600 - 150 and toast[2] == toast[4] - (22 + 2 * 10), "top 150; one line plus 2 x 10 pad"
    assert frames[1][2] == ((toast[1] + toast[3]) / 2, (toast[2] + toast[4]) / 2, toast[3] - toast[1], toast[4] - toast[2])
    texts = {c[1]: c for c in fake.calls if c[0] == "text"}
    assert texts["Game saved"][2:7] == [toast[1] + 18, toast[4] - 10, (250, 244, 226, 255), 13.0, "Georgia"]
    assert texts["Gone soon"][4] == (250, 244, 226, 128)
    counter = hud.drawn["counter"]
    assert texts["120"][2] == counter[1] + 18 and texts["120"][6] == "Georgia", "the counter: a toast's padding and font"
    assert ("Game saved", 1500.0, 13.0) not in [k[:3] for k in hud._toast_layouts], "laid out by font and size"
    assert any(k[3:5] == ("Georgia", 13.0) for k in hud._toast_layouts)


@pytest.mark.fast
def test_a_missing_frame_image_draws_the_plain_box_in_the_themed_colours(fake: _FakeArcade,
                                                                        warnings: list[str]) -> None:
    raw = {"frames": {"gone": {"image": "assets/ui/gone.png", "slice": [1, 1, 1, 1]}},
           "toast": {"frame": "gone", "fill": [10, 20, 30, 200], "outline": None}}
    hud = _hud(_themed(raw), [("Game saved", 1.0)])
    hud.draw()
    hud.draw()
    assert [c[0] for c in fake.calls if c[0] in ("fill", "outline", "texture")] == ["fill", "fill"]
    assert fake.calls[0][5] == (10, 20, 30, 200)
    assert len(warnings) == 1 and "'assets/ui/gone.png' can't be read" in warnings[0]


@pytest.mark.fast
def test_themed_hud_bars_sit_in_their_frame_and_report_it(fake: _FakeArcade) -> None:
    raw = {"frames": {"bar": {"image": "assets/ui/bar.png", "slice": [5, 5, 4, 4]}},
           "hud": {"bar_frame": "bar", "hp_fill": [179, 64, 47], "xp_fill": [60, 140, 130], "text": [1, 2, 3],
                   "font": "Georgia", "font_size": 16}}
    hud = _hud(_themed(raw, player=_player(5.0, 10.0)), [])
    hud.draw()
    hp = hud.drawn["hp"]
    assert hp[1:] == (15, 600 - 28 - 4 - 20 - 4, 225, 600 - 28), "the frame's rectangle: the bar plus its slice"
    frames = _texture_draws(fake)
    assert frames[0][2] == (120.0, (hp[2] + hp[4]) / 2, 210, 28)
    fills = [c for c in fake.calls if c[0] == "fill"]
    assert fills[0][1:] == [20, 120, 600 - 28 - 4 - 20, 600 - 28 - 4, (179, 64, 47, 255)], "half the trough"
    assert fake.calls.index(frames[0]) < fake.calls.index(fills[0]), "filled over the frame's trough, not under it"
    xp_frame = frames[1][2]
    assert hp[2] - (xp_frame[1] + xp_frame[3] / 2) == 9, "the XP frame 9 px below the HP frame"
    texts = {c[1]: c for c in fake.calls if c[0] == "text"}
    assert texts["5 / 10"][4:7] == [(1, 2, 3, 255), 16.0, "Georgia"] and texts["Lv 2"][5] == 14.0


@pytest.mark.fast
def test_a_bar_frame_whose_image_cant_be_read_leaves_the_plain_trough(fake: _FakeArcade, warnings: list[str]) -> None:
    raw = {"frames": {"gone": {"image": "assets/ui/gone.png", "slice": [5, 5, 4, 4]}},
           "hud": {"bar_frame": "gone", "fill": [9, 9, 9], "hp_fill": [179, 64, 47]}}
    hud = _hud(_themed(raw, player=_player(5.0, 10.0)), [])
    hud.draw()
    fills = [c for c in fake.calls if c[0] == "fill"]
    top = 600 - 28 - 4
    assert fills[0][1:] == [18, 222, top - 20 - 2, top + 2, (9, 9, 9, 255)], "the trough, 2 px over, in the hud fill"
    assert fills[1][1:] == [20, 120, top - 20, top, (179, 64, 47, 255)], "then half filled"
    assert not _texture_draws(fake) and len(warnings) == 1


@pytest.mark.fast
def test_a_null_hud_fill_draws_the_plain_bars_without_a_background(fake: _FakeArcade) -> None:
    hud = _hud(_themed({"hud": {"fill": None, "hp_fill": [179, 64, 47]}}, player=_player(5.0, 10.0)), [])
    hud.draw()
    colours = [c[5] for c in fake.calls if c[0] == "fill"]
    assert None not in colours and (179, 64, 47, 255) in colours, "only the bars' fills (arcade rejects a None colour)"


@pytest.mark.fast
def test_a_themed_objective_gets_its_panel_and_reports_it(fake: _FakeArcade) -> None:
    raw = {"frames": {"thin": {"image": "assets/ui/thin.png", "slice": [3, 3, 3, 3]}},
           "objective": {"frame": "thin", "pad": [14, 12], "text": [250, 244, 226]}}
    hud = _hud(_themed(raw, quests=[QUEST]), [])
    hud._draw_objective(None)
    text = next(c for c in fake.calls if c[0] == "text")
    left, bottom, right, top = hud.drawn["objective"][1:]
    assert (top, text[3]) == (580.0, 580.0 - 12), "the text a pad below the panel's top"
    assert text[2] == 800 - 20 - 14 and text[4] == (250, 244, 226, 255)
    assert left == text[2] - 300 - 14 and bottom == text[3] - 1.5 * 12 * 2 - 12
    assert _texture_draws(fake)[0][2][2:] == game_theme.snap(left, bottom, right, top)[2:], "in whole pixels"
    assert fake.calls.index(_texture_draws(fake)[0]) < fake.calls.index(text), "the panel under the text"


@pytest.mark.fast
def test_a_themed_prompt_is_measured_centred_and_shows_its_key_on_a_keycap(fake: _FakeArcade,
                                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.interaction as interaction
    from engine.ui_overlays.hud import InteractPromptOverlay

    monkeypatch.setattr(interaction, "get_interact_prompt", lambda _w, _p=None: "E: Interact: The Old Sea Chest")
    raw = {"font": "Georgia", "frames": {"plaque": {"image": "assets/ui/thin.png", "slice": [3, 3, 3, 3]}},
           "prompt": {"frame": "plaque", "anchor": "bottom_center", "keycap": True, "font_size": 15, "pad": [16, 8]}}
    InteractPromptOverlay(_themed(raw)).draw()
    label = next(c for c in fake.calls if c[0] == "draw_text" and c[1] == "Interact: The Old Sea Chest")
    key = next(c for c in fake.calls if c[0] == "draw_text" and c[1] == "E")
    frame = _texture_draws(fake)[0][2]
    width = frame[2]
    cap_height = 27 * 15 / 14  # (27 px at 14 pt: it follows the prompt's font size)
    cap = max(cap_height - 2, 0.7 * 15 * len("E") + 16)  # (the key measured in the theme's font)
    keycap = next(c for c in fake.calls if c[0] == "fill")
    assert keycap[4] - keycap[3] == round(cap_height), "the keycap as tall as its font size makes it"
    assert width == math.ceil(16 + cap + 10 + 0.7 * 15 * len("Interact: The Old Sea Chest") + 16)
    left = (800 - width) // 2  # (centred, in whole pixels)
    assert frame[0] == left + width / 2
    cap_drawn = round(left + 16 + cap) - (left + 16)  # (in whole pixels)
    assert label[2] == left + 16 + cap_drawn + 10 and label[6] == "Georgia" and label[7] == "left"
    assert key[6] == "Georgia" and key[2] == left + 16 + cap_drawn / 2


@pytest.mark.fast
def test_a_themed_quest_log_draws_its_frame_selection_and_dim_done_quests(fake: _FakeArcade,
                                                                         monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.quest_ui as quest_ui
    from engine.ui_overlays.hud import QuestLog

    entries = [_summary("a", "The Lost Net", "Find it", done=True), _summary("b", "Gulls", "Shoo them")]
    monkeypatch.setattr(quest_ui, "get_active_quests", lambda _w: list(entries))
    raw = {"font": "Georgia", "text_dim": [150, 136, 118], "accent": [232, 190, 110],
           "frames": {"panel": {"image": "assets/ui/panel.png", "slice": [4, 4, 3, 3]}},
           "quest_log": {"frame": "panel", "pad": [36, 30], "font_size": 15, "selected_fill": [30, 40, 60],
                         "selected_outline": [232, 190, 110]}}
    log = QuestLog(_themed(raw, width=1000, height=700))
    log.set_visible(True)
    log._selection_index = 1
    log.draw()
    left, bottom, right, top = log.drawn_panel
    assert _texture_draws(fake)[0][2] == ((left + right) / 2, (bottom + top) / 2, right - left, top - bottom)
    fills = [c for c in fake.calls if c[0] == "fill"]
    outlines = [c for c in fake.calls if c[0] == "outline"]
    assert len(fills) == 1 and fills[0][5] == (30, 40, 60, 255) and outlines[0][5] == (232, 190, 110, 255)
    texts = {c[1]: c for c in fake.calls if c[0] == "text"}
    assert texts["Quest Log"][2:8] == [left + 36, top - 30, (255, 255, 255, 255), 21.0, "Georgia", "left"]
    assert texts["The Lost Net"][4] == (150, 136, 118, 255), "done: the theme's dim colour"
    assert texts["Gulls"][4] == (232, 190, 110, 255) and texts["Gulls"][5] == 15.0, "chosen: the accent"
    gulls = next(line for line in log.drawn_lines if line[1] == "Gulls")
    assert gulls[2] == left + 36 and gulls[3] == top - 30 - 32 - 1.5 * 15
    row = fills[0]
    assert (row[3], row[4]) == (gulls[3] - gulls[5] - 2, gulls[3] + 2), "the selection box around the chosen title"
    assert gulls[4] == 0.7 * 15 * len("Gulls"), "measured in the theme's font and size"
    assert (15.0, "Georgia") in log._probes


@pytest.mark.fast
def test_a_game_that_reassigns_the_toast_constants_keeps_its_toasts_and_a_theme_still_wins(
        fake: _FakeArcade, monkeypatch: pytest.MonkeyPatch) -> None:
    """Before ui_theme a game set hud.TOAST_FONT / TOAST_FONT_SIZE / TOAST_TOP (Saltwake does): with no theme value
    for them, toasts and the HUD counter are measured and drawn in those, read when drawn, as before."""
    from engine.ui_overlays import hud as hud_module

    plain = _window()
    plain.engine_config.ui_theme = {}
    assert hud_module._toast_style(plain).font == "Consolas" and hud_module._toast_style(plain).top == 110.0
    monkeypatch.setattr(hud_module, "TOAST_FONT", "Georgia")
    assert hud_module._toast_style(plain).font == "Georgia", "the constants read when drawn, not when last cached"
    monkeypatch.setattr(hud_module, "TOAST_FONT_SIZE", 13.0)
    assert hud_module._toast_style(plain).font_size == 13.0
    monkeypatch.setattr(hud_module, "TOAST_TOP", 150.0)
    assert hud_module._toast_style(plain).top == 150.0
    assert hud_module._toast_style(plain) is hud_module._toast_style(plain), "nothing new made while nothing changed"
    text = "Objective updated: Find the net"

    def draw(raw: Any) -> tuple[Any, dict[str, Any]]:
        fake.calls.clear()
        window = _window(player=_player(0.0, 0.0), counter={})
        window.engine_config.ui_theme = raw
        hud = _hud(window, [(text, 1.0)])
        hud.update(0.1)
        hud.draw()
        return hud, {c[1]: c for c in fake.calls if c[0] == "text"}

    hud, texts = draw({})
    toast = hud.drawn["toast:0"]
    assert toast[4] == 600 - 150, "TOAST_TOP as the game set it"
    assert toast[3] - toast[1] == math.ceil(0.7 * 13 * len(text) + 2 * 12), "measured in Georgia at 13"
    assert texts[text][5:7] == [13.0, "Georgia"] and texts["120"][5:7] == [13.0, "Georgia"], "toast and counter"
    assert any(key[3:5] == ("Georgia", 13.0) for key in hud._toast_layouts), "laid out (and cached) in them"

    hud, texts = draw({"toast": {"font": "Arial", "font_size": 15, "top": 120}})
    toast = hud.drawn["toast:0"]
    assert toast[4] == 600 - 120 and toast[3] - toast[1] == math.ceil(0.6 * 15 * len(text) + 2 * 12), "the theme's"
    assert texts[text][5:7] == [15.0, "Arial"] and texts["120"][5:7] == [15.0, "Arial"]
    hud, texts = draw({"font": "Arial"})  # (the top level's font wins too; size and top still the game's)
    assert texts[text][5:7] == [13.0, "Arial"] and hud.drawn["toast:0"][4] == 600 - 150


# --- only game overlays use it ------------------------------------------------------------------------------------

@pytest.mark.fast
def test_only_game_overlays_use_the_game_theme_never_studio_or_editor_chrome() -> None:
    imports = re.compile(r"^\s*(from\s+\S*game_theme\s+import|from\s+\S+\s+import\s+.*\bgame_theme\b"
                         r"|import\s+\S*game_theme)", re.MULTILINE)
    importers = sorted(path.relative_to(REPO).as_posix() for path in python_files(REPO / "engine")
                       if "game_theme" in text(path) and imports.search(text(path)))
    assert importers == ["engine/game_parts/ui_dispatcher.py", "engine/ui_overlays/dialogue_box.py",
                         "engine/ui_overlays/hud.py", "engine/ui_overlays/minimap.py",
                         "engine/ui_overlays/pause_menu.py",
                         "engine/ui_overlays/room_name_card.py"], (
        "a new user of the game UI theme must be a game overlay (registered editor_chrome=False): add it here")
    readers = sorted(path.relative_to(REPO).as_posix() for path in python_files(REPO / "engine")
                     if re.search(r"\bui_theme\b", text(path)))
    assert not [p for p in readers if "studio" in p or "editor" in p], readers
    source = (REPO / "engine" / "ui_overlays" / "game_theme.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*from\s+(\.|engine\.ui_overlays\.)theme\s+import", source, re.MULTILINE), "the editor's theme is the editor's"


# --- checked before shipping -----------------------------------------------------------------------------------------

@pytest.mark.integration  # (files in a temporary folder)
def test_mesh_check_and_export_report_missing_theme_files(tmp_path: Path) -> None:
    from engine.tooling.check import ui_theme_problems
    from engine.tooling.export_bundle import _GameContent

    raw = {"fonts": ["assets/ui/Sea.ttf"], "frames": {"panel": PANEL, "gone": {"image": "assets/ui/gone.png",
                                                                                "slice": [1, 1, 1, 1]}},
           "toast": {"frame": "panel"}, "hud": {"bar_frame": "nope"}}
    from PIL import Image

    (tmp_path / "assets" / "ui").mkdir(parents=True)
    Image.new("RGBA", (12, 10)).save(tmp_path / "assets" / "ui" / "panel.png")
    problems = ui_theme_problems(SimpleNamespace(ui_theme=raw), tmp_path)
    assert len(problems) == 3 and "'assets/ui/Sea.ttf' is missing" in problems[0] and "gone.png" in problems[1]
    assert "ui_theme.hud.bar_frame names the frame 'nope'" in problems[2]
    content = _GameContent(tmp_path)
    content.ui_theme(raw)
    assert len(content.errors) == 3 and "missing from the project" in content.errors[0]
    assert [rel for rel, _ in content.files.values()] == ["assets/ui/panel.png"], "the theme's files are bundled"
    (tmp_path / "assets" / "ui" / "Sea.ttf").write_bytes(_TTF)
    Image.new("RGBA", (3, 3)).save(tmp_path / "assets" / "ui" / "gone.png")
    del raw["hud"]
    assert ui_theme_problems(SimpleNamespace(ui_theme=raw), tmp_path) == []
    assert ui_theme_problems(SimpleNamespace(), tmp_path) == []


_TTF = b"\x00\x01\x00\x00" + (1).to_bytes(2, "big") + bytes(6) + b"head" + bytes(4) + (28).to_bytes(4, "big") + bytes(4)


@pytest.mark.integration  # (files in a temporary folder)
def test_mesh_check_and_export_refuse_unreadable_or_outside_theme_files(tmp_path: Path) -> None:
    from engine.tooling.check import ui_theme_problems
    from engine.tooling.export_bundle import _GameContent

    project = tmp_path / "game"
    (project / "ui").mkdir(parents=True)
    (project / "ui" / "Sea.ttf").write_bytes(b"wOFF" + _TTF[4:])  # (a web font renamed .ttf)
    (project / "ui" / "Cut.otf").write_bytes(_TTF[:24] + (100).to_bytes(4, "big"))  # (cut short: a table runs off its end)
    (project / "ui" / "Ok.ttf").write_bytes(_TTF)
    (project / "ui" / "panel.png").write_bytes(b"png")
    (tmp_path / "out.png").write_bytes(b"png")
    raw = {"fonts": ["ui/Sea.ttf", "ui/Cut.otf", "ui/Ok.ttf", "C:/Windows/Fonts/arial.ttf"],
           "frames": {"panel": {"image": "ui/panel.png", "slice": [1, 1, 1, 1]},
                      "out": {"image": "../out.png", "slice": [1, 1, 1, 1]}}}
    problems = ui_theme_problems(SimpleNamespace(ui_theme=raw), project)
    expected = [
        "'ui/Sea.ttf' can't be used: it is not a whole TrueType or OpenType font",
        "'ui/Cut.otf' can't be used: it is not a whole TrueType or OpenType font",
        "'C:/Windows/Fonts/arial.ttf' is an absolute path; a game names its files relative to its folder",
        "'../out.png' is outside the project folder",
        "'ui/panel.png' can't be used: it can't be read (cannot identify image file"]
    assert [p.split(": ", 1)[1][:len(want)] for p, want in zip(problems, expected, strict=True)] == expected
    content = _GameContent(project)
    content.ui_theme(raw)
    assert len(content.errors) == 5, content.errors
    assert sum("can't be used" in e for e in content.errors) == 3
