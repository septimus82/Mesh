"""Nothing a room file holds, however odd, ends Mesh Studio (rule of 2026-12-29): with every kind of wrong value in every
place the item forms, the conversation's tab and its tester read, each panel opens, the odd part stays in the room as it
is, and every button and box of it either works or says why not. No window (tests/_studio_rows.py)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest

from engine import optional_arcade
from engine import project_ops as ops
from tests import _studio_rows as rows

pytestmark = pytest.mark.skipif(not optional_arcade.has_arcade(), reason="engine.studio needs arcade")

ODD: list[Any] = [5, True, -1.5, "x", "a, b", [], {}, [5], [None], [[1]], {"a": 1}, {"a": None}, {"gold": "x"}, {"id": 5}, {"id": ""},
                  [{"id": "old_key", "count": "2"}], {"id": "old_key", "count": "2"}, 10**12, 10**400, {"gold": 10**400}, None]
# Edits of a conversation that touch none of the odd values above ("conversation start" is put right by any edit, as a start
# that names no line always was)
ELSEWHERE = ("Only once", "Starts by itself", "+ Separate line", "+ Opening")
BY_BEHAVIOUR = {"PickupCollectible": ("item_id", "item_amount", "item"), "RewardChest": ("item_id", "gold", "unlock_event"),
                "InventoryHolder": ("items",), "Vendor": ("stock", "sell_whitelist", "buy_rate"), "DropTable": ("drops", "coins"),
                "ConditionalActivator": ("require_flags", "forbid_flags"), "PictureByFlags": ("pictures",)}


def _few_fast(values: list[Any]) -> list[Any]:
    """Every odd value is tried in CI's shards; three kinds (a number, a list holding nothing, a huge number) in the fast lane."""
    return [pytest.param(v, id=repr(v)[:28], marks=pytest.mark.fast if repr(v) in ("5", "[None]", repr(10**400)) else pytest.mark.integration) for v in values]


def _talk(graph: Any, **config: Any) -> dict[str, Any]:
    return {"behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": {"dialogue": graph, **config}}}


def _graph(choice: Any = None, node: dict[str, Any] | None = None, **more: Any) -> dict[str, Any]:
    first = {"text": "Go", "next": "line_2", "require_counters": {"gold": 1}} if choice is None else choice
    return {"speaker": "S", "start": "root", "nodes": {
        "root": {"text": "Hi", "choices": [first, {"text": "Bye"}], **(node or {})}, "line_2": {"text": "Two"}}, **more}


def _talks(value: Any) -> dict[str, dict[str, Any]]:
    out = {f"choice {key}": _talk(_graph({"text": "Go", "next": "line_2", key: value})) for key in (
        "text", "next", "require_flags", "forbid_flags", "clear_flags", "set_flags", "inc_counters", "require_counters",
        "give_item", "take_item", "require_items", "once", "when_unmet", "id")}
    out["choice"] = _talk(_graph(value if value is not None else 7))
    out |= {f"line {key}": _talk(_graph(node={key: value})) for key in ("text", "speaker", "next", "choices")}
    out |= {f"conversation {key}": _talk({**_graph(), key: value}) for key in ("start", "starts", "nodes", "speaker")}
    out["a line"] = _talk({**_graph(), "nodes": {**_graph()["nodes"], "line_3": value}})
    out["an opening"] = _talk(_graph(starts=[value, {"node": "line_2", "require_flags": value}, {"node": value}]))
    out["conversation"] = _talk(value)
    out |= {f"talk {key}": _talk(_graph(), **{key: value}) for key in ("require_flags", "forbid_flags", "dialogue_lines")}
    return out


def _others(value: Any) -> dict[str, dict[str, Any]]:
    out = {f"{name} {key}": {"behaviours": [name], "behaviour_config": {name: {key: value}}}
           for name, keys in BY_BEHAVIOUR.items() for key in keys}
    return out | {name: {"behaviours": [name], "behaviour_config": {name: value}} for name in (*BY_BEHAVIOUR, "Dialogue")}


