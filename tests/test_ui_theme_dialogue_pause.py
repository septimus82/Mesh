"""UI theming (#806) of the dialogue box and the pause menu: config ``ui_theme.dialogue`` and ``ui_theme.pause_menu``.

Drawn through the stand-in arcade of tests/test_ui_theme_defaults_unchanged.py (which also proves both draw as before
with no theme); a real hidden window draws them in tests/test_ui_theme_real_window.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from engine import ui_theme
from engine.text_draw import set_text_scale
from engine.ui_overlays import game_theme
from engine.ui_theme import DEFAULTS, resolve
from tests.test_ui_theme import PANEL, _Texture, _texture_draws, _themed
from tests.test_ui_theme_defaults_unchanged import _FakeArcade, _window

pytestmark = [pytest.mark.fast]

THIN = {"image": "assets/ui/thin.png", "slice": [3, 3, 3, 3]}
COLOURS = {"font": "Georgia", "text": [250, 244, 226], "text_dim": [150, 136, 118], "accent": [232, 190, 110]}
CHOICES = ["Ask about the net", {"text": "Pay 5 gold", "disabled": True}, "Leave"]


@pytest.fixture(name="fake")
def _fake(monkeypatch: pytest.MonkeyPatch) -> _FakeArcade:
    arcade = _FakeArcade()
    arcade.Texture = _Texture  # type: ignore[attr-defined]
    set_text_scale(1.0)
    monkeypatch.setattr(optional_arcade, "arcade", arcade)
    monkeypatch.setattr(optional_arcade, "has_arcade", lambda: False)  # (no fonts to register here)
    return arcade


@pytest.fixture(name="warnings")
def _warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    for module in (ui_theme, game_theme):
        monkeypatch.setattr(module, "_warned", set())
        monkeypatch.setattr(module, "logger", SimpleNamespace(warning=lambda fmt, msg: seen.append(msg)))
    return seen


def _texts(fake: _FakeArcade) -> dict[str, Any]:
    return {c[1]: c for c in fake.calls if c[0] == "text"}


# --- reading it -------------------------------------------------------------------------------------------------------

def test_the_defaults_are_todays_dialogue_and_pause_menu(warnings: list[str]) -> None:
    dialogue, pause = DEFAULTS["dialogue"], DEFAULTS["pause_menu"]
    assert (dialogue.fill, dialogue.outline, dialogue.outline_width, dialogue.pad) == (
        (10, 12, 20, 220), (135, 206, 235, 255), 2.0, (24.0, 24.0))
    assert (dialogue.font_size, dialogue.speaker_font_size, dialogue.choice_font_size) == (14.0, 16.0, 13.0)
    assert (dialogue.accent, dialogue.text_dim, dialogue.disabled, dialogue.selected_fill) == (
        (135, 206, 235, 255), (211, 211, 211, 255), (169, 169, 169, 255), (80, 120, 200, 120))
    assert (pause.fill, pause.backdrop, pause.selected_fill, pause.row_fill, pause.outline) == (
        (0, 0, 0, 170), (0, 0, 0, 150), (255, 255, 255, 34), (255, 255, 255, 10), None)
    assert (pause.text, pause.text_dim, pause.accent) == ((255, 255, 255, 255), (170, 170, 170, 255), (255, 255, 0, 255))
    raw = {"frames": {"thin": THIN}, "dialogue": {"speaker": [1, 2, 3], "speaker_frame": "thin", "disabled": "grey",
                                                  "choice_font_size": 0},
           "pause_menu": {"backdrop": None, "row_fill": [9, 9, 9], "slider_knob": None, "selected_outline": [1, 1, 1]}}
    dialogue, pause = resolve(raw, "dialogue"), resolve(raw, "pause_menu")
    assert dialogue.speaker == (1, 2, 3, 255) and dialogue.speaker_frame is not None
    assert dialogue.disabled == DEFAULTS["dialogue"].disabled and dialogue.choice_font_size == 13.0, "bad: the default"
    assert pause.backdrop is None and pause.row_fill == (9, 9, 9, 255) and pause.selected_outline == (1, 1, 1, 255)
    assert pause.slider_knob == DEFAULTS["pause_menu"].slider_knob, "a knob must have a colour"
    assert len(warnings) == 3, warnings
    assert ui_theme.unknown_frames({"dialogue": {"speaker_frame": "plaque"}}) == [
        "ui_theme.dialogue.speaker_frame names the frame 'plaque', which ui_theme.frames hasn't"]


# --- the dialogue box -------------------------------------------------------------------------------------------------

def _dialogue(raw: dict[str, Any], entries: list[dict[str, Any]], *, choice: int = 0) -> Any:
    from engine.ui_overlays.dialogue_box import DialogueBox

    box = DialogueBox(_themed(raw))
    box.play(entries, owner="npc")
    for _ in range(choice):
        box.move_choice_cursor(1)
    return box


def test_a_themed_dialogue_box_draws_its_frame_plaque_fonts_colours_and_padding(fake: _FakeArcade) -> None:
    raw = {**COLOURS, "frames": {"panel": PANEL, "thin": THIN},
           "dialogue": {"frame": "panel", "pad": [30, 20], "font_size": 15, "speaker": [240, 200, 120],
                        "speaker_font_size": 18, "speaker_frame": "thin", "choice_font_size": 14,
                        "selected_fill": [30, 40, 60], "disabled": [90, 90, 90]}}
    box = _dialogue(raw, [{"speaker": "Mira", "text": "What will it be?", "choices": CHOICES}], choice=1)
    box.draw()
    layout = box._current_layout()
    assert (layout.pad_x, layout.inner_width, layout.speaker_y) == (30.0, 752 - 60, layout.top - 10)
    assert layout.choice_line_height == 20 * 14 / 13 and layout.body_y == layout.top - 20 - 22 * 18 / 16
    assert not [c for c in fake.calls if c[0] == "outline"], "the frame, not the plain box"
    panel, plaque = _texture_draws(fake)
    assert panel[2][2:] == game_theme.snap(layout.left, layout.bottom, layout.right, layout.top)[2:]
    texts = _texts(fake)
    name = texts["Mira"]
    assert name[2:8] == [54.0, layout.speaker_y, (240, 200, 120, 255), 18.0, "Georgia", "left"]
    width, height = 0.7 * 18 * len("Mira"), 1.5 * 18  # (measured in the theme's font)
    assert plaque[2][2:] == game_theme.snap(54 - 15, layout.speaker_y - height - 5, 54 + width + 15,
                                            layout.speaker_y + 5)[2:], "a plaque around the name"
    assert fake.calls.index(plaque) < fake.calls.index(name), "under the name"
    body = texts["What will it be?"]
    assert body[2:7] == [54.0, layout.body_y, (250, 244, 226, 255), 15.0, "Georgia"] and body[10] == 692
    rows = [texts["· Ask about the net"], texts["· Pay 5 gold"], texts["➤ Leave"]]
    assert [r[4] for r in rows] == [(150, 136, 118, 255), (90, 90, 90, 255), (232, 190, 110, 255)]
    assert {(r[5], r[6]) for r in rows} == {(14.0, "Georgia")} and rows[0][2] == 58.0
    row = 20 * 14 / 13
    assert [r[3] for r in rows] == [layout.choice_y_start + 2 * row, layout.choice_y_start + row, layout.choice_y_start]
    fills = [c for c in fake.calls if c[0] == "fill"]
    assert fills == [["fill", 58.0, 58.0 + 692 - 8, layout.choice_y_start, layout.choice_y_start + row,
                      (30, 40, 60, 255)]], "only the chosen row's box"


def test_a_themed_font_size_wraps_and_pages_the_text_and_a_new_theme_wraps_it_again(fake: _FakeArcade) -> None:
    from engine.ui_overlays.dialogue_box import wrap_dialogue_body

    text = "The gulls know where the net went, and they will not say. " * 12
    box = _dialogue({"dialogue": {"font_size": 22}}, [{"text": text}])
    inner = 752 - 48
    assert box._wrapped_body_lines == wrap_dialogue_body(text, inner, font_size=22)
    big = box._current_layout()
    assert big.inner_columns == int(inner / (22 * 0.58)) and big.body_page_count > 1
    assert len(big.visible_body_lines) == int((252 - 2 * 24 - 8) // (18 * 22 / 14)), "lines as tall as their size"
    box.window.engine_config = SimpleNamespace(ui_theme={"dialogue": {"font_size": 11}})
    small = box._current_layout()  # (a hot reload's theme: only the size changed)
    assert box._wrapped_body_lines == wrap_dialogue_body(text, inner, font_size=11)
    assert small.body_page_count < big.body_page_count and small.visible_body_lines != big.visible_body_lines


def test_without_a_theme_the_boxs_texts_are_left_as_a_game_set_them(fake: _FakeArcade) -> None:
    from engine.ui_overlays.dialogue_box import DialogueBox

    box = DialogueBox(_window())
    box.play([{"speaker": "Mira", "text": "Hello."}], owner="npc")
    box._speaker_text.font_name, box._body_text.font_size = "Georgia", 17
    box.draw()
    assert (box._speaker_text.font_name, box._body_text.font_size) == ("Georgia", 17)


def test_a_game_that_draws_the_box_itself_still_gets_its_layout(fake: _FakeArcade, monkeypatch: pytest.MonkeyPatch) -> None:
    """Saltwake replaces DialogueBox.draw and reads the box's layout, speaker Text and choices: they stay."""
    from engine.ui_overlays.dialogue_box import DialogueBox

    seen: list[Any] = []

    def draw(box: Any) -> None:
        lay = box._current_layout()
        seen.append((box._visible, box._speaker_text.text, [c["text"] for c in box._choices], box._choice_index,
                     lay.left, lay.box_width, lay.top, lay.body_y, lay.inner_width, lay.visible_body_lines,
                     lay.choice_y_start))

    monkeypatch.setattr(DialogueBox, "draw", draw)
    box = _dialogue({"frames": {"panel": PANEL}, "dialogue": {"frame": "panel", "pad": [30, 20]}},
                    [{"speaker": "Mira", "text": "Hello.", "choices": CHOICES}])
    box.draw()
    assert seen and seen[0][:4] == (True, "Mira", [c if isinstance(c, str) else c["text"] for c in CHOICES], 0)
    assert seen[0][8] == 752 - 60, "laid out with the theme's padding"
    assert not fake.calls, "the game's draw, not the engine's"


