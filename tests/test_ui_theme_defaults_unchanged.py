"""UI theming (#806): with no ``ui_theme`` every themed game overlay draws exactly as before theming existed.

The draw calls each wired element makes into arcade (rectangles, outlines, texts, textures) are recorded through a
stand-in arcade and compared with tests/fixtures/ui_theme_default_calls.json, recorded from the untouched code at
bc9a6856 (the commit theming was built on). Re-record only for an intended change of the unthemed look:
``MESH_RECORD_UI_THEME_DEFAULTS=1 pytest tests/test_ui_theme_defaults_unchanged.py``."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

import engine.optional_arcade as optional_arcade
from engine.session_state import SessionState, ShownOnce
from engine.text_draw import TextCache, set_text_scale

pytestmark = [pytest.mark.fast]

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ui_theme_default_calls.json"

_COLORS = {
    "WHITE": (255, 255, 255, 255), "BLACK": (0, 0, 0, 255), "RED": (255, 0, 0, 255), "YELLOW": (255, 255, 0, 255),
    "GRAY": (128, 128, 128, 255), "LIGHT_GRAY": (211, 211, 211, 255), "SKY_BLUE": (135, 206, 235, 255),
    "LIME_GREEN": (50, 205, 50, 255), "DARK_GRAY": (169, 169, 169, 255),
}


def _plain(value: Any) -> Any:
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


class _FakeArcade:
    """Just enough of arcade for the HUD overlays, recording every drawing call in order."""

    def __init__(self) -> None:
        self.calls: list[Any] = []
        self.color = SimpleNamespace(**_COLORS)
        self.key = SimpleNamespace(ESCAPE=1, Q=2, J=3, UP=4, W=5, DOWN=6, S=7)
        self.MOUSE_BUTTON_LEFT = 1
        calls = self.calls

        class Text:
            def __init__(self, text: str = "", x: float = 0, y: float = 0, color: Any = _COLORS["WHITE"],
                         font_size: float = 12, width: int | None = None, align: str = "left",
                         font_name: Any = ("calibri", "arial"), bold: Any = False, italic: bool = False,
                         anchor_x: str = "left", anchor_y: str = "baseline", multiline: bool = False,
                         rotation: float = 0, **_kw: Any) -> None:
                self.text, self.x, self.y, self.color, self.font_size = text, x, y, color, font_size
                self.width, self.font_name, self.bold, self.anchor_x, self.anchor_y = width, font_name, bold, anchor_x, anchor_y
                self.multiline = multiline

            @property
            def content_width(self) -> float:  # (a theme's "Georgia" is wider, so measuring in it shows)
                per_char = 0.7 if self.font_name == "Georgia" else 0.6
                return per_char * float(self.font_size) * max(len(line) for line in str(self.text).split("\n"))

            @property
            def content_height(self) -> float:
                return 1.5 * float(self.font_size) * (str(self.text).count("\n") + 1)

            def draw(self) -> None:
                calls.append(["text", self.text, self.x, self.y, self.color, self.font_size, self.font_name,
                              self.anchor_x, self.anchor_y, self.multiline, self.width, self.bold])

        self.Text = Text

    def draw_text(self, text: str, x: float, y: float, color: Any, font_size: float, **kw: Any) -> None:
        self.calls.append(["draw_text", text, x, y, color, font_size, kw.get("font_name"), kw.get("anchor_x"),
                           kw.get("anchor_y")])

    def draw_lrbt_rectangle_filled(self, left: float, right: float, bottom: float, top: float, color: Any) -> None:
        self.calls.append(["fill", left, right, bottom, top, color])

    def draw_lrbt_rectangle_outline(self, left: float, right: float, bottom: float, top: float, color: Any,
                                    border_width: float = 1) -> None:
        self.calls.append(["outline", left, right, bottom, top, color, border_width])

    def XYWH(self, x: float, y: float, w: float, h: float) -> tuple[float, float, float, float]:
        return (x, y, w, h)

    def draw_texture_rect(self, texture: Any, rect: Any, **kw: Any) -> None:
        self.calls.append(["texture", str(texture), rect, kw.get("alpha"), kw.get("pixelated", False)])


class _Toasts:
    def __init__(self, entries: list[tuple[str, float]]) -> None:
        self.entries = entries

    def get_active_entries(self) -> list[tuple[str, float]]:
        return list(self.entries)

    def tick(self, _dt: float) -> None:
        return

    def push_toast(self, *_a: Any, **_k: Any) -> None:
        return


def _player(hp: float = 7.0, max_hp: float = 10.0) -> Any:
    health = SimpleNamespace(hp=hp, max_hp=max_hp, _dead=False)
    return SimpleNamespace(mesh_behaviours_runtime=[health], mesh_name="player")


def _window(*, width: int = 800, height: int = 600, player: Any = None, counter: Any = None, gold: list[float] | None = None,
            quests: list[dict[str, Any]] | None = None, icon: bool = False) -> Any:
    gold = gold if gold is not None else [120.0]
    return SimpleNamespace(
        width=width, height=height,
        engine_config=SimpleNamespace(hud_counter=counter, hud_show_objective=True, hud_show_xp_bar=True),
        scene_controller=SimpleNamespace(_find_player_sprite=lambda: player),
        quest_manager=SimpleNamespace(list_active_quests=lambda: list(quests or [])),
        game_state_controller=SimpleNamespace(get_player_stats=lambda: {"xp": 30, "xp_to_next": 70, "level": 2}),
        get_counter=lambda _name, _default=0.0: gold[0],
        text_cache=TextCache(),
        ui_controller=SimpleNamespace(is_quest_log_visible=lambda: False, quest_log=None),
        assets=SimpleNamespace(get_texture=lambda path: f"<texture {path}>") if icon else None,
        session_state=SessionState(shown=ShownOnce(quest_log_hint=True)),
        monster_battle_mode_active=False,
    )


QUEST = {"id": "q1", "status": "active", "title": "The Lost Net", "stage_title": "Find the net",
         "stage_text": "Old Bram left it somewhere on the shore, past the drying racks."}
HINT = "Q: Quest Log  Tab: Inventory  I: Inspector  C: Character  H: Help"


def _hud(window: Any, toasts: list[tuple[str, float]]) -> Any:
    from engine.ui_overlays.hud import PlayerHUD

    hud = PlayerHUD(window)
    hud._toast_manager = _Toasts(toasts)
    return hud


def scenario_toasts() -> Any:
    hud = _hud(_window(), [("Game saved", 1.0), (HINT, 0.5), ("", 1.0), ("Gone", 0.0)])
    hud.draw()
    return hud.drawn


def scenario_stats_objective_counter() -> Any:
    hud = _hud(_window(player=_player(), counter={}, quests=[QUEST]), [("Objective updated: Find the net", 1.0)])
    hud.update(0.1)
    hud.draw()
    return hud.drawn


def scenario_no_health_counter_icon_fading() -> Any:
    gold = [10.0]
    window = _window(player=_player(0.0, 0.0), counter={"icon": "assets/ui/coin.png", "show": "on_change"}, gold=gold,
                     icon=True)
    hud = _hud(window, [])
    hud.update(0.1)
    gold[0] = 35.0
    hud.update(0.1)
    hud.update(2.15)  # (past the 2 s it shows: half faded)
    hud.draw()
    return hud.drawn


def scenario_small_window_long_objective() -> Any:
    long_quest = dict(QUEST, stage_text="word " * 80)
    hud = _hud(_window(width=420, height=300, player=_player(10.0, 10.0), counter={}, quests=[long_quest]),
               [(HINT, 1.0)])
    hud.update(0.1)
    hud.draw()
    return hud.drawn


def _prompt(text: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    import engine.interaction as interaction
    from engine.ui_overlays.hud import InteractPromptOverlay

    monkeypatch.setattr(interaction, "get_interact_prompt", lambda _w, _p=None: text)
    InteractPromptOverlay(_window()).draw()
    return None


def scenario_prompt_short(monkeypatch: pytest.MonkeyPatch) -> Any:
    return _prompt("E: Interact", monkeypatch)


def scenario_prompt_long(monkeypatch: pytest.MonkeyPatch) -> Any:
    return _prompt("E: Interact: The Very Long Name Of An Old Fishing Chest", monkeypatch)


def scenario_objective_tracker() -> Any:
    from engine.ui_overlays.hud import ObjectiveTrackerOverlay

    ObjectiveTrackerOverlay(_window(), provider=lambda _w: ["Objective: Find the cellar", "Optional: Pull the lever"]).draw()
    return None


def _quest_log(entries: list[Any], monkeypatch: pytest.MonkeyPatch, selected: int = 0) -> Any:
    import engine.quest_ui as quest_ui
    from engine.ui_overlays.hud import QuestLog

    monkeypatch.setattr(quest_ui, "get_active_quests", lambda _w: list(entries))
    log = QuestLog(_window(width=1000, height=700))
    log.set_visible(True)
    log._selection_index = selected
    log.draw()
    return {"panel": log.drawn_panel, "lines": log.drawn_lines}


def _summary(quest_id: str, title: str, objective: str, done: bool = False) -> Any:
    return SimpleNamespace(quest_id=quest_id, title=title, current_objective=objective, is_complete=done)


def scenario_quest_log_entries(monkeypatch: pytest.MonkeyPatch) -> Any:
    entries = [_summary("a", "The Lost Net", "Find the net on the shore", done=True),
               _summary("b", "A Rather Long Quest Title That Has To Wrap Over Lines", "Speak to Old Bram " * 6),
               _summary("c", "Gulls", "Shoo the gulls")]
    return _quest_log(entries, monkeypatch, selected=1)


def scenario_quest_log_empty(monkeypatch: pytest.MonkeyPatch) -> Any:
    return _quest_log([], monkeypatch)


def _dialogue(entries: list[dict[str, Any]], *, width: int = 800, height: int = 600, choice: int = 0) -> Any:
    from engine.ui_overlays.dialogue_box import DialogueBox

    box = DialogueBox(_window(width=width, height=height))
    box.play(entries, owner="npc")
    for _ in range(choice):
        box.move_choice_cursor(1)
    box.draw()
    layout = box._current_layout()
    return [layout.left, layout.top, layout.body_page_count, layout.choice_y_start]


def scenario_dialogue_plain() -> Any:
    return _dialogue([{"text": "The tide is out."}])


def scenario_dialogue_speaker_long() -> Any:
    return _dialogue([{"speaker": "Old Bram", "text": "Listen. " + "The gulls know where the net went. " * 30}],
                     width=640, height=480)


def scenario_dialogue_choices() -> Any:
    choices = ["Ask about the net", {"text": "Pay 5 gold", "disabled": True}, "Leave " + "very slowly " * 12]
    return _dialogue([{"speaker": "Mira", "text": "What will it be?", "choices": choices}], choice=1)


def _pause(state: str, *, slots: list[str] | None = None, index: int = 0) -> Any:
    from engine.ui_overlays.pause_menu import PauseMenu

    window = _window(width=1024, height=640)
    window.save_manager = SimpleNamespace(list_saves=lambda: list(slots or []), older_saves=lambda: {})
    menu = PauseMenu(window)
    menu.toggle()
    if state != "main":
        menu._activate_action(f"pause.main.{state}")
    for _ in range(index):
        menu._move_selection(1)
    menu.draw()
    return [[t.action_id, [t.rect.x, t.rect.y, t.rect.width, t.rect.height]] for t in menu.layout_current_state().hit_targets]


def scenario_pause_main() -> Any:
    return _pause("main", index=2)


def scenario_pause_settings() -> Any:
    return _pause("settings", index=3)


def scenario_pause_save() -> Any:
    return _pause("save", slots=["quicksave", "save_20261204_101500"], index=1)


def scenario_pause_load_empty() -> Any:
    return _pause("load")


SCENARIOS: dict[str, Callable[..., Any]] = {name[len("scenario_"):]: fn for name, fn in sorted(globals().items())
                                            if name.startswith("scenario_")}


def _record(name: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = _FakeArcade()
    set_text_scale(1.0)
    with monkeypatch.context() as patch:
        patch.setattr(optional_arcade, "arcade", fake)
        fn = SCENARIOS[name]
        result = fn(patch) if fn.__code__.co_argcount else fn()
    return json.loads(json.dumps(_plain({"calls": fake.calls, "result": result})))


def test_every_scenario_is_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    if os.environ.get("MESH_RECORD_UI_THEME_DEFAULTS") == "1":
        kept = json.loads(FIXTURE.read_text(encoding="utf-8")) if os.environ.get("MESH_RECORD_ONLY_NEW") == "1" else {}
        FIXTURE.write_text(json.dumps({name: kept.get(name) or _record(name, monkeypatch) for name in SCENARIOS},
                                      indent=1) + "\n", encoding="utf-8")
    assert sorted(json.loads(FIXTURE.read_text(encoding="utf-8"))) == sorted(SCENARIOS)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_unthemed_drawing_is_unchanged(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    expected = json.loads(FIXTURE.read_text(encoding="utf-8"))[name]
    assert expected["calls"], "the scenario draws something"
    assert _record(name, monkeypatch) == expected