@pytest.fixture(scope="module")
def starter(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from engine.project_scaffold import create_project

    root = Path(tmp_path_factory.mktemp("odd")) / "game"
    create_project(root, "game", "starter")
    return root


@pytest.fixture
def panel(starter: Path, monkeypatch: pytest.MonkeyPatch) -> rows.Panel:
    return rows.Panel(starter, monkeypatch)


def _put(panel: rows.Panel, entity: dict[str, Any]) -> dict[str, Any]:
    """The room with this one object more, unsaved, as if the file held it."""
    project, whole = panel.project, {"id": "odd", "name": "Odd", "x": 100, "y": 100, "tag": "npc", **copy.deepcopy(entity)}
    room = project.scene()
    kept = [e for e in room["entities"] if e["id"] != "odd"]
    project.scenes[project.current] = {**room, "entities": [*kept, whole]}
    panel.studio.selected, panel.studio.preview, panel.studio.panel = None, None, "inspect"
    return copy.deepcopy(whole)


def _is(panel: rows.Panel) -> Any:
    return ops.find_entity(panel.project.scene(), "odd")


def _places(panel: rows.Panel, entity: dict[str, Any]) -> list[Any]:
    """Every panel of the object that reads what is odd in it, as a call that opens it."""
    studio, names = panel.studio, ops.entity_behaviours(entity)
    found = [lambda: panel.select("odd", "conditions"), lambda: panel.select("odd", "behaviours", names[0])]
    if names != ["Dialogue"]:
        return found
    found.append(lambda: panel.select("odd", "dialogue"))
    for node_id, node in ops.conversation(entity)["nodes"].items():
        for index in [None, *range(len(node.get("choices") or []))]:
            def answer(node_id: str = node_id, index: Any = index) -> None:
                panel.select("odd", "dialogue")
                studio.dlg_line, studio.dlg_choice = node_id, index
                panel.build()
            found.append(answer)

    def tester() -> None:
        panel.select("odd", "dialogue")
        studio._start_preview(_is(panel))
    return [*found, tester]


@pytest.mark.parametrize("value", _few_fast(ODD))
def test_every_panel_opens_on_an_odd_value_and_loses_nothing(panel: rows.Panel, value: Any) -> None:
    for what, entity in {**_talks(value), **_others(value)}.items():
        whole = _put(panel, entity)
        for place in _places(panel, whole):
            try:
                place()
            except Exception as err:  # noqa: BLE001  (named with the place it happened in)
                raise AssertionError(f"{what} = {value!r}: {type(err).__name__}: {err}") from err
            assert panel.words, what
        assert _is(panel) == whole, f"{what} = {value!r}: changed by looking at it"
        assert not panel.project.can_undo()


@pytest.mark.fast
def test_a_conversation_that_cant_be_read_is_never_replaced_by_an_edit() -> None:
    forms: list[dict[str, Any]] = [{"behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": 5}}, _talk("Hello"), _talk([1]),
                                   _talk({"nodes": [{"id": "root", "text": "Hi"}]}), _talk({"nodes": "Hi"})]
    edits: list[Any] = [lambda s: ops.set_dialogue_text(s, "n", "New"), lambda s: ops.add_line(s, "n", text="New")[0],
                        lambda s: ops.set_conversation(s, "n", speaker="New"), lambda s: ops.set_start_rules(s, "n", [])]
    for form in forms:
        for edit in edits:
            with pytest.raises(ops.OpError, match="without losing it"):
                edit({"name": "R", "entities": [{"id": "n", "name": "N", "x": 0, "y": 0, **form}]})
    room = {"name": "R", "entities": [{"id": "n", "name": "N", "x": 0, "y": 0, **_talk({"start": "a", "nodes": {"a": 5}})}]}
    with pytest.raises(ops.OpError, match="no line 'a'"):
        ops.set_dialogue_text(room, "n", "New")


@pytest.mark.fast
def test_flags_are_read_as_the_game_reads_them() -> None:
    from engine.behaviours.dialogue import Dialogue
    from engine.scene_entity_gating import activator_flags

    for value in ("a;b", "a, b;c", ["a;b", " c ", "", None, 5], 5, {"a": 1}, None, ""):
        choice = ops.conversation(_talk(_graph({"text": "Go", "require_flags": value})))["nodes"]["root"]["choices"][0]
        assert choice["require_flags"] == Dialogue._normalize_flag_list(value), value
        gate = {"behaviours": ["ConditionalActivator"], "behaviour_config": {"ConditionalActivator": {
            "require_flags": value, "forbid_flags": value}}}
        assert ops.show_when(gate) == activator_flags(gate), value


