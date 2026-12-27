"""Dialogue require_flags/forbid_flags, and auto_start waiting its turn (the Ezekiel cemetery test)."""

from types import SimpleNamespace

import pytest

import engine.optional_arcade as optional_arcade
from engine.behaviours.dialogue import Dialogue
from engine.events import MeshEvent
from tests.test_dialogue_interaction import DummyEntity, DummyWindow, StubDialogueBox

pytestmark = pytest.mark.fast


class FlagWindow(DummyWindow):
    def __init__(self) -> None:
        super().__init__()
        self.flags: dict[str, bool] = {}

    def get_flag(self, name: str) -> bool:
        return self.flags.get(name, False)


def _frame(window: FlagWindow, *behaviours: Dialogue) -> None:
    window.input.update(0.016)
    for behaviour in behaviours:
        behaviour.update(0.016)


def test_require_and_forbid_flags_gate_talking() -> None:
    window = FlagWindow()
    grave = Dialogue(DummyEntity("Grave", ["The grave lies open."]), window, require_flags=["dug"], forbid_flags=["filled"])
    player = DummyEntity("Player", [])

    assert not grave.can_interact_with(player)
    window.flags["dug"] = True
    assert grave.can_interact_with(player)
    window.flags["filled"] = True
    assert not grave.can_interact_with(player)


def test_auto_start_waits_for_its_flags() -> None:
    window = FlagWindow()
    keeper = Dialogue(DummyEntity("Keeper", ["Who's there?"]), window, auto_start=True, require_flags=["third_grave"])

    _frame(window, keeper)
    assert not window.dialogue_box.is_active()

    window.flags["third_grave"] = True
    _frame(window, keeper)
    assert window.dialogue_box.get_current_entry()["text"] == "Who's there?"


def test_auto_start_does_not_cut_off_another_speaker_or_eat_their_closing_press() -> None:
    window = FlagWindow()
    grave = Dialogue(DummyEntity("Grave", ["The coffin is empty."]), window)
    keeper = Dialogue(DummyEntity("Keeper", ["Who's there?", "Grave robber!"]), window, auto_start=True, require_flags=["third_grave"])

    grave.on_interact(window, DummyEntity("Player", []))
    window.flags["third_grave"] = True  # set by the line the player is reading
    _frame(window, grave, keeper)
    assert window.dialogue_box.get_current_entry()["text"] == "The coffin is empty."

    window.input.press(optional_arcade.arcade.key.E)  # closes the grave's box; the keeper opens in the same frame
    _frame(window, grave, keeper)
    window.input.release(optional_arcade.arcade.key.E)
    _frame(window, grave, keeper)
    assert window.dialogue_box.get_current_entry()["text"] == "Who's there?"


def test_start_rules_pick_the_opening_line_from_flags() -> None:
    window = FlagWindow()
    grave = DummyEntity("Grave", [])
    grave.mesh_entity_data = {}
    dialogue = {"start": "bare", "nodes": {
        "bare": {"text": "I cannot dig with my bare hands."},
        "dig": {"text": "Start digging?"},
        "open": {"text": "The grave is already open."}},
        "starts": [{"node": "open", "require_flags": ["dug"]}, {"node": "dig", "require_flags": ["has_shovel"]}]}
    behaviour = Dialogue(grave, window, dialogue=dialogue, once=False)
    player = DummyEntity("Player", [])

    def opening() -> str:
        behaviour.on_interact(window, player)
        text = window.dialogue_box.get_current_entry()["text"]
        window.dialogue_box.clear()
        _frame(window, behaviour)
        return text

    assert opening() == "I cannot dig with my bare hands."
    window.flags["has_shovel"] = True
    assert opening() == "Start digging?"
    window.flags["dug"] = True
    assert opening() == "The grave is already open."  # first matching rule wins


# --- a talk that opened by itself and was cut off by another speaker opens again (#801, owner decision 2026-12-26) ---


class _Box(StubDialogueBox):
    @property
    def owner(self) -> str | None:  # (as the real box has it)
        return self._owner

    def submit_choice(self, *, owner: str) -> dict:
        return dict(self._current_entry["choices"][0])


class TalkWindow(FlagWindow):
    """Its signals reach the talks in the next frame, as the game's do."""

    def __init__(self) -> None:
        super().__init__()
        self.dialogue_box = _Box()
        self.sent: list[tuple[str, dict]] = []

    def set_flag(self, name: str, value: bool) -> None:
        self.flags[name] = value

    def emit_signal(self, name: str, **payload) -> None:
        self.sent.append((name, payload))

    def said(self) -> str | None:
        return (self.dialogue_box.get_current_entry() or {}).get("text")


