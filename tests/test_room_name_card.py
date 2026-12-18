"""The room-name card (config ``room_name_card``, room ``settings.room_name_card``): its timing and settings
(engine.room_name_card), the overlay's start, clock, text and drawing (engine.ui_overlays.room_name_card), its theme
element and its room edit. The real room loads (``entered``, a save and load): tests/test_room_name_card_window.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
import engine.ui_overlays.room_name_card as overlay_module
from engine import project_ops, ui_theme
from engine.authoring_session import operations
from engine.project_ops import OpError, set_room_name_card
from engine.room_name_card import Card, CardError, first_visit, note_entry, resolve
from engine.scene_loader import environment_problems
from engine.schema_validation import SchemaValidationError, validate
from engine.text_draw import set_text_scale
from engine.ui_overlays.room_name_card import RoomNameCard
from engine.world_controller import WorldController
from tests.test_ui_theme_defaults_unchanged import _FakeArcade

pytestmark = [pytest.mark.fast]

MILL = "scenes/old_mill.json"


# --- the settings --------------------------------------------------------------------------------------------------

def test_the_card_fades_in_holds_and_fades_out() -> None:
    card = Card()
    assert [card.alpha(t) for t in (0.0, 0.2, 0.4, 1.0, 1.99, 2.3, 2.6, 5.0)] == pytest.approx(
        [0.0, 0.5, 1.0, 1.0, 1.0, 0.5, 0.0, 0.0])
    assert card.total == pytest.approx(2.6)
    assert Card(seconds_in=0.0, seconds_out=0.0).alpha(0.0) == 1.0


def test_the_rooms_setting_wins_over_the_config() -> None:
    assert resolve(False, {}) is None and resolve(None, {}) is None  # (off by default)
    assert resolve(True, {}) == Card()
    assert resolve({"hold": 3, "first_visit_only": True}, {}) == Card(hold=3.0, first_visit_only=True)
    assert resolve(True, {"room_name_card": False}) is None  # (a room turns it off)
    assert resolve(False, {"room_name_card": {"text": "Old Mill"}}) == Card(text="Old Mill")  # (or on)
    assert resolve({"hold": 3}, {"room_name_card": True}) == Card(hold=3.0)  # (the config's timing)
    assert resolve({"hold": 3}, {"room_name_card": {"seconds_in": 1}}) == Card(seconds_in=1.0, hold=3.0)
    for config, room in (({"text": "x"}, None), ({"hold": -1}, None), ("yes", None), (True, {"colour": 1}),
                         (True, {"text": 5}), (True, {"text": "x" * 81}), (True, {"first_visit_only": 1}), (True, 3)):
        with pytest.raises(CardError):
            resolve(config, {} if room is None else {"room_name_card": room})


def test_the_config_schema_takes_the_card_and_refuses_bad_values() -> None:
    for good in (True, False, {}, {"seconds_in": 0.4, "hold": 1.6, "seconds_out": 0.6, "first_visit_only": True}):
        validate({"room_name_card": good}, "config.schema.json", "config.json")
    for bad in ({"text": "Old Mill"}, {"hold": -1}, {"hold": "long"}, "yes"):
        with pytest.raises(SchemaValidationError):
            validate({"room_name_card": bad}, "config.schema.json", "config.json")


def test_the_room_name_theme_element_and_an_unknown_key_refused() -> None:
    assert ui_theme.resolve(None, "room_name") is ui_theme.DEFAULTS["room_name"]
    style = ui_theme.resolve({"room_name": {"top": 80, "font_size": 30, "fill": None}}, "room_name")
    assert (style.top, style.font_size, style.fill) == (80.0, 30.0, None)
    validate({"ui_theme": {"room_name": {"top": 80, "pad": [10, 4]}}}, "config.schema.json", "config.json")
    for bad in ({"bogus": 1}, {"keycap": True}, {"top": "high"}):
        with pytest.raises(SchemaValidationError):
            validate({"ui_theme": {"room_name": bad}}, "config.schema.json", "config.json")


class _State:
    def __init__(self) -> None:
        self.vars: dict[str, Any] = {}

    def get_var(self, name: str, default: Any = None) -> Any:
        return self.vars.get(name, default)

    def set_var(self, name: str, value: Any) -> None:
        self.vars[name] = value


def test_first_visit_is_noted_in_rooms_entered() -> None:
    state = _State()
    assert first_visit(state, MILL) and not first_visit(state, MILL)
    assert first_visit(state, "scenes/a.json") and state.vars == {"rooms_entered": ["scenes/a.json", MILL]}


# --- the overlay ---------------------------------------------------------------------------------------------------

def _window(config: Any = True, *, player: bool = True, world: Any = None) -> Any:
    hero = SimpleNamespace(mesh_name="Hero")
    controller = SimpleNamespace(_scene_index=None, room_entered=False, room_path="", scene_settings={},
                                 _loaded_scene_data={}, _find_player_sprite=lambda: hero if player else None)
    return SimpleNamespace(width=800, height=600, paused=False, engine_config=SimpleNamespace(room_name_card=config),
                           scene_controller=controller, game_state_controller=_State(), world_controller=world,
                           transition_fade_overlay=SimpleNamespace(is_active=False), event_bus=None, editor_controller=None,
                           main_menu_overlay=None, game_over=False, player_hud=None)


def _enter(window: Any, card: RoomNameCard, *, entered: bool = True, room: str = MILL, name: str = "Old Mill",
           settings: dict[str, Any] | None = None) -> None:
    """A room load as load_scene leaves it, then the overlay's first frame (its dt: the load's time)."""
    c = window.scene_controller
    c._scene_index, c.room_entered, c.room_path = object(), entered, room
    c.scene_settings, c._loaded_scene_data = settings or {}, {"name": name}
    c.room_first_visit = entered and note_entry(window, c)  # (as load_scene notes it)
    card.update(5.0)


def test_a_real_entry_shows_the_card_and_nothing_else_does() -> None:
    window = _window()
    card = RoomNameCard(window)
    _enter(window, card)
    assert (card.text, card.age) == ("Old Mill", 0.0)  # (the load's 5 s not counted)
    _enter(window, card, entered=False)  # a save load, a reload, a respawn where the player fell
    assert card.card is None
    assert not card.blocks_input


def test_no_card_without_a_player_while_editing_or_when_off() -> None:
    for window in (_window(player=False), _window(config=False)):
        card = RoomNameCard(window)
        _enter(window, card)
        assert card.card is None
    window = _window()
    window.editor_controller = SimpleNamespace(active=True)
    card = RoomNameCard(window)
    _enter(window, card)
    assert card.card is None
    window.editor_controller.active = False
    _enter(window, card)
    window.editor_controller.active = True  # (Studio back to editing mid-card)
    card.update(0.1)
    assert card.card is None


def test_the_clock_holds_while_paused_while_the_fade_runs_and_under_the_menu() -> None:
    window = _window()
    card = RoomNameCard(window)
    _enter(window, card)
    window.transition_fade_overlay.is_active = True  # (fading in: the card begins after)
    card.update(1.0)
    window.transition_fade_overlay.is_active, window.paused = False, True
    card.update(1.0)
    assert card.age == 0.0
    window.paused, window.main_menu_overlay = False, SimpleNamespace(visible=True)  # (the menu over the room)
    card.update(1.0)
    assert card.age == 0.0
    window.main_menu_overlay.visible = False
    card.update(0.5)
    assert card.age == 0.5
    card.update(2.2)
    assert card.card is None  # (once: gone after 2.6 s)


def test_the_text_room_text_then_world_label_then_name_translated(monkeypatch: pytest.MonkeyPatch) -> None:
    world = WorldController({"scenes": {"mill": {"path": MILL, "label": "The Mill"}}})
    window = _window(world=world)
    card = RoomNameCard(window)
    _enter(window, card, settings={"room_name_card": {"text": "Mill Pond"}})
    assert card.text == "Mill Pond"
    _enter(window, card)
    assert card.text == "The Mill"
    _enter(window, card, room="D:/games/demo/" + MILL)  # (a room loaded by its full path)
    assert card.text == "The Mill"
    _enter(window, card, room="scenes/cellar.json", name="Cellar")
    assert card.text == "Cellar"
    _enter(window, card, room="scenes/cellar.json", name="The Old\n  Cellar ")
    assert card.text == "The Old Cellar"  # (one line)
    _enter(window, card, room="scenes/cellar.json", name="")
    assert card.card is None  # (no text: no card)
    monkeypatch.setattr(overlay_module, "tr", lambda key: {"ROOM_MILL": "Old Mill"}.get(key, key))
    _enter(window, card, settings={"room_name_card": {"text": "ROOM_MILL"}})
    assert card.text == "Old Mill"


def test_the_room_overrides_the_config() -> None:
    window = _window(config=False)
    card = RoomNameCard(window)
    _enter(window, card, settings={"room_name_card": True})
    assert card.card == Card()
    window.engine_config.room_name_card = {"hold": 3}
    _enter(window, card, settings={"room_name_card": False})
    assert card.card is None
    _enter(window, card, settings={"room_name_card": {"colour": 1}})  # (a bad value: warned, no card)
    assert card.card is None


def test_first_visit_only_shows_once_per_game() -> None:
    window = _window({"first_visit_only": True})
    card = RoomNameCard(window)
    _enter(window, card)
    assert card.card is not None
    _enter(window, card, room="scenes/a.json")
    _enter(window, card)
    assert card.card is None
    window.game_state_controller = _State()  # New Game
    _enter(window, card)
    assert card.card is not None


def test_the_skin_hook_gets_the_text_and_alpha(monkeypatch: pytest.MonkeyPatch) -> None:
    drawn: list[tuple[str, float]] = []
    monkeypatch.setattr(RoomNameCard, "draw_card", lambda self, text, alpha: drawn.append((text, alpha)))
    window = _window()
    card = RoomNameCard(window)
    _enter(window, card)
    card.draw()  # (age 0: nothing to see yet)
    card.update(0.2)
    card.draw()
    card.update(0.8)
    card.draw()
    window.game_over = True
    card.draw()
    assert drawn == [("Old Mill", pytest.approx(0.5)), ("Old Mill", 1.0)]


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> _FakeArcade:
    arcade = _FakeArcade()
    set_text_scale(1.0)
    monkeypatch.setattr(optional_arcade, "arcade", arcade)
    monkeypatch.setattr(optional_arcade, "has_arcade", lambda: False)
    return arcade


def test_drawn_top_centre_measured_and_clear_of_the_huds_boxes(fake: _FakeArcade) -> None:
    window = _window()
    card = RoomNameCard(window)
    _enter(window, card)
    card.update(1.0)
    card.draw()
    left, bottom, right, top = card.drawn or (0, 0, 0, 0)
    width = round(0.6 * 22 * len("Old Mill")) + 2 * 28  # (the stand-in font's width, the default padding)
    assert ((left + right) / 2, right - left, top, top - bottom) == (400, width, 560, 33 + 2 * 10)
    texts = [c for c in fake.calls if c[0] == "text"]
    assert texts[-1][1:5] == ["Old Mill", 400, (top + bottom) / 2, (255, 255, 255, 255)]
    assert [c[0] for c in fake.calls[:2]] == ["fill", "outline"]
    window.player_hud = SimpleNamespace(drawn={"objective": ("Find the mill", 300.0, 500.0, 780.0, 580.0),
                                               "toast:0": ("Game saved", 20.0, 400.0, 200.0, 490.0)})
    card.draw()
    assert card.drawn is not None and card.drawn[3] == 500 - 6  # (under the objective; the toast is off to the left)


# --- the room edit -------------------------------------------------------------------------------------------------

def test_the_room_edit_sets_validates_and_is_described() -> None:
    room: dict[str, Any] = {"name": "Old Mill", "schema_version": 1, "version": 1, "entities": [],
                            "settings": {"room_name_card": {"hold": 3, "text": "Mill"}}}
    assert set_room_name_card(room, True, " Old Mill ")["settings"]["room_name_card"] == {"hold": 3, "text": "Old Mill"}
    assert set_room_name_card(room, True)["settings"]["room_name_card"] == {"hold": 3}  # (its timing kept)
    assert set_room_name_card({"entities": []}, True)["settings"]["room_name_card"] is True
    assert set_room_name_card(room, False)["settings"]["room_name_card"] is False
    assert "room_name_card" not in set_room_name_card(room)["settings"]  # (as the config says)
    assert room["settings"]["room_name_card"] == {"hold": 3, "text": "Mill"}  # (the room given is unchanged)
    for kwargs in ({"enabled": "yes"}, {"text": "Mill"}, {"enabled": False, "text": "Mill"},
                   {"enabled": True, "text": "x" * 81}, {"enabled": True, "text": 5}):
        with pytest.raises(OpError):
            set_room_name_card(room, **kwargs)
    assert environment_problems({"settings": {"room_name_card": {"colour": 1}}})
    assert environment_problems({"settings": {"room_name_card": {"text": "Old Mill"}}}) == []
    described = [op for op in operations()["operations"] if op["op"] == "set_room_name_card"]
    assert [p["name"] for p in described[0]["params"]] == ["room", "enabled", "text"]
    assert described[0]["scope"] == "room" and callable(project_ops.set_room_name_card)


def test_a_long_name_is_cut_with_an_ellipsis_to_fit_the_box(fake: _FakeArcade) -> None:
    window = _window()
    window.width = 300
    card = RoomNameCard(window)
    _enter(window, card, name="The Very Long Name Of An Old Mill By The River")
    card.update(1.0)
    card.draw()
    text = [c for c in fake.calls if c[0] == "text"][-1][1]
    left, _bottom, right, _top = card.drawn or (0, 0, 0, 0)
    assert text.endswith("\u2026") and text.startswith("The Very")
    assert right - left <= 300 - 40 and round(0.6 * 22 * len(text)) <= right - left - 2 * 28  # (the text in its box)


def test_a_long_name_is_measured_once_not_every_frame(fake: _FakeArcade, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.ui_overlays import game_theme

    calls: list[str] = []
    measure = game_theme.measure
    monkeypatch.setattr(game_theme, "measure", lambda *a: calls.append(a[1]) or measure(*a))
    window = _window()
    window.width = 320
    card = RoomNameCard(window)
    _enter(window, card, name="An Old Mill " * 7)  # (about 80 characters)
    card.update(1.0)
    card.draw()
    first = len(calls)
    assert 2 <= first <= 10  # (the whole name, then halving: about log2(80) cuts, then the cut once more)
    for _ in range(5):
        card.draw()
    assert len(calls) == first  # (later frames: none)
    window.width = 400  # (a resized window: measured again, once)
    card.draw()
    assert first < len(calls) <= 2 * first