@pytest.mark.integration  # (thousands of edits of a room: 6 s each)
@pytest.mark.parametrize("value", [5, [None]], ids=repr)
def test_every_button_and_box_beside_an_odd_value_works_or_says_why_not(
        panel: rows.Panel, value: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ops, "_checked", lambda before, after: after)  # (the whole room checked at each edit: twice as slow)
    project, studio = panel.project, panel.studio
    leave = {"Look", "Animation", "Collision", "Choose picture...", "Import PNG...", "+ Add behaviour", "+ Picture change...",
             "Pick", "Delete object"}
    for what, entity in {**_talks(value), **_others(value)}.items():
        whole = _put(panel, entity)
        room = project.scenes[project.current]
        for place in _places(panel, whole):
            project.scenes[project.current] = room
            place()
            acts: list[tuple[str, Any, str | None]] = [(f"button {text!r} {i}", i, None) for i, (text, _a) in enumerate(panel.buttons) if text not in leave] + [
                (f"box {key}", key, typed) for key in panel.boxes for typed in ("3", "x")]
            for name, at, typed in acts:
                project.scenes[project.current] = room  # (each on the room as it was)
                place()
                try:
                    if typed is None:
                        panel.buttons[at][1]()
                    else:
                        panel.boxes[at][1](typed)
                except Exception as err:  # noqa: BLE001  (named with what was clicked)
                    raise AssertionError(f"{what} = {value!r}: {name}: {type(err).__name__}: {err}") from err
                assert "Mesh can't read here" not in studio.message, f"{what} = {value!r}: {name}: {studio.message}"
                if name.removeprefix("button '").startswith(ELSEWHERE) and what not in ("conversation start", "conversation starts"):
                    assert repr(value) in repr(_is(panel)), f"{what} = {value!r}: lost by {name}"
        project._undo.clear()


FIELDS = ("name", "description", "icon", "stackable", "max_stack", "slot", "tags", "effects", "layers")


@pytest.mark.parametrize("value", _few_fast(ODD))
def test_an_items_form_opens_on_an_odd_field_and_refuses_in_words(panel: rows.Panel, value: Any) -> None:
    from engine.project_data import ITEMS

    project, forms = panel.project, panel.studio.item_forms
    clean = copy.deepcopy(project.data_document(ITEMS))
    first = {"id": "odd", "name": "Odd", "stackable": True, "max_stack": 9, "tags": ["equipment"], "effects": {"defense": 1}, "slot": "armor"}
    for field in FIELDS:
        doc = {"items": [*clean["items"], {**first, field: value}]}
        for act in [None, *range(30)]:
            project.data[ITEMS] = copy.deepcopy(doc)
            forms.open_items() if panel.studio.panel == "inspect" else forms._list_items()
            forms.open_item("odd")
            panel.studio.expanded = "item_more"
            panel.build()
            if act is None:
                assert project.data[ITEMS] == doc and "Its id, which never changes: odd" in panel.words
                boxes = [(commit, typed) for _text, commit in panel.boxes.values() for typed in ("2,5", "3", "x", "")]
                clicks = [(action, None) for text, action in panel.buttons if text not in ("Choose picture...", "Import PNG...")]
                acts = [*clicks, *boxes]
            elif act < len(acts):
                call, typed = acts[act]
                call() if typed is None else call(typed)
                assert field in SHOWN_OR_SET or project.data[ITEMS]["items"][-1].get(field) == value or panel.studio.panel != "item"
        panel.studio.panel = "inspect"
    project.data[ITEMS] = clean


SHOWN_OR_SET = set(FIELDS) - {"layers"}  # (what the form sets may be replaced by typing it)


@pytest.mark.fast
def test_an_odd_field_refuses_a_change_of_use_beside_the_buttons(panel: rows.Panel) -> None:
    from engine.project_data import ITEMS

    for field, value in (("tags", None), ("effects", [1]), ("effects", None), ("slot", 5), ("max_stack", "9"), ("stackable", 1)):
        panel.project.data[ITEMS] = {"items": [{"id": "odd", "name": "Odd", "tags": [], "effects": {}, field: value}]}
        panel.studio.item_forms.open_item("odd")
        next(action for text, action in panel.buttons if text == "Weapon")()
        assert any(f"has a '{field}' that isn't" in t for t in panel.words), (field, panel.words)
        assert panel.project.data[ITEMS]["items"][0][field] == value


@pytest.mark.fast
def test_a_place_this_game_hasnt_got_is_said(panel: rows.Panel) -> None:
    from engine.project_data import ITEMS

    panel.project.data[ITEMS] = {"items": [{"id": "cape", "name": "Cape", "tags": ["equipment"], "effects": {}, "slot": "back"}]}
    panel.studio.item_forms.open_item("cape")
    assert "Nobody can wear it there: this game has Weapon, Armor, Accessory." in panel.words
    next(action for text, action in panel.buttons if text == "Armor")()
    assert not any(t.startswith("Nobody") for t in panel.words)
