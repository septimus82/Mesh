"""Mesh Studio's right panel without a window: the real ``Studio`` over a real project, its widgets replaced by plain
records, so a test can build every panel, click every button and type in every box of hundreds of rooms in seconds. What
is drawn, and real clicks, are the window tests' (tests/_studio_forms.py)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

START = "packs/core_regions/scenes/start.json"
WORLD = "packs/core_regions/worlds/main.json"


class Box:
    """A layout, or a space: what is put in it."""

    def __init__(self, **_how: Any) -> None:
        self.children: list[Any] = []

    def add(self, widget: Any, **_how: Any) -> Any:
        self.children.append(widget)
        return widget

    def clear(self) -> None:
        self.children.clear()


class Panel:
    """Studio's right panel as last built: its words, its buttons, its boxes."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from engine import studio, studio_inspector, studio_items, studio_lists, studio_quests, studio_templates
        from engine.studio_project import Project

        gui = SimpleNamespace(UIBoxLayout=Box, UISpace=Box)
        for module in (studio, studio_inspector, studio_items, studio_lists, studio_quests, studio_templates):
            monkeypatch.setattr(module, "gui", gui)
        project = Project.open(root, WORLD)
        assert project is not None
        self.project = project
        self.studio: Any = studio.Studio.__new__(studio.Studio)
        s = self.studio
        vars(s).update(project=project, selected=None, panel="inspect", expanded=None, more_settings=set(), picker_query="",
                       picker_category=None, mode="edit", menu=None, mouse=(0.0, 0.0), room_error=None, message="",
                       message_ok=True, _refusals=0, _fields=[], _held={}, _held_why={}, _says_beside=set(), _focusable={},
                       _focus_after_build=None, prefabs=[], place_prefab=None, _images={}, pending_door_at=None,
                       hd2d=SimpleNamespace(active=False, structure=None, tips=[]), window=SimpleNamespace(width=1280, height=720),
                       routes=SimpleNamespace(edit_route=lambda *a: None), lighting=SimpleNamespace(light=None))
        s._init_inspector()
        s.item_forms = studio_items.ItemForms(s)
        s.quest_forms = studio_quests.QuestForms(s)
        s.template_forms = studio_templates.TemplateForms(s)
        vars(s).update(_label=lambda text, **_how: self._keep(SimpleNamespace(text=str(text))), _rebuild=self.build,
                       _rebuild_status=lambda: None, _rewindow=lambda side: False, _after_change=self._after_change,
                       _button=self._button, _field=self._field, _scrolled=lambda rows, **_how: rows, _image=lambda path: None)
        self.build()

    def build(self) -> None:
        self.words: list[str] = []
        self.buttons: list[tuple[str, Any]] = []
        self.boxes: dict[str, tuple[str, Any]] = {}
        self.studio._focusable = {}
        for row in self.studio._right_panel().items:
            if hasattr(row, "shown"):
                row.shown()

    def _keep(self, widget: Any) -> Any:
        self.words.append(widget.text)
        return widget

    def _button(self, text: str, action: Any, *, disabled: bool = False, **_how: Any) -> Any:
        self.buttons.append((text, action))
        return self._keep(SimpleNamespace(text=text, disabled=disabled))

    def _field(self, text: str, commit: Any, *, key: str | None = None, number: bool = False, **_how: Any) -> Any:
        assert isinstance(text, str), f"the box {key} was given {text!r}"
        box = SimpleNamespace(text=text, caret=SimpleNamespace(position=0))
        if key is not None:
            self.boxes[key] = (text, commit)
            self.studio._focusable[key] = box
        return box

    def _after_change(self, ok: str = "") -> None:
        if self.studio.selected and not self.studio._entity(self.studio.selected):
            self.studio.selected = None
        self.build()
        self.studio._say(ok)

    def select(self, entity_id: str, tab: str, expanded: str | None = None) -> None:
        vars(self.studio).update(selected=entity_id, tab=tab, expanded=expanded, panel="inspect", dlg_line=None, dlg_choice=None,
                                 preview=None)
        if expanded is not None:
            self.studio.more_settings = {expanded}
        self.build()


def room_with(root: Path, entities: list[dict[str, Any]]) -> None:
    doc = json.loads((root / START).read_text(encoding="utf-8"))
    doc["entities"] += entities
    (root / START).write_text(json.dumps(doc), encoding="utf-8")