# --- the pause menu ---------------------------------------------------------------------------------------------------

def _pause(raw: dict[str, Any] | None, state: str = "main") -> Any:
    from engine.ui_overlays.pause_menu import PauseMenu

    window = _themed(raw, width=1024, height=640) if raw is not None else _window(width=1024, height=640)
    window.save_manager = SimpleNamespace(list_saves=lambda: ["quicksave"], older_saves=lambda: {})
    menu = PauseMenu(window)
    menu.toggle()
    if state != "main":
        menu._activate_action(f"pause.main.{state}")
    return menu


PAUSE = {**COLOURS, "frames": {"panel": PANEL},
         "pause_menu": {"frame": "panel", "pad": [30, 24], "font_size": 24, "backdrop": [5, 5, 10, 200],
                        "selected_fill": [30, 40, 60], "selected_outline": [232, 190, 110], "slider_fill": [200, 150, 60],
                        "row_fill": None}}


def test_a_themed_pause_menu_draws_its_frame_backdrop_chosen_row_fonts_and_colours(fake: _FakeArcade) -> None:
    menu = _pause(PAUSE)
    menu.draw()
    panel = menu._panel_bounds()
    assert fake.calls[0] == ["fill", 0.0, 1024.0, 0.0, 640.0, (5, 5, 10, 200)], "the backdrop"
    frame = _texture_draws(fake)[0]
    assert frame[2][2:] == game_theme.snap(panel.left, panel.bottom, panel.right, panel.top)[2:]
    texts = _texts(fake)
    assert texts["PAUSED"][4:7] == [(250, 244, 226, 255), 30 * 24 / 20, "Georgia"], "the title scaled with the buttons"
    assert texts["Resume"][4:7] == [(232, 190, 110, 255), 24.0, "Georgia"], "chosen: the accent"
    assert texts["Settings"][4] == (150, 136, 118, 255), "the others: text_dim"
    resume = menu.layout_current_state().hit_targets[0].rect
    assert resume.left == panel.left + 30 and resume.top == panel.top - 24 - 48 - 8, "the theme's padding"
    box = ["fill", resume.left, resume.right, resume.bottom, resume.top, (30, 40, 60, 255)]
    assert box in fake.calls
    assert ["outline", resume.left, resume.right, resume.bottom, resume.top, (232, 190, 110, 255), 2.0] in fake.calls

    fake.calls.clear()
    menu._activate_action("pause.main.settings")
    menu.draw()
    fills = [c[5] for c in fake.calls if c[0] == "fill"]
    assert DEFAULTS["pause_menu"].slider_fill not in fills and (200, 150, 60, 255) in fills, "the sliders' fill"
    assert DEFAULTS["pause_menu"].slider_track in fills, "the tracks as ever"

    fake.calls.clear()
    menu._activate_action("pause.settings.back")
    menu._activate_action("pause.main.save")
    menu.draw()
    rows = [c for c in fake.calls if c[0] == "fill" and c[5] in ((30, 40, 60, 255), (255, 255, 255, 10))]
    assert [r[5] for r in rows] == [(30, 40, 60, 255)], "row_fill null: only the chosen save row has a box"


