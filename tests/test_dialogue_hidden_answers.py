"""E47: a conversation's choice with ``"when_unmet": "hide"`` is not listed while its conditions aren't met (flags, items,
counters, once); without the key it is greyed as before. A line whose choices are all hidden behaves as a line without
choices. The validator refuses any other value; Studio's tester follows the setting; the debugger still explains it."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine.behaviours.dialogue import Dialogue, choice_when_unmet_errors
from tests.test_dialogue_interaction import DummyEntity, DummyWindow

pytestmark = [pytest.mark.fast]

HIDDEN = {"id": "secret", "text": "Tell me the secret", "require_flags": ["trusted"], "when_unmet": "hide", "end": True}
GREY = {"id": "grey", "text": "Ask about the key", "require_flags": ["trusted"], "end": True}
OPEN = {"id": "bye", "text": "Goodbye", "end": True}


class _Window(DummyWindow):
    def __init__(self) -> None:
        super().__init__()
        self.game_state = SimpleNamespace(values={}, flags={})
        self.counters: dict[str, float] = {}

    def get_counter(self, name: str, default: float = 0.0) -> float:
        return self.counters.get(name, default)


def _talk(choices: list[dict[str, Any]], *, flags: tuple[str, ...] = (), node: dict[str, Any] | None = None,
          once: bool = False) -> tuple[Dialogue, _Window]:
    window = _Window()
    window.game_state.flags.update({f: True for f in flags})
    entity = DummyEntity("Smith", [])
    entity.mesh_entity_data = {"dialogue": {"start": "root", "once": once, "nodes": {
        "root": {"text": "Well?", "choices": choices, **(node or {})}, "after": {"text": "After."}}}}
    dialogue = Dialogue(entity, window)
    assert dialogue._start_dialogue(trigger="interact")
    return dialogue, window


def _listed(window: _Window) -> dict[str, bool]:
    return {c["id"]: c["disabled"] for c in (window.dialogue_box.get_current_entry().get("choices") or [])}


def test_a_hidden_choice_is_not_listed_until_its_flag_is_set_and_a_grey_one_is() -> None:
    _dialogue, window = _talk([HIDDEN, GREY, OPEN])
    assert _listed(window) == {"grey": True, "bye": False}
    _dialogue, window = _talk([HIDDEN, GREY, OPEN], flags=("trusted",))
    assert _listed(window) == {"secret": False, "grey": False, "bye": False}


def test_items_counters_and_once_hide_too() -> None:
    items = {"id": "i", "text": "x", "require_items": ["rope"], "when_unmet": "hide", "end": True}
    gold = {"id": "g", "text": "y", "require_counters": {"gold": 5}, "when_unmet": "hide", "end": True}
    once = {"id": "o", "text": "z", "once": True, "when_unmet": "hide", "set_flags": {"x": True}, "end": True}
    dialogue, window = _talk([items, gold, once, OPEN])
    assert _listed(window) == {"o": False, "bye": False}  # (item and fee unmet: gone; once not yet used)
    dialogue2, window2 = _talk([items, gold, once, OPEN])
    window2.counters["gold"] = 5
    dialogue2._choice_history.add(dialogue2._graph_nodes["root"]["choices"][2]["once_key"])  # (used up earlier)
    assert dialogue2._start_dialogue(trigger="interact")
    assert _listed(window2) == {"g": False, "bye": False}


def test_all_hidden_behaves_as_a_line_without_choices_following_next_or_ending() -> None:
    dialogue, window = _talk([HIDDEN], node={"next": "after"})
    assert "choices" not in window.dialogue_box.get_current_entry()
    assert dialogue._advance_graph_dialogue() is True
    assert window.dialogue_box.get_current_entry()["text"] == "After."
    dialogue, window = _talk([HIDDEN])
    assert dialogue._advance_graph_dialogue() is False and not window.dialogue_box.is_active()


def test_only_hide_and_grey_are_accepted_by_the_validator() -> None:
    nodes = {"root": {"text": "Hi", "choices": [{"text": "a", "when_unmet": "hide"}, {"text": "b", "when_unmet": "grey"},
                                                {"text": "c"}, {"text": "d", "when_unmet": "gone"},
                                                {"text": "e", "when_unmet": True}]}}
    errors = choice_when_unmet_errors({"nodes": nodes})
    assert len(errors) == 2 and "choice 'd'" in errors[0] and "choice 'e'" in errors[1] and "when_unmet" in errors[0]


def _scene(choice: dict[str, Any]) -> dict[str, Any]:
    entity = {"id": "n", "name": "N", "x": 0, "y": 0, "sprite": "assets/placeholder.png", "behaviours": ["Dialogue"],
              "behaviour_config": {"Dialogue": {"dialogue": {"start": "root", "nodes": {
                  "root": {"text": "Hi", "choices": [choice]}}}}}}
    return {"name": "r", "entities": [entity]}


def test_loading_a_room_never_reports_a_bad_value_as_an_error() -> None:
    from engine.scene_loader import SceneLoader

    report = SceneLoader().validate_scene(_scene({"text": "a", "when_unmet": "gone"}))
    assert not any("when_unmet" in e for e in report.errors), "(mesh validate's file check does: see the misspelt-value test)"


def test_the_set_choice_room_edit_sets_and_clears_the_key() -> None:
    scene = _scene({"text": "a"})
    hidden = ops.set_choice(scene, "n", "root", 0, hide_when_unmet=True)
    assert hidden["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0]["when_unmet"] == "hide"
    shown = ops.set_choice(hidden, "n", "root", 0, hide_when_unmet=False)
    assert "when_unmet" not in shown["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0]


def test_studios_conversation_tester_leaves_out_a_hidden_choice_while_unmet() -> None:
    from engine import studio_inspector as si

    cls = next(c for c in vars(si).values() if isinstance(c, type) and hasattr(c, "_preview_listed"))
    tester = SimpleNamespace(_preview_items_missing=lambda choice, state: cls._preview_items_missing(tester, choice, state),
                             _preview_counters_missing=cls._preview_counters_missing, _preview_items=cls._preview_items,
                             _preview_once_key=cls._preview_once_key)
    state: dict[str, Any] = {"flags": set(), "items": {}, "counters": {}}
    choices = [HIDDEN, GREY, OPEN, {"id": "fee", "text": "Pay", "require_counters": {"gold": 5}, "when_unmet": "hide"}]
    listed = cls._preview_listed(tester, choices, state)
    assert [(c["id"], bool(missing)) for c, missing, _blocked in listed] == [("grey", True), ("bye", False)]
    state["flags"].add("trusted")
    state["counters"]["gold"] = 5
    assert [c["id"] for c, _m, _b in cls._preview_listed(tester, choices, state)] == ["secret", "grey", "bye", "fee"]
    assert cls._preview_listed(tester, [HIDDEN], {"flags": set(), "items": {}, "counters": {}}) == []  # (Next/End then)


def test_the_tester_hides_a_used_up_choice_once_answer_as_the_game_does_remembering_it_by_line_and_id() -> None:
    from engine import studio_inspector as si

    cls = next(c for c in vars(si).values() if isinstance(c, type) and hasattr(c, "_preview_listed"))
    state: dict[str, Any] = {"flags": set(), "items": {}, "counters": {}, "node": "root"}
    tester = SimpleNamespace(_preview_items_missing=lambda choice, st: [], _preview_counters_missing=cls._preview_counters_missing,
                             _preview_items=cls._preview_items, _preview_once_key=cls._preview_once_key, preview=state,
                             _preview_go=lambda node: None)
    once = {"id": "o", "text": "Once", "once": True, "when_unmet": "hide"}
    grey_once = {"id": "g", "text": "Grey once", "once": True}
    listed = lambda: [c["id"] for c, _m, _b in cls._preview_listed(tester, [once, grey_once], state)]  # noqa: E731
    assert listed() == ["o", "g"]
    cls._preview_choose(tester, once)  # (the tester's own pick records it, nothing filled in by hand)
    cls._preview_choose(tester, grey_once)
    assert listed() == ["g"]
    state["node"] = "another"  # (the same id on another line is a different answer, as in the game)
    assert listed() == ["o", "g"]


class _Rows:
    def __init__(self) -> None:
        self.items: list[Any] = []

    def add(self, item: Any) -> None:
        self.items.append(item)


def _studio_stub(cls: Any, **extra: Any) -> tuple[SimpleNamespace, list[str], dict[str, Any]]:
    from engine import optional_arcade

    buttons: list[str] = []
    saved: dict[str, Any] = {}

    def widget() -> Any:
        return optional_arcade.arcade.gui.UIBoxLayout()

    def toggle(label: str, value: bool, flip: Any, width: int) -> Any:
        buttons.append(f"{label}={value}")
        saved.setdefault(label, flip)
        return widget()

    stub = SimpleNamespace(
        _label=lambda *a, **k: widget(), _field=lambda *a, **k: widget(), _labeled=lambda *a, **k: None,
        _flag_field=lambda *a, **k: None, _button=lambda text, *a, **k: buttons.append(text) or widget(),
        _toggle=toggle,
        _preview_listed=lambda choices, state: cls._preview_listed(stub, choices, state),
        _preview_items_missing=lambda c, st: [], _preview_counters_missing=cls._preview_counters_missing,
        _preview_items=cls._preview_items, _preview_once_key=cls._preview_once_key, _end_preview=lambda: None, _preview_choose=lambda c: None,
        _preview_go=lambda n: None, _start_preview=lambda *a: None, _cancel_panel=lambda: None,
        item_forms=SimpleNamespace(answer_rows=lambda *a: None, pretend_rows=lambda *a: None, name=lambda item: item,
                                   counters_text=lambda choice: "", set_counters=lambda *a: None),  # (engine.studio_items)
        quest_forms=SimpleNamespace(answer_row=lambda *a: None, late_row=lambda *a: None), **extra)  # (engine.studio_quests)
    return stub, buttons, saved


def test_the_tester_offers_next_or_end_when_every_choice_is_hidden() -> None:
    import engine.optional_arcade as optional_arcade
    from engine import studio_inspector as si

    if not optional_arcade.has_arcade():
        pytest.skip("needs arcade.gui")
    cls = next(c for c in vars(si).values() if isinstance(c, type) and hasattr(c, "_preview_panel"))
    entity = _scene(HIDDEN)["entities"][0]
    entity["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["next"] = "after"
    entity["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["after"] = {"text": "After."}
    for want, nxt in (("Next", "after"), ("End", None)):
        node = entity["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]
        if nxt is None:
            node.pop("next")
        stub, buttons, _saved = _studio_stub(cls, preview={"id": "n", "flags": set(), "counters": {}, "node": "root"},
                                             _entity=lambda _id: entity)
        cls._preview_panel(stub, _Rows(), 400)
        assert want in buttons and not any("secret" in b for b in buttons), buttons
        stub.preview["flags"].add("trusted")
        stub, buttons, _saved = _studio_stub(cls, preview=stub.preview, _entity=lambda _id: entity)
        cls._preview_panel(stub, _Rows(), 400)
        assert any("secret" in b for b in buttons) and want not in buttons, buttons


def test_the_studio_toggle_saves_hide_when_unmet_and_shows_its_state() -> None:
    import engine.optional_arcade as optional_arcade
    from engine import studio_inspector as si

    if not optional_arcade.has_arcade():
        pytest.skip("needs arcade.gui")
    cls = next(c for c in vars(si).values() if isinstance(c, type) and hasattr(c, "_choice_editor"))
    edits: list[dict[str, Any]] = []
    stub, buttons, saved = _studio_stub(cls, _edit=lambda change, _msg: edits.append(change(_scene({"text": "a"}))) or True)
    cls._choice_editor(stub, _Rows(), "n", "root", 0, {"text": "a", "when_unmet": "hide"}, {}, [], 400)
    assert "Hide until allowed=True" in buttons
    saved["Hide until allowed"](False)  # (the toggle's flip: On -> Off, then Off -> On)
    saved["Hide until allowed"](True)
    first, second = (e["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0] for e in edits)
    assert "when_unmet" not in first and second["when_unmet"] == "hide" and "once" not in second


def test_a_misspelt_value_greys_the_choice_and_keeps_the_person_but_fails_mesh_validate(tmp_path: Any) -> None:
    import json

    from engine.scene_loader import SceneLoader

    scene = _scene({"text": "a", "when_unmet": "Hide", "require_flags": ["x"], "end": True})
    entity = scene["entities"][0]
    loader = SceneLoader()
    assert loader.validate_entity(entity).ok, "loading never drops the person for it"
    assert not any("when_unmet" in e for e in loader.validate_scene(scene).errors)
    dialogue, window = _talk([{"id": "a", "text": "a", "when_unmet": "Hide", "require_flags": ["x"], "end": True}])
    assert _listed(window) == {"a": True}  # (greyed, as without the key)
    path = tmp_path / "room.json"
    path.write_text(json.dumps(scene), encoding="utf-8")
    errors = loader.validate_scene_file(str(path)).errors
    assert any("when_unmet" in e and "'Hide'" in e for e in errors), errors
    scene["entities"][0]["behaviour_config"]["Dialogue"]["dialogue"]["nodes"]["root"]["choices"][0]["when_unmet"] = "hide"
    path.write_text(json.dumps(scene), encoding="utf-8")
    assert not any("when_unmet" in e for e in loader.validate_scene_file(str(path)).errors)


def test_two_choices_with_one_id_answer_with_the_one_that_is_shown() -> None:
    hidden = {"id": "pay", "text": "Pay (poor)", "require_flags": ["rich"], "when_unmet": "hide", "set_flags": {"wrong": True}, "end": True}
    shown = {"id": "pay", "text": "Pay", "forbid_flags": ["rich"], "end": True}
    dialogue, window = _talk([hidden, shown])
    assert _listed(window) == {"pay": False}
    window.set_flag = lambda name, value: window.game_state.flags.__setitem__(name, value)
    dialogue._handle_submitted_choice({"id": "pay"})
    assert "wrong" not in window.game_state.flags and not dialogue._active  # (answered, ended by the shown one)


def test_a_misspelt_value_greys_it_with_one_log_line_naming_the_value() -> None:
    import logging

    seen: list[str] = []

    class _Keep(logging.Handler):  # (its own handler: the same on every pytest, whether caplog sees Mesh's loggers or not)
        def emit(self, record: logging.LogRecord) -> None:
            seen.append(record.getMessage())

    log = logging.getLogger("engine.behaviours.dialogue")
    handler = _Keep(logging.WARNING)
    log.addHandler(handler)
    try:
        _dialogue, window = _talk([{"id": "a", "text": "a", "when_unmet": "gone", "require_flags": ["x"], "end": True}])
    finally:
        log.removeHandler(handler)
    assert _listed(window) == {"a": True}
    lines = [m for m in seen if "when_unmet" in m]
    assert len(lines) == 1 and "'gone'" in lines[0], lines


def test_a_behaviour_config_that_is_no_object_does_not_break_mesh_validate(tmp_path: Any) -> None:
    import json

    from engine.scene_loader import SceneLoader

    scene = _scene({"text": "a", "when_unmet": "gone"})
    scene["entities"][0]["behaviour_config"] = ["not", "an", "object"]
    path = tmp_path / "room.json"
    path.write_text(json.dumps(scene), encoding="utf-8")
    assert not any("when_unmet" in e for e in SceneLoader().validate_scene_file(str(path)).errors)


def test_mesh_validate_finds_a_misspelt_value_in_a_behaviours_inline_params_and_in_a_prefab(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    from engine.prefabs import get_prefab_manager
    from engine.scene_loader import SceneLoader

    bad = {"start": "root", "nodes": {"root": {"text": "Hi", "choices": [{"text": "a", "when_unmet": "Hide"}]}}}
    inline = _scene({"text": "a"})
    inline["entities"][0].update(behaviour_config={}, behaviours=[{"type": "Dialogue", "params": {"dialogue": bad}}])
    keys = _scene({"text": "a"})
    keys["entities"][0].update(behaviour_config={}, behaviours=[{"type": "Dialogue", "dialogue": bad}])
    for scene in (inline, keys):
        path = tmp_path / "room.json"
        path.write_text(json.dumps(scene), encoding="utf-8")
        errors = SceneLoader().validate_scene_file(str(path)).errors
        assert len([e for e in errors if "when_unmet" in e and "'Hide'" in e]) == 1, errors
    manager = get_prefab_manager()
    prefab = {"id": "talker", "entity": {"sprite": "assets/placeholder.png", "behaviours": ["Dialogue"],
                                         "behaviour_config": {"Dialogue": {"dialogue": bad}}}}
    original = manager.resolve_with_variant
    monkeypatch.setattr(manager, "resolve_with_variant", lambda prefab_id, variant_id: prefab if prefab_id == "talker" else original(prefab_id, variant_id))
    scene = _scene({"text": "a"})
    scene["entities"][0] = {"id": "n", "name": "N", "x": 0, "y": 0, "prefab_id": "talker"}
    path.write_text(json.dumps(scene), encoding="utf-8")
    errors = SceneLoader().validate_scene_file(str(path)).errors
    assert any("when_unmet" in e and "'Hide'" in e for e in errors), errors


def test_a_shared_id_is_looked_up_among_the_answers_shown_even_if_flags_change_meanwhile() -> None:
    hidden = {"id": "pay", "text": "Pay (poor)", "require_flags": ["rich"], "when_unmet": "hide", "set_flags": {"wrong": True}, "end": True}
    shown = {"id": "pay", "text": "Pay", "forbid_flags": ["rich"], "end": True}
    dialogue, window = _talk([hidden, shown])
    window.set_flag = lambda name, value: window.game_state.flags.__setitem__(name, value)
    window.game_state.flags["rich"] = True  # (while the box is up: the hidden one is allowed now, the shown one no longer)
    dialogue._handle_submitted_choice({"id": "pay"})
    assert "wrong" not in window.game_state.flags and dialogue._active, "(the shown answer is gone: nothing is answered)"


ODD = (5, True, None, "text", ["a"], [1, [2]], {"a": 1}, {"nodes": 5}, {"nodes": ["x", 3, {"choices": 5}]}, -1.5, [])


def test_mesh_validate_never_raises_on_odd_shapes_in_any_place_it_reads(tmp_path: Any) -> None:
    """The check once crashed `mesh validate` on `"behaviours": 5` and a list `prefab_id`: whatever sits where it reads, it reports or stays quiet."""
    import copy
    import json

    from engine.scene_loader import SceneLoader

    base = _scene({"id": "a", "text": "a", "when_unmet": "gone"})
    entity_keys = ("behaviours", "prefab_id", "variant_id", "dialogue", "dialogue_nodes", "behaviour_config", "name", "id")
    inner = ("dialogue", "nodes", "start", "root", "choices", "text", "when_unmet", "params", "type")
    cases: list[Any] = []
    for key in entity_keys:
        for value in ODD:
            scene = copy.deepcopy(base)
            scene["entities"][0][key] = value
            cases.append(scene)
    for value in ODD:
        for where in range(3):
            scene = copy.deepcopy(base)
            entity = scene["entities"][0]
            config = entity["behaviour_config"]["Dialogue"]
            if where == 0:
                config["dialogue"] = value
            elif where == 1:
                config["dialogue"]["nodes"]["root"]["choices"] = value
            else:
                config["dialogue"]["nodes"]["root"]["choices"] = [value, {"text": "b", "when_unmet": value}]
            cases.append(scene)
            inline = copy.deepcopy(base)
            inline["entities"][0].update(behaviour_config={}, behaviours=[{"type": "Dialogue", "params": {inner[where]: value}}, value])
            cases.append(inline)
    for key in inner:
        for value in ODD:
            scene = copy.deepcopy(base)
            scene["entities"][0].update(behaviour_config={}, behaviours=[{"type": "Dialogue", "params": {"dialogue": {"nodes": [{"id": "r", key: value}]}}}])
            cases.append(scene)
    loader = SceneLoader()
    path = tmp_path / "room.json"
    for scene in cases:
        path.write_text(json.dumps(scene), encoding="utf-8")
        loader.validate_scene_file(str(path))  # (any exception here fails the test, naming the room)
    assert len(cases) > 250
    scene = copy.deepcopy(base)
    scene["entities"][0]["behaviours"] = 5
    path.write_text(json.dumps(scene), encoding="utf-8")
    assert any("'behaviours' must be an array" in e for e in loader.validate_scene_file(str(path)).errors)  # (still says what is wrong)


def test_greyed_answers_sharing_an_id_are_told_apart_by_their_words() -> None:
    cheap = {"id": "pay", "text": "Pay 5", "forbid_flags": ["late"], "set_flags": {"cheap": True}, "end": True}
    dear = {"id": "pay", "text": "Pay 100", "require_flags": ["late"], "set_flags": {"dear": True}, "end": True}
    for order in ((cheap, dear), (dear, cheap)):
        dialogue, window = _talk(list(order))
        window.set_flag = lambda name, value, w=window: w.game_state.flags.__setitem__(name, value)
        window.game_state.flags["late"] = True  # (while the box is up: "Pay 5" is no longer allowed, "Pay 100" is)
        dialogue._handle_submitted_choice({"id": "pay", "text": "Pay 5"})
        assert "dear" not in window.game_state.flags and "cheap" not in window.game_state.flags, order