PLAYER = DummyEntity("Player", [])
ASK = {"start": "ask", "nodes": {"ask": {"text": "Will you?", "choices": [{"text": "Yes", "set_flags": {"yes": True}, "next": "ok"}]},
                                 "ok": {"text": "Good."}}}


def _talk(window: TalkWindow, name: str, lines: list[str] | None = None, **config) -> Dialogue:
    return Dialogue(DummyEntity(name, lines or []), window, **config)


def _press(window: TalkWindow, *talks: Dialogue) -> None:
    window.input.press(optional_arcade.arcade.key.E)
    _frame(window, *talks)
    window.input.release(optional_arcade.arcade.key.E)
    _frame(window, *talks)


def test_a_talk_that_opened_by_itself_and_was_cut_off_opens_again_after_the_other_ends() -> None:
    window = TalkWindow()
    elder = _talk(window, "Elder", dialogue=ASK, auto_start=True)
    guard = _talk(window, "Guard", ["Halt!", "Move along."])
    _frame(window, elder, guard)
    assert window.said() == "Will you?"
    guard.on_interact(window, PLAYER)
    _frame(window, elder, guard)
    assert window.said() == "Halt!" and not elder.talking
    _press(window, elder, guard)
    assert window.said() == "Move along."  # (not between the other one's lines)
    _press(window, elder, guard)
    assert window.said() == "Will you?" and elder.talking and "yes" not in window.flags  # (nothing set for the player)
    _press(window, elder, guard)
    assert window.flags["yes"] and window.said() == "Good."
    _press(window, elder, guard)
    for _ in range(5):
        _frame(window, elder, guard)
    assert window.said() is None  # (once for one cut)


def test_it_starts_again_from_its_beginning_and_by_its_flags_as_they_are_then() -> None:
    window = TalkWindow()
    elder = _talk(window, "Elder", auto_start=True, forbid_flags=["angry"], dialogue={
        "start": "hello", "starts": [{"node": "late", "require_flags": ["night"]}],
        "nodes": {"hello": {"text": "Hello.", "next": "more"}, "more": {"text": "More."}, "late": {"text": "So late?"}}})
    guard = _talk(window, "Guard", ["Halt!"], once=False)
    _frame(window, elder, guard)
    _press(window, elder, guard)
    assert window.said() == "More."
    guard.on_interact(window, PLAYER)
    window.flags["angry"] = window.flags["night"] = True
    _frame(window, elder, guard)
    _press(window, elder, guard)
    for _ in range(5):
        _frame(window, elder, guard)
    assert window.said() is None  # (its own flags no longer let it start)
    window.flags["angry"] = False
    _frame(window, elder, guard)
    assert window.said() == "So late?"


@pytest.mark.parametrize("ending", ["closed", "cutscene", "sequence", "game", "answered", "talked to", "set waiting", "gone"])
def test_only_another_objects_talk_cutting_off_an_unanswered_one_brings_it_back(ending: str) -> None:
    window = TalkWindow()
    elder = _talk(window, "Elder", dialogue=ASK, auto_start=ending not in ("talked to", "set waiting"))
    guard = _talk(window, "Guard", ["Halt!"])
    talks = [elder, guard]
    if ending == "talked to":  # (E, or a game's own code: on_interact)
        elder.on_interact(window, PLAYER)
    elif ending == "set waiting":  # (a game's own code, which has it wait for the box as an auto_start does)
        elder._pending_auto = True
    _frame(window, *talks)
    _frame(window, *talks)
    assert window.said() == "Will you?"
    if ending == "closed":
        window.dialogue_box.clear()
    elif ending in ("cutscene", "sequence", "game"):
        owner = {"cutscene": "cutscene", "sequence": "sequence.dialogue::Guard", "game": "my game"}[ending]
        window.dialogue_box.play([{"text": "A scene."}], owner=owner)
        _frame(window, *talks)
        window.dialogue_box.clear(owner=owner)
    else:
        if ending == "answered":
            _press(window, *talks)
            assert window.said() == "Good."
        guard.on_interact(window, PLAYER)
        if ending == "gone":  # (its speaker defeated: no longer updated)
            talks.remove(elder)
        _frame(window, *talks)
        _press(window, *talks)
    for _ in range(5):
        _frame(window, *talks)
    assert window.said() is None