def test_a_new_theme_lays_the_pause_menu_out_again(fake: _FakeArcade) -> None:
    menu = _pause(PAUSE)
    panel = menu._panel_bounds()
    assert menu.layout_current_state().hit_targets[0].rect.left == panel.left + 30
    menu.window.engine_config = SimpleNamespace()  # (a hot reload: no theme)
    assert menu.layout_current_state().hit_targets[0].rect.left == panel.left + 16


def test_a_game_that_draws_the_menu_itself_gets_the_same_instructions(fake: _FakeArcade,
                                                                       monkeypatch: pytest.MonkeyPatch) -> None:
    """Saltwake replaces PauseMenu._draw_widget_instructions: a theme without its own padding hands it what it always got."""
    from engine.ui_overlays.pause_menu import PauseMenu

    got: list[list[Any]] = []
    monkeypatch.setattr(PauseMenu, "_draw_widget_instructions", lambda _menu, items: got.append(items))
    for raw in (None, {**COLOURS, "frames": {"panel": PANEL}, "pause_menu": {"frame": "panel", "font_size": 24}}):
        for state in ("main", "settings", "save"):
            _pause(raw, state).draw()
    plain, themed = got[:3], got[3:]
    assert [[(i.kind, i.payload) for i in page] for page in themed] == [[(i.kind, i.payload) for i in page] for page in plain]
    assert all(c[0] == "fill" and c[5] in ((0, 0, 0, 150),) for c in fake.calls), "only each page's backdrop"

