"""Mesh Studio's templates: "Change one, use for all". A template is something one places again and again; what is placed is a copy,
and this is the way to change them all at once.

- One row on the selected object (``object_row``): what it was made from, and how many there are; or "Make a template from this...".
- The list (``open_templates``, "Templates..." in the Objects tools, a ``SearchList``) and a template's page (the panel "template"): its
  name, where it is used, "Use this one's settings for every Wolf...", put one in the room, delete.
- The table behind that (the panel "template_all"): each thing the object has and the template hasn't, with a tick, how many change and
  who keeps their own; what stays with each one. Nothing changes before "Change them".

Every edit is ``Project``'s ``make_template``, ``update_template``, ``rename_template`` or ``remove_template`` (what an AI's edits run),
one undo step. What the table says comes from ``Project.template_plan``, worked out once for all settings together and again only when
the project has changed (it reads every room); a tick only counts it again.

Owned by the Studio (``Studio.template_forms``); the Studio members it uses are pinned in ``tests/test_studio_units.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any

from engine import behaviour_guide
from engine import project_ops as ops
from engine.player_identity import is_player_payload
from engine.project_data import PREFABS
from engine.studio_inspector import LazyRow, _short
from engine.studio_items import CHEST, _read, drop_of, stock_of
from engine.studio_lists import Option, SearchList
from engine.studio_ui import C_ERROR, C_MUTED, C_WARN, S_ACTIVE, S_BUTTON, S_DANGER, gui

if TYPE_CHECKING:
    from engine.studio import Studio
    from engine.studio_inspector import Rows

Doc = dict[str, Any]
LABEL_W = 84
MANY = 10  # rooms one change touches, from which it takes long enough to be told (40 ms each)
EMPTY = ("No templates yet. A template is something you place again and again: select somebody or something in a room, then click "
         "\"Make a template from this...\".")
SAME = "This one is just like the template."
FIELDS = {"sprite": "Picture", "scale": "Size", "tag": "Kind (tag)", "tags": "Kinds (tags)", "solid": "Blocks the way", "flip_x": "Mirrored",
          "components": "What it blocks"}  # an object's own settings, as the tabs call them
UNSAID = {"scale": 1, "flip_x": False, "solid": False}  # what one of them is when the object doesn't say
TALK, MOVES = "What it says", "Animation"
TOGETHER = {"Dialogue": TALK, "Animator": MOVES, "animations": MOVES, "animation": MOVES}  # settings that are one thing to a person


@dataclass
class Thing:
    """One line of the table: settings that are one thing to a person."""
    name: str
    settings: list[ops.Setting] = field(default_factory=list)


class TemplateForms(SearchList):
    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self._list_in("template_pick", "template_search")
        self.template: str | None = None  # the template whose page is open (its id), and the pack it is from
        self.pack: str | None = None
        self.source: tuple[str, str] | None = None  # the object it was opened from: its room, its id
        self.making: Doc | None = None  # the template being made of it: {"name", "why"}
        self.out: set[str] = set()  # what isn't ticked in the table: the settings (``_key``), so that a thing named anew stays as it was
        self.where = False  # whether the page says where they are
        self.asking = False  # whether "Delete" was clicked, and asks
        self.refused = ""  # why something wasn't done
        self._uses_of: tuple[int, list[Doc]] | None = None  # every object made from a template, at that ``revision``
        self._plan_of: tuple[Any, ops.Plan | None, str] | None = None  # the plan, what it was made for, and why there is none

    # ---------------------------------------------------------------- what the project has
    def _entries(self) -> dict[str, tuple[Doc, str | None]]:
        """``{id: (entry, the pack it is from)}`` of every template; the game takes a pack's before the project's own. The player isn't one."""
        project = self.studio.project
        try:
            found: dict[str, tuple[Doc, str | None]] = {i: (e, None) for i, e in ops.templates_of(project.data_document(PREFABS))}
        except ops.OpError:
            found = {}
        packs = {str(entry["id"]): (entry, pack) for pack, entry in reversed(project.pack_template_entries())}
        return {i: held for i, held in {**found, **packs}.items() if i != ops.PLAYER_PREFAB}

    def _uses(self) -> list[Doc]:
        project = self.studio.project
        if self._uses_of is None or self._uses_of[0] != project.revision:
            try:
                self._uses_of = (project.revision, project.template_uses())
            except ops.OpError:
                self._uses_of = (project.revision, [])
        return self._uses_of[1]

    def _count(self, template: str) -> str:
        """"7 in 3 rooms"."""
        mine = [u for u in self._uses() if u["template"] == template]
        rooms = len({u["room"] for u in mine})
        return f"{len(mine)} in {rooms} room{'' if rooms == 1 else 's'}" if mine else "none placed"

    def _title(self, template: str) -> str:
        entry = self._entries().get(template)
        return _name(entry[0]) if entry is not None else template

    def _object(self) -> Doc | None:
        """The object the page was opened from, as it is now, while it is still made from this template."""
        if self.source is None:
            return None
        try:
            found = ops.find_entity(self.studio.project.scene(self.source[0]), self.source[1])
        except ops.OpError:
            return None
        return found if _made_from(found) == self.template else None

    # ---------------------------------------------------------------- on the selected object
    def object_row(self, rows: Rows, entity: Doc, width: int) -> None:
        """What the selected object was made from, or the way to make a template of it."""
        if entity.get("tag") in ("door", "spawn_point") or is_player_payload(entity) or self.studio.project.is_shared_player(entity["id"]):
            return
        studio, template = self.studio, _made_from(entity)
        here, tied = (studio.project.current, str(entity["id"])), bool(entity.get("prefab_id"))
        if template is not None and template in self._entries():
            title = self._title(template)
            rows.add(studio._button(f"{'Follows' if tied else 'Made from'} {_short(title, 20)} ({self._count(template)})",
                                    partial(self.open_template, template, here), width=width))
            if tied:
                rows.add(studio._label(f"What isn't set here comes from {title}.", color=C_MUTED, size=9, width=width))
            return
        if self._unread():
            rows.add(studio._label(self._unread(), color=C_WARN, size=9, width=width))
            return
        if template is not None:
            rows.add(studio._label("Made from a template that isn't there any more.", color=C_MUTED, size=9, width=width))
        if not tied:
            rows.add(studio._button("Make a template from this...", partial(self._open_making, here), width=width))

    # ---------------------------------------------------------------- the list
    def _options(self) -> list[Option]:
        entries = self._entries()
        found = [Option(_name(entry), partial(self.open_template, i, None), picture=_picture(entry), also=i,
                        tail=f" ({self._count(i)})" if pack is None else " (from a pack)") for i, (entry, pack) in entries.items()]
        return sorted(found, key=lambda o: (entries[o.also][1] is not None, o.text.casefold()))

    def _unread(self) -> str:
        try:
            self.studio.project.data_document(PREFABS)
        except ops.OpError as err:
            return str(err)
        return ""

    def picker(self, rows: Rows, width: int) -> None:
        self._list_rows(rows, width)

    def open_templates(self) -> None:
        """The Templates button: every template, or (it is a switch, as Items is) closed again."""
        if self.listing() or self.studio.panel in ("template", "template_all"):
            self.pick = None
            self._back()
            self.studio._rebuild()
            return
        self._list_templates()

    def _list_templates(self) -> None:
        self.open_list("Templates", self._options, empty=EMPTY, own=True, say="Click a template to see it. Esc closes the list.")

    def _list_again(self) -> None:
        self._list_templates()
        self._search_again()

    def leave(self) -> None:
        """Esc: out of the question, of the table, of making one; out of a page, back to the object or the list it was opened from."""
        studio = self.studio
        if studio.panel == "template_pick":
            super().leave()
            return
        if self.asking:
            self.asking = False
        elif studio.panel == "template_all":
            studio.panel, studio.panel_scroll, self.refused = "template", 0, ""
        elif self.making is not None and self.template is not None:
            self.making = None
        elif self.source is not None:
            self.making, studio.panel, studio.panel_scroll = None, "inspect", 0
        else:
            self._list_again()
            return
        studio._rebuild()

    # ---------------------------------------------------------------- a template's page
    def open_template(self, template: str, source: tuple[str, str] | None) -> None:
        studio = self.studio
        entry = self._entries().get(template)
        self.template, self.pack, self.making = template, entry[1] if entry else None, None
        self.source = source or ((studio.project.current, studio.selected) if studio.selected else None)
        if self._object() is None:  # (from the list, with something else selected)
            self.source = None
        self.where, self.asking, self.refused, self.out = False, False, "", {TALK}
        studio.panel, studio.panel_scroll = "template", 0
        studio._rebuild()

    def page(self, rows: Rows, width: int) -> None:
        studio, entry = self.studio, self._entries().get(self.template or "")
        if self.making is not None:
            self._making_rows(rows, self.making, width)
            return
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("< Templates", self._list_again, width=110))
        rows.add(row)
        if entry is None:
            rows.add(studio._label("This template isn't there (it was undone, or deleted).", color=C_MUTED, size=10, width=width))
            return
        title = _name(entry[0])
        if self.pack is not None:
            rows.add(studio._label(title, bold=True, size=12, width=width))
            rows.add(studio._label(f"It comes from the pack {self.pack}: Mesh shows it, and doesn't change a pack's templates. Place one, and make a "
                                   "template of your own from it.", color=C_WARN, size=9, width=width))
            self._use_rows(rows, title, width)
            held = self._object()
            if held is not None and not held.get("prefab_id") and self.source is not None:
                rows.add(studio._button("Make a template of its own from this one...", partial(self._open_making, self.source), width=width))
            return
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._label("Name", color=C_MUTED, size=10, width=LABEL_W))
        row.add(studio._field(title, self._rename, width=width - LABEL_W - 4, key="template_name"))
        rows.add(row)
        self._said(rows, studio.why_refused("template_name") or "", width)
        self._use_rows(rows, title, width)
        rows.add(gui.UISpace(height=4))
        self._all_rows(rows, entry[0], title, width)
        rows.add(gui.UISpace(height=4))
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("Put one in this room", self._place, width=170))
        row.add(studio._button("Delete", self._ask_delete, width=80, style=S_DANGER))
        rows.add(row)
        self._said(rows, self.refused, width)
        if self.asking:
            self._question(rows, width)

    def _said(self, rows: Rows, why: str, width: int) -> None:
        if why:
            rows.anchor("refused")
            rows.add(self.studio._label(why, color=C_ERROR, size=9, width=width))

    def _question(self, rows: Rows, width: int) -> None:
        studio, n = self.studio, len([u for u in self._uses() if u["template"] == self.template])
        stay = f"The {n} made from it stay as they are" if n > 1 else "The one made from it stays as it is"
        rows.add(studio._label(f"{stay}: only the way to change them all at once goes." if n else "None of it is placed.", color=C_WARN, size=9,
                               width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._button("Delete it", self._delete, width=130, style=S_DANGER))
        row.add(studio._button("Leave it as it is", self.leave, width=130))
        rows.anchor("refused")
        rows.add(row)

    def _use_rows(self, rows: Rows, title: str, width: int) -> None:
        studio, mine = self.studio, [u for u in self._uses() if u["template"] == self.template]
        rows.add(studio._button(f"{'v' if self.where else '>'} In use: {self._count(self.template or '')}", self._toggle_where, width=width,
                                disabled=not mine))
        for use in mine if self.where else ():
            rows.add(LazyRow(28, partial(self._place_row, use, width)))
        tied = len([u for u in mine if u["kind"] == "tied"])
        if tied:
            words = "1 of them follows it: when" if tied == 1 else f"{tied} of them follow it: when"
            rows.add(studio._label(f"{words} {title} changes, {'it changes by itself' if tied == 1 else 'they change by themselves'}.",
                                   color=C_MUTED, size=9, width=width))

    def _place_row(self, use: Doc, width: int) -> Any:
        return self.studio._button(_short(use["place"], 44), partial(self._go, use["room"], str(use["id"])), width=width)

    def _all_rows(self, rows: Rows, entry: Doc, title: str, width: int) -> None:
        """What can be done with the object the page was opened from: a template of its own, its settings for all of them."""
        studio, source = self.studio, self._object()
        if source is None:
            rows.add(studio._label(f"To change them all: select one in a room, change it, then click \"Made from {title}\" there.", color=C_MUTED,
                                   size=9, width=width))
            return
        plan, why = self._plan()
        if plan is None:
            rows.add(studio._label(why, color=C_MUTED if why == SAME else C_WARN, size=9, width=width))
            return
        if not plan.settings:
            rows.add(studio._label(f"What is different here stays with each {title}: {', '.join(ops.place_words(s.label for s in plan.left_out))}.",
                                   color=C_MUTED, size=9, width=width))
            return
        starting, here = _starting(entry), self.source or ("", "")

        def own() -> None:
            if not source.get("prefab_id"):
                rows.add(studio._button("Make a template of its own from this one...", partial(self._open_making, here), width=width,
                                        style=S_ACTIVE if starting else S_BUTTON))

        if starting:  # (one of the pieces a project starts with: a villager made into a wolf is to be a wolf, not every villager one)
            own()
        rows.add(studio._button(f"Use this one's settings for every {_short(title, 14)}...", self._open_all, width=width))
        if starting and _another_look({s.label for s in plan.settings}):
            rows.add(studio._label(f"Every {title} will look and act like this one.", color=C_WARN, size=9, width=width))
        if not starting:
            own()

    def _toggle_where(self) -> None:
        self.where = not self.where
        self.studio._rebuild()

    def _go(self, room: str, entity_id: str) -> None:
        studio = self.studio
        if room != studio.project.current:
            studio.switch_room(room)
            if room != studio.project.current:  # (its file is damaged: it said so)
                return
        studio.select(None)
        studio.select(entity_id)

    def _place(self) -> None:
        prefab = next((p for p in self.studio.prefabs if p["id"] == self.template), None)
        if prefab is not None:
            self.studio.arm_place(prefab)

    # ---------------------------------------------------------------- edits
    def _run(self, change: Callable[[], object]) -> str:
        """``change`` as one undo step: why it was refused, or "". What the operations say about what they did was said before the click."""
        project = self.studio.project
        self.asking, self.refused = False, ""
        try:
            with project.transaction():
                change()
        except ops.OpError as err:
            return str(err)
        finally:
            project.take_notices()
        return ""

    def _refuse(self, why: str) -> None:
        self.refused, self.studio._scroll_to = why, "refused"
        self.studio._rebuild()
        self.studio._say(why, ok=False)

    def _rename(self, name: str) -> None:
        why = self._run(lambda: self.studio.project.rename_template(self.template, name))
        if why:
            self.studio._say(why, ok=False)
        else:
            called = (self._entries()[str(self.template)][0].get("entity") or {}).get("name")
            self.studio._after_change("Renamed." + (f" What is placed from it is still called {called}: its name there is each one's own." if called else ""))

    def _ask_delete(self) -> None:
        self.asking, self.refused, self.studio._scroll_to = True, "", "refused"
        self.studio._rebuild()

    def _delete(self) -> None:
        title = self._title(str(self.template))
        why = self._run(lambda: self.studio.project.remove_template(self.template))
        if why:
            self._refuse(why)
            return
        self.studio._after_change()
        self._list_again()
        self.studio._rebuild()  # (no box has the keyboard: Ctrl+Z brings it back)
        self.studio._say(f"Deleted {title}. Undo brings it back.")

    # ---------------------------------------------------------------- a new one, from the object
    def _open_making(self, source: tuple[str, str]) -> None:
        studio = self.studio
        found = ops.find_entity(studio.project.scene(source[0]), source[1])
        name, template = str(found.get("name") or ""), _made_from(found)
        if studio.panel == "inspect":
            self.template, self.pack = None, None
        self.source, self.asking, self.refused = source, False, ""
        self.making = {"name": "" if template is not None and name == self._title(template) else name, "why": ""}
        studio.panel, studio.panel_scroll, studio._focus_after_build = "template", 0, "template_new"
        studio._rebuild()
        studio._say("Give the template a name, then click Make it. Esc goes back.")

    def _making_rows(self, rows: Rows, form: Doc, width: int) -> None:
        studio, room = self.studio, self.source or ("", "")
        rows.add(studio._label("Make a template from this", bold=True, size=12, width=width))
        rows.add(studio._label("Its name (like: Wolf)", color=C_MUTED))
        rows.add(studio._field(form["name"], self._name_typed, width=width, key="template_new"))
        self._said(rows, form["why"], width)
        rows.add(studio._label("It is then among the objects to place. Later you can change one of them and use that for all.", color=C_MUTED, size=9,
                               width=width))
        try:
            stays = ops.place_words(ops.settings_of(ops.find_entity(studio.project.scene(room[0]), room[1]), room_bound=True))
        except ops.OpError:
            stays = []
        if stays:
            rows.add(studio._label(f"Not in the template: {', '.join(stays)}.", color=C_MUTED, size=9, width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("Make it", self._make, width=110, style=S_ACTIVE))
        row.add(studio._button("Back", self.leave, width=80))
        rows.add(row)

    def _name_typed(self, text: str) -> None:
        if self.making is not None:
            said, self.making = self.making["why"], {"name": text, "why": ""}
            if said:
                self.studio._rebuild()

    def _make(self) -> None:
        studio, form, source = self.studio, self.making, self.source
        if form is None or source is None:
            return
        made: list[str] = []
        why = self._run(lambda: made.append(studio.project.make_template(source[1], form["name"], source[0])))
        if why:
            self.making, studio._scroll_to = {**form, "why": why}, "refused"
            studio._rebuild()
            studio._say(why, ok=False)
            return
        self.open_template(made[0], source)
        title = self._title(made[0])
        studio._after_change(f"New template: {title}. This one is made from it now, and {title} is among the objects to place.")

    # ---------------------------------------------------------------- "Use this one's settings for every Wolf..."
    def _plan(self) -> tuple[ops.Plan | None, str]:
        """What taking all of this object's settings would do, or why there is nothing to take."""
        project = self.studio.project
        key = (project.revision, self.template, self.source)
        if self._plan_of is None or self._plan_of[0] != key:
            room, entity_id = self.source or ("", "")
            try:
                self._plan_of = (key, project.template_plan(self.template, entity_id, room), "")
            except ops.NothingToTake:
                self._plan_of = (key, None, SAME)
            except ops.OpError as err:
                self._plan_of = (key, None, str(err))
        return self._plan_of[1], self._plan_of[2]

    def _open_all(self) -> None:
        self.studio.panel, self.studio.panel_scroll, self.refused = "template_all", 0, ""
        self.studio._rebuild()

    def _ticked(self, plan: ops.Plan) -> set[str]:
        """The settings that are ticked."""
        return {label for thing in _things(plan) if self._on(thing) for label in _labels(thing)}

    def _on(self, thing: Thing) -> bool:
        return not {_key(label) for label in _labels(thing)} & self.out

    def table(self, rows: Rows, width: int) -> None:
        studio, title = self.studio, self._title(str(self.template))
        plan, why = self._plan() if self._object() is not None else (None, "The one you came from isn't there any more.")
        rows.add(studio._button(f"< {_short(title, 24)}", self.leave, width=170))
        if plan is None or not plan.settings:
            rows.add(studio._label(why or SAME, color=C_WARN, size=10, width=width))
            return
        rows.add(studio._label(f"What this {title} has that the template hasn't", bold=True, size=11, width=width))
        things, ticked = _things(plan), self._ticked(plan)
        for thing in things:
            self._thing_rows(rows, plan, thing, width)
        self._keep_rows(rows, plan, things, ticked)
        for text in plan.notices():
            rows.add(studio._label(text, color=C_MUTED, size=9, width=width))
        follow = _objects(plan.follows, ticked)
        if follow:
            rows.add(studio._label(f"1 follows {title} and changes by itself." if follow == 1 else f"{follow} follow {title} and change by themselves.",
                                   color=C_MUTED, size=9, width=width))
        if _starting(self._entries()[plan.template][0]) and _another_look(ticked):
            rows.add(studio._label(f"Every {title} will look and act like this one.", color=C_WARN, size=9, width=width))
        self._said(rows, self.refused, width)
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._button("Change them", self._change_all, width=130, style=S_ACTIVE))
        row.add(studio._button("Leave it as it is", self.leave, width=130))
        rows.add(row)

    def _thing_rows(self, rows: Rows, plan: ops.Plan, thing: Thing, width: int) -> None:
        """One thing: its tick, what it was and is, how many change and how many keep their own."""
        studio, on = self.studio, self._on(thing)
        rows.add(studio._button(f"[{'x' if on else '  '}] {_short(thing.name, 36)}", partial(self._tick, thing), width=width,
                                style=S_ACTIVE if on else S_BUTTON))
        if thing.name == FIELDS["sprite"]:
            row = gui.UIBoxLayout(vertical=False, space_between=6)
            for n, value in enumerate((thing.settings[0].old, thing.settings[0].new)):
                space = gui.UISpace(width=32, height=32)
                if isinstance(value, str) and value:
                    studio._thumbs.append((space, str(studio.project.root / value)))
                row.add(space)
                if n == 0:
                    row.add(studio._label("->", color=C_MUTED))
            rows.add(row)
        change, keep = _objects(plan.changes, _labels(thing)), _objects(plan.keeps, _labels(thing))
        counts = _counts(change, keep) if change or keep or plan.follows else "only the template, and those placed later"
        words = self._was_is(thing)
        # (the count in brackets: "1.5 -> 2. 3 change" reads as 2.3)
        rows.add(studio._label(f"{words} ({counts})" if words else counts, color=C_MUTED, size=9, width=width))

    def _was_is(self, thing: Thing) -> str:
        """"10 -> 20", "Wolf Pelt x3 (was x1)", "3 lines -> 5 lines"; "" where the pictures say it."""
        if thing.name == TALK:
            talk = next((s for s in thing.settings if s.label == "Dialogue.dialogue"), None)
            was, now = ((s.get("nodes") if isinstance(s, dict) else None) for s in ((talk.old, talk.new) if talk is not None else (None, None)))
            lines = _lines(was), _lines(now)
            return "Other settings of the talk" if was == now else "Other words" if lines[0] == lines[1] else f"{lines[0]} -> {lines[1]}"
        came = next((s for s in thing.settings if s.label.startswith("+")), None)
        if came is not None and came.new is ops.MISSING:
            return "This one hasn't it any more"
        if came is not None:
            told = ", ".join(words for words in (self._told(s) for s in thing.settings if "." in s.label) if words)
            return ("The template doesn't have it yet" if came.old is ops.MISSING else "Changed") + (f": {_short(told, 120)}" if told else "")
        first = thing.settings[0]
        if first.label == "sprite":
            return ""
        was, now = _shown(first.old, first.label), _shown(first.new, first.label)
        if len(thing.settings) > 1 or was is None or now is None:
            return _short(self._rows_of(first.old, first.new), 160) or "Changed"
        return f"{_short(was, 40)} -> {_short(now, 40)}"

    def _told(self, setting: ops.Setting) -> str:
        """A setting that is new, in words: "Wolf Pelt x3", "Health 10"; "" where there are none."""
        behaviour, key = setting.label.split(".", 1)
        if key not in (behaviour_guide.guide(behaviour).basics or (key,)):
            return ""  # (under "More settings" in the tab)
        shown = _shown(setting.new)
        return self._rows_of(None, setting.new) or (f"{behaviour_guide.setting_label(behaviour, key)} {shown}" if shown else "")

    def _rows_of(self, old: Any, new: Any) -> str:
        """What changed in a list of items, gold or words, as the tabs show its rows: "Wolf Pelt x3 (was x1), 50 gold (was 5)"; "" where there are
        no words for a row."""
        if not isinstance(new, list) or not isinstance(old if isinstance(old, list) else [], list):
            return ""
        was, now = ([self._row_of(entry) for entry in rows] for rows in (old if isinstance(old, list) else [], new))
        if None in was or None in now:
            return ""
        before = {(name, n): held for n, (name, held) in _numbered([row for row in was if row])}
        out = []
        for n, (name, held) in _numbered([row for row in now if row]):
            had = before.pop((name, n), None)
            if had is None:
                out.append(_row_words(name, held) if old is None else f"+ {_row_words(name, held)}")
            elif had != held:
                out.append(f"{_row_words(name, held)} (was {had})")
        return ", ".join([*out, *(f"- {_row_words(name, held)}" for (name, _n), held in before.items())])

    def _row_of(self, entry: Any) -> tuple[str, str] | None:
        """One row of such a list: what it is ("": gold), and how much of it; None where there are no words for it."""
        name = self.studio.item_forms.name
        if isinstance(entry, str):
            return name(entry), ""
        stock = stock_of(entry) if isinstance(entry, dict) and "price" in entry else None
        if stock is not None:
            return name(stock[0]), f"for {stock[1]} gold" + (f", {stock[2]} left" if stock[2] is not None else "")
        held = _read(entry, CHEST) if isinstance(entry, dict) and not {"item_id", "gold", "chance"} & set(entry) else None
        if held is not None:
            return name(held[0]), f"x{held[1]}"
        drop = drop_of(entry)
        if drop is None:
            return None
        what, chance, low, high = drop
        often = f", {chance:g}% of the time" if chance != 100 else ""
        return ("", f"{what}{often}") if isinstance(what, int) else (name(what), f"x{low}{f' to {high}' if high != low else ''}{often}")

    def _keep_rows(self, rows: Rows, plan: ops.Plan, things: list[Thing], ticked: set[str]) -> None:
        """Everybody who keeps something of their own, by name."""
        studio, rooms = self.studio, {key: label for key, label, _path in self.studio.project.rooms()}
        kept: dict[tuple[str, str, str], str] = {}
        for thing in things:
            for spot in plan.keeps:
                if spot.setting in _labels(thing) & ticked:
                    alone = len(thing.settings) == 1 and thing.name != TALK
                    shown = (_shown(spot.own, spot.setting) or self._rows_of(None, spot.own)) if alone else ""
                    own = f": {_short(shown, 24)}" if shown else ""
                    kept[(spot.room, spot.entity_id, thing.name)] = f"{rooms.get(spot.room, spot.room)}: {spot.name}, {thing.name}{own}"
        if kept:
            rows.add(studio._label("Keep their own", bold=True, size=11))
        for text in kept.values():
            rows.add(LazyRow(16, partial(studio._label, _short(text, 60), size=9)))

    def _tick(self, thing: Thing) -> None:
        keys = {_key(label) for label in _labels(thing)}
        self.out = self.out | keys if self._on(thing) else self.out - keys
        self.refused = ""
        self.studio._rebuild()

    def _change_all(self) -> None:
        plan = self._plan()[0]
        if plan is None or self.source is None:
            return
        room, entity_id = self.source
        ticked = [s.label for s in plan.settings if s.label in self._ticked(plan)]
        if not ticked:
            self._refuse("Tick what they should all have.")
            return
        if len(plan.rooms()) >= MANY:  # (seconds: said before, on the screen)
            self.studio._say("One moment...")
            self.studio.window.dispatch_event("on_draw")
            self.studio.window.flip()
        why = self._run(lambda: self.studio.project.update_template(self.template, entity_id, room, ticked))
        if why:
            self._refuse(why)
            return
        names = ", ".join(thing.name for thing in _things(plan) if self._on(thing))
        change, keep = _objects(plan.changes, set(ticked)), _objects(plan.keeps, set(ticked))
        rooms = len({s.room for s in plan.changes if s.setting in ticked})
        self.studio.panel, self.studio.panel_scroll = "template", 0
        where = f" in {rooms} room{'' if rooms == 1 else 's'}" if change else ""
        self.studio._after_change(f"{plan.title}: {names}. {change} changed{where}{f', {_keep(keep)}' if keep else ''}.")


def _name(entry: Doc) -> str:
    return str(entry.get("display_name") or entry.get("id"))


def _picture(entry: Doc) -> str:
    entity = entry.get("entity")
    found = entity.get("sprite") if isinstance(entity, dict) else None
    return found if isinstance(found, str) else ""


def _made_from(entity: Doc) -> str | None:
    """The id of the template an object follows, or is a copy of."""
    return next((entity[key] for key in ("prefab_id", "placed_from") if isinstance(entity.get(key), str) and entity[key]), None)


def _starting(entry: Doc) -> bool:
    """Whether a template is one of the pieces a project starts with (Person, Sign...), not one made from an object (``make_template``)."""
    metadata = entry.get("metadata")
    return not (isinstance(metadata, dict) and metadata.get("author") == "project")


def _another_look(labels: set[str]) -> bool:
    """Whether these settings make something else of it: its picture, or what it does."""
    return any(label == "sprite" or label.startswith("+") for label in labels)


def _labels(thing: Thing) -> set[str]:
    return {s.label for s in thing.settings}


def _objects(spots: list[ops.Spot], labels: set[str]) -> int:
    return len({(s.room, s.entity_id) for s in spots if s.setting in labels})


def _keep(n: int) -> str:
    return "1 keeps its own" if n == 1 else f"{n} keep their own"


def _counts(change: int, keep: int) -> str:
    """"5 change, 2 keep their own"."""
    return ("1 changes" if change == 1 else f"{change} change") + (f", {_keep(keep)}" if keep else "")


def _things(plan: ops.Plan) -> list[Thing]:
    """The plan's settings as a person names them: a whole behaviour that came or went is one thing, so are the talk and the animation."""
    whole = {s.label[1:] for s in plan.settings if s.label.startswith("+")}
    called = [behaviour_guide.setting_label(*s.label.split(".", 1)) for s in plan.settings if "." in s.label]
    found: dict[str, Thing] = {}
    for setting in plan.settings:
        behaviour, _dot, key = setting.label.lstrip("+").partition(".")
        if behaviour in TOGETHER:
            name = TOGETHER[behaviour]
        elif behaviour in whole:
            name = behaviour_guide.guide(behaviour).label
        elif key:
            name = behaviour_guide.setting_label(behaviour, key)
            if called.count(name) > 1:  # (two called "Speed": which is which)
                name = f"{behaviour_guide.guide(behaviour).label}: {name}"
        else:
            name = FIELDS.get(behaviour) or behaviour_guide.humanize(behaviour)
        found.setdefault(name, Thing(name)).settings.append(setting)
    return list(found.values())


def _numbered(rows: list[tuple[str, str]]) -> list[tuple[int, tuple[str, str]]]:
    """Each row with its number among those of its name (two lots of gold are two rows)."""
    return [(sum(1 for other, _held in rows[:n] if other == row[0]), row) for n, row in enumerate(rows)]


def _row_words(name: str, held: str) -> str:
    """"Wolf Pelt x3", "50 gold"."""
    amount, comma, rest = held.partition(",")
    return f"{name} {held}".strip() if name else f"{amount} gold{comma}{rest}"


def _lines(nodes: Any) -> str:
    n = len(nodes) if isinstance(nodes, (dict, list)) else 0
    return f"{n} line{'' if n == 1 else 's'}"


def _key(label: str) -> str:
    """What a tick is remembered by: the talk and the animation as one, else the setting."""
    return TOGETHER.get(label.lstrip("+").partition(".")[0], label)


def _shown(value: Any, label: str = "") -> str | None:
    """A setting's value in words; None: there are none for it (a list, an object)."""
    if value is ops.MISSING:
        value = UNSAID.get(label)
    if value is None or value == "":
        return "nothing"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float):
        return f"{value:.10g}"
    return str(value) if isinstance(value, (str, int)) else None