def test_several_waiting_talks_open_one_after_another_in_the_rooms_order() -> None:
    window = TalkWindow()
    talks = [_talk(window, name, [f"{name} speaks."], auto_start=True) for name in ("A", "B", "C")]
    guard = _talk(window, "Guard", ["Halt!"])
    talks.append(guard)
    _frame(window, *talks)
    guard.on_interact(window, PLAYER)
    _frame(window, *talks)
    heard = []
    for _ in range(4):
        heard.append(window.said())
        _press(window, *talks)
    assert heard == ["Halt!", "A speaks.", "B speaks.", "C speaks."] and window.said() is None


def test_two_that_cut_each_other_off_do_not_take_turns_for_ever() -> None:
    window = TalkWindow()
    elder = _talk(window, "Elder", dialogue=ASK, auto_start=True, once=False)
    heckler = _talk(window, "Heckler", ["Ha!"], start_event="dialogue_started", event_field="entity", event_value="Elder", once=False)
    opened = 0
    for _ in range(40):
        sent, window.sent = window.sent, []
        opened += sum(name == "dialogue_started" and p["entity"] == "Elder" for name, p in sent)
        for name, payload in sent:
            heckler.on_event(MeshEvent(name, payload))
        _press(window, elder, heckler)
    assert opened == 2 and window.said() is None


def test_talking_to_it_while_it_waits_is_the_second_time() -> None:
    window = TalkWindow()
    elder = _talk(window, "Elder", ["Hello."], auto_start=True, once=False)
    guard = _talk(window, "Guard", ["Halt!"])
    _frame(window, elder, guard)
    guard.on_interact(window, PLAYER)
    _frame(window, elder, guard)
    window.dialogue_box.clear(owner="dialogue::Guard")
    elder.on_interact(window, PLAYER)  # (before its own turn came)
    _frame(window, elder, guard)
    _press(window, elder, guard)
    for _ in range(5):
        _frame(window, elder, guard)
    assert window.said() is None
    assert sum(name == "dialogue_started" and p["entity"] == "Elder" for name, p in window.sent) == 2


# --- it waits for an open shop and a cutscene too, not only for another speaker's lines (#1071's review) ---


def _busy_window() -> TalkWindow:
    window = TalkWindow()
    window.ui_controller = SimpleNamespace(shop_panel=SimpleNamespace(visible=False))
    window.cutscene_controller = SimpleNamespace(is_running=False)
    return window


@pytest.mark.parametrize("over", ["shop", "cutscene"])
@pytest.mark.parametrize("cut_off", [False, True], ids=["first time", "coming back"])
def test_a_talk_that_opens_by_itself_waits_for_a_shop_and_a_cutscene_to_end(over: str, cut_off: bool) -> None:
    window = _busy_window()
    elder = _talk(window, "Elder", ["Welcome."], auto_start=True)
    guard = _talk(window, "Guard", ["Halt!"])
    if cut_off:
        _frame(window, elder, guard)
        guard.on_interact(window, PLAYER)
        _frame(window, elder, guard)
        assert window.said() == "Halt!"

    def busy(on: bool) -> None:
        window.ui_controller.shop_panel.visible = on and over == "shop"
        window.cutscene_controller.is_running = on and over == "cutscene"

    busy(True)
    if cut_off:
        window.dialogue_box.clear()  # (the guard's talk ended in the shop, or with the cutscene)
    for _ in range(5):
        _frame(window, elder, guard)
    assert window.said() is None
    busy(False)
    _frame(window, elder, guard)
    assert window.said() == "Welcome."


def test_a_cutscene_still_lets_an_object_speak_by_a_flag_and_a_games_own_waiting_talk_is_as_before() -> None:
    window = _busy_window()
    keeper = _talk(window, "Keeper", ["Who's there?"], auto_start=True, require_flags=["knocked"])
    window.cutscene_controller.is_running = True
    _frame(window, keeper)
    assert window.said() is None
    window.flags["knocked"] = True  # (its set_flag step)
    _frame(window, keeper)
    assert window.said() == "Who's there?"

    window = _busy_window()
    window.ui_controller.shop_panel.visible = window.cutscene_controller.is_running = True
    own = _talk(window, "Mira", ["Back already?"])
    own._pending_auto = True  # (set by a game's code, not auto_start)
    _frame(window, own)
    assert window.said() == "Back already?"