def test_a_huge_pad_still_leaves_the_pause_menu_room_inside(fake: _FakeArcade) -> None:
    menu = _pause({"pause_menu": {"pad": [900, 900]}})
    panel, button = menu._panel_bounds(), menu.layout_current_state().hit_targets[0].rect
    assert button.left == panel.left + (panel.width - 80) / 2 and button.width > 0


def test_big_choices_or_pad_grow_the_box_instead_of_covering_the_text() -> None:
    from engine.ui_overlays.dialogue_box import BODY_LINE_HEIGHT, compute_dialogue_layout

    layout = compute_dialogue_layout(window_width=1280, window_height=720, speaker="Mother", wrapped_lines=["Hello"] * 9,
                                     body_page=0, choice_labels=["a", "b", "c", "d"], choice_font_size=40)
    top_choice = layout.choice_y_start + 4 * layout.choice_line_height
    assert top_choice <= layout.body_y - BODY_LINE_HEIGHT, "a body line clear of the choices"
    assert layout.top <= 720 - 24
    wide = compute_dialogue_layout(window_width=800, window_height=600, speaker="", wrapped_lines=["Hi"], body_page=0,
                                   choice_labels=[], pad=(400, 24))
    assert wide.inner_width == 40 and wide.pad_x == (wide.box_width - 40) / 2
