"""Mesh Studio's quests, made and changed without the file: the Quests panel (``open_quests``, from the Objects tools), and
the "Quest" row of a conversation's answer.

One list (``picker``, the right panel "quest_pick": search as you type, Enter takes the first) serves the quests, the answers
of every conversation, who can be defeated, and what an answer may do for a quest. A quest's form (the panel "quest") has its
title, how it starts, its steps (one open at a time: its title, what the log says, what finishes it), and what it pays.
"Bring me something..." (the panel "errand") asks who wants what and what they give for it, and makes the quest and the talk.

An answer that starts a quest or finishes a step is linked (``Project.link_answer``): the same link is made from the quest
and from the conversation. Every edit is ``Project``'s ``add_quest``, ``set_quest``, ``remove_quest``, ``link_answer`` or
``set_step_done``, ``add_errand`` (what an AI's edits run), one undo step, also where a room and the quests change together.
What the file holds in a way a form can't show is named and kept; quests packs bring are shown and not changed.

Owned by the Studio (``Studio.quest_forms``); the Studio members it uses are pinned in ``tests/test_studio_units.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from engine import project_ops as ops
from engine.player_identity import is_player_payload
from engine.prefabs import with_prefab
from engine.project_data import QUESTS
from engine.studio_inspector import LazyRow, _short
from engine.studio_ui import C_ERROR, C_MUTED, C_WARN, S_ACTIVE, S_BUTTON, S_DANGER, gui

if TYPE_CHECKING:
    from engine.studio import Studio
    from engine.studio_inspector import Rows

Doc = dict[str, Any]
LABEL_W = 84
IN_FILE = "made in the file, kept as it is"
SHOWN = {"id", "title", "description", "stages", "reward", "auto_start", "start_flags"}  # the form's own fields
EMPTY = "No quests yet. A quest is a job with steps: somebody gives it, the player does it, the log keeps track."
NO_ANSWERS = "Nobody has an answer to give yet: select a person, open Dialogue, and add a choice to a line."


@dataclass(frozen=True)
class Option:
    """One line of the list: what it says, what a click does (None: it can't be chosen, and ``note`` says why)."""
    text: str
    act: Callable[[], object] | None
    note: str = ""


@dataclass(frozen=True)
class Answer:
    """One answer of a conversation, and where it is (``Project.conversation_answers``)."""
    room: str
    where: str
    entity_id: str
    who: str
    node_id: str
    index: int
    text: str
    id: str | None = None


class QuestForms:
    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self.pick: Doc | None = None  # the list: {"title", "options": makes them, "back": panel, "scroll", "new", "empty"}
        self.query = ""
        self.new: Doc | None = None  # the quest being made: {"title", "step", "why", "link": the answer that is to start it}
        self.errand: Doc | None = None  # "Bring me something" being filled in: {"who", "item", "count", "give", "gold", "why"}
        self.quest: str | None = None  # the quest whose form is open (its id), and the pack it is from
        self.pack: str | None = None
        self.step: int | None = None  # its open step
        self.flag_step = False  # "A flag is set" was clicked for that step, and no flag is chosen yet
        # A question: where it is asked, its words, what yes says and does, and the project it was asked about (``revision``).
        self.asking: tuple[str, str, str, Callable[[], object], int] | None = None
        self.refused: tuple[str, str, int] | None = None  # why something wasn't done: where, the words, the ``revision``
        self.note: tuple[str, str, int] | None = None  # what the last change said about itself, likewise
        self.last: tuple[str, int] = ("", 0)  # what the quests were searched for and scrolled to when one was opened
        self._shown: tuple[Rows, int, int] | None = None
        self._answers_of: tuple[int, list[Answer]] | None = None

    # ---------------------------------------------------------------- what the project has
    def _doc(self) -> tuple[Doc, str]:
        """The project's quests, and why there are none when the file can't be read."""
        try:
            return self.studio.project.data_document(QUESTS), ""
        except ops.OpError as err:
            return {}, str(err)

    def _own(self) -> list[tuple[str, Doc]]:
        return [(qid, entry) for qid, _key, entry in ops.quests_of(self._doc()[0])]

    def _title(self, qid: str) -> str:
        return next((_words(entry.get("title")) or qid for q, entry in self._own() if q == qid), qid)

    def _answers(self) -> list[Answer]:
        """Every answer of every person's conversation, room by room (read again only after an edit)."""
        revision = self.studio.project.revision
        if self._answers_of is None or self._answers_of[0] != revision:
            self._answers_of = (revision, [Answer(**row) for row in self.studio.project.conversation_answers()])
        return self._answers_of[1]

    def _answer(self, choice_id: str) -> Answer | None:
        return next((a for a in self._answers() if a.id == choice_id), None)

    def _said(self, choice_id: str) -> str:
        answer = self._answer(choice_id)
        return _spoken(answer) if answer is not None else "An answer that isn't in any room"

    def _beaten(self) -> dict[str, list[str]]:
        """Who can be defeated (has health, isn't the player), by name: the rooms, one for each."""
        found: dict[str, list[str]] = {}
        project = self.studio.project
        unread = project.unreadable_rooms()
        for key, label, _path in project.rooms():
            for entity in ops.entities(project.scene(key)) if key not in unread else ():
                view = with_prefab(entity)
                if "Health" in ops.entity_behaviours(view) and not is_player_payload(view) and str(view.get("name") or "").strip():
                    found.setdefault(str(view["name"]), []).append(label)
        return dict(sorted(found.items(), key=lambda pair: pair[0].casefold()))

    # ---------------------------------------------------------------- the list
    def _open_list(self, title: str, options: Callable[[], list[Option]], *, empty: str = "Nothing here yet.",
                   new: Callable[[], object] | None = None) -> None:
        studio = self.studio
        self.pick = {"title": title, "options": options, "empty": empty, "new": new, "back": studio.panel, "scroll": studio.panel_scroll}
        self.query, self.new = "", None
        studio.panel, studio.panel_scroll, studio._focus_after_build = "quest_pick", 0, "quest_search"
        studio._rebuild()
        studio._say("Click one, or type its name and press Enter for the first one listed. Esc goes back.")

    def listing(self) -> bool:
        """Whether the list open is the Quests panel's own."""
        return self.studio.panel == "quest_pick" and (self.pick or {}).get("options") == self._quest_options

    def _back(self) -> None:
        pick, self.pick, self.new = self.pick or {"back": "inspect", "scroll": 0}, None, None
        self.studio.panel, self.studio.panel_scroll = pick["back"], pick["scroll"]

    def leave(self) -> None:
        """Cancel, or Esc: out of a question, of the new quest, of the list; out of a quest, back to the list."""
        self.asking, asked = None, self.asking
        if asked is not None and asked[4] == self.studio.project.revision:
            pass
        elif self.studio.panel in ("quest", "errand"):
            self._list_again()
            return
        elif self.new is not None:
            self.new, self.studio._focus_after_build = None, "quest_search"
        else:
            self._back()
        self.studio._rebuild()

    def _take(self, option: Option) -> None:
        if self.listing():
            self.last = (self.query, self.studio.panel_scroll)
        self._back()
        if option.act is not None:
            option.act()

    def take_first(self) -> None:
        """Enter in the search box: the first one that can be chosen, once something was searched for."""
        first = next((o for o in self._matches() if o.act is not None), None)
        if self.query.strip() and first is not None:
            self._take(first)

    def _matches(self) -> list[Option]:
        query = " ".join(self.query.split()).casefold()
        options: list[Option] = (self.pick or {"options": list})["options"]()
        return [o for o in options if query in o.text.casefold()]

    def picker(self, rows: Rows, width: int) -> None:
        studio, pick = self.studio, self.pick or {}
        rows.add(studio._label("New quest" if self.new is not None else str(pick.get("title", "Quests")), bold=True, size=12, width=width))
        if self.new is not None:
            self._new_quest(rows, self.new, width)
            return
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        if pick.get("new") is not None:
            row.add(studio._button("+ New quest", pick["new"], width=130))
        row.add(studio._button("Close" if self.listing() else "Cancel", self.leave, width=80))
        rows.add(row)
        if self.listing():
            rows.add(studio._button("Bring me something...", self._open_errand, width=width))
        search = studio._field(self.query, lambda text: None, width=width - 54, key="quest_search")
        search.on_change = lambda _event: self._search(search.text)
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._label("Search", color=C_MUTED, size=10, width=50))
        row.add(search)
        rows.add(row)
        self._shown = (rows, len(rows.items), width)
        self._fill(rows, width)

    def _fill(self, rows: Rows, width: int) -> None:
        found, why = self._matches(), self._doc()[1]
        if why:
            rows.add(self.studio._label(why, color=C_ERROR, size=10, width=width))
        elif not found:
            query = " ".join(self.query.split())
            rows.add(self.studio._label("Nothing is called that." if query else str((self.pick or {}).get("empty")), color=C_MUTED,
                                        size=10, width=width))
            if query and (self.pick or {}).get("new") is not None:
                rows.add(self.studio._button(f"+ Make \"{_short(query, 24)}\"", (self.pick or {})["new"], width=width, style=S_ACTIVE))
        for option in found:
            rows.add(LazyRow(48 if option.note else 28, partial(self._line, option, width)))

    def _line(self, option: Option, width: int) -> Any:
        box = gui.UIBoxLayout(vertical=True, align="left", space_between=2)
        box.add(self.studio._button(_short(option.text, 44), partial(self._take, option), width=width, disabled=option.act is None))
        if option.note:
            box.add(self.studio._label(_short(option.note, 62), color=C_MUTED, size=9))
        return box

    def _search(self, text: str) -> None:
        """What is typed narrows the list at once: only its lines are made again, the box stays the one typed in."""
        studio, self.query = self.studio, text
        if self._shown is None:
            return
        rows, start, width = self._shown
        del rows.items[start:]
        self._fill(rows, width)
        studio.panel_scroll = 0
        field = studio._focusable["quest_search"]
        at = field.caret.position
        if studio._rewindow("right"):
            field.activate()
            field.caret.position = at
        else:
            studio._focus_after_build = "quest_search"
            studio._rebuild()

    # ---------------------------------------------------------------- the quests
    def _quest_options(self) -> list[Option]:
        own = self._own()
        titles = [(_words(entry.get("title")) or qid) for qid, entry in own]
        lines = [Option(f"{title} ({qid})" if titles.count(title) > 1 else title, partial(self.open_quest, qid))
                 for (qid, _entry), title in zip(own, titles, strict=True)]
        lines.sort(key=lambda o: o.text.casefold())
        for pack, doc in self.studio.project.pack_quests():
            lines += [Option(f"{_words(entry.get('title')) or qid} (from the pack {pack})", partial(self.open_quest, qid, pack))
                      for qid, _key, entry in ops.quests_of(doc)]
        return lines

    def open_quests(self) -> None:
        """The Quests button: every quest, or (it is a switch, as Items is) closed again."""
        if self.listing() or self.studio.panel in ("quest", "errand"):
            self.pick = None
            self._back()
            self.studio._rebuild()
            return
        self._list_quests()

    def _list_quests(self) -> None:
        self._open_list("Quests", self._quest_options, empty=EMPTY, new=self._open_new)
        if self.pick is not None:
            self.pick["back"], self.pick["scroll"] = "inspect", 0
        self.studio._say("Click a quest to change it. Esc closes the list.")

    def _list_again(self) -> None:
        query, scroll = self.last
        self._list_quests()
        self.query, self.studio.panel_scroll, self.studio._focus_after_build = query, scroll, "quest_search"
        self.studio._rebuild()

    def open_quest(self, qid: str, pack: str | None = None) -> None:
        self.quest, self.pack, self.step, self.flag_step = qid, pack, None, False
        self.asking, self.refused, self.note = None, None, None
        self.studio.panel, self.studio.panel_scroll = "quest", 0
        self.studio._rebuild()

    def _open_new(self, link: Answer | None = None) -> None:
        self.new = {"title": " ".join(self.query.split()), "step": "", "why": "", "link": link}
        self.studio.panel_scroll, self.studio._focus_after_build = 0, "quest_title"
        self.studio._rebuild()
        self.studio._say("Give it a title, say what the first step is, then click Make it. Esc goes back.")

    def _new_quest(self, rows: Rows, form: Doc, width: int) -> None:
        studio = self.studio
        rows.add(studio._label("Title", color=C_MUTED))
        rows.add(studio._field(form["title"], partial(self._typed_in, form, "title"), width=width, key="quest_title"))
        rows.add(studio._label("The first step (like: Bring the pelts)", color=C_MUTED))
        rows.add(studio._field(form["step"], partial(self._typed_in, form, "step"), width=width, key="quest_first_step"))
        if form["why"]:
            rows.anchor("refused")
            rows.add(studio._label(form["why"], color=C_ERROR, size=9, width=width))
        rows.add(studio._label(f"It starts when the player gives this answer: \"{_short(form['link'].text, 60)}\"." if form["link"] else
                               "It starts with an answer you choose next.", color=C_MUTED, size=9, width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("Make it", self._make, width=110, style=S_ACTIVE))
        row.add(studio._button("Back", self.leave, width=80))
        rows.add(row)

    def _make(self) -> None:
        """Make the quest (and link the answer it was made for): all or nothing, one undo step."""
        studio, form = self.studio, self.new
        if form is None:
            return
        made: list[str] = []

        def make() -> None:
            if not form["title"].strip():
                raise ops.OpError("A quest needs a title.")
            if not form["step"].strip():
                raise ops.OpError("Say what the first step is: what the player has to do.")
            made.append(studio.project.add_quest(form["title"], steps=[form["step"]]))
            if form["link"] is not None:
                self._link(form["link"], made[0], "start")

        why = self._run(make)
        if why:
            form["why"], studio._scroll_to = why, "refused"
            studio._rebuild()
            studio._say(why, ok=False)
            return
        self._back()
        if form["link"] is None:
            self.open_quest(made[0])
        else:
            self.note = (_at(form["link"]), self.note[1], self.note[2]) if self.note else None
        studio._after_change(f"New quest: {self._title(made[0])}.")

    # ---------------------------------------------------------------- "Bring me something"
    def _people(self) -> list[Answer]:
        """Everybody who can ask for something: they talk already, or are a person."""
        project, found = self.studio.project, []
        unread = project.unreadable_rooms()
        for key, label, _path in project.rooms():
            for entity in ops.entities(project.scene(key)) if key not in unread else ():
                view = with_prefab(entity)
                if view.get("tag") == "npc" or "Dialogue" in ops.entity_behaviours(view):
                    found.append(Answer(key, label, str(entity.get("id")), str(view.get("name") or "somebody"), "", 0, ""))
        return found

    def _open_errand(self) -> None:
        self.last, self.pick = (self.query, self.studio.panel_scroll), None
        here = (self.studio.project.current, self.studio.selected)
        self.errand = {"who": next((p for p in self._people() if (p.room, p.entity_id) == here), None), "item": None, "count": "1", "give": None,
                       "gold": "", "why": ""}
        self.studio.panel, self.studio.panel_scroll = "errand", 0
        self.studio._rebuild()
        self.studio._say("Say who asks for what, then click Make it. Esc goes back.")

    def errand_form(self, rows: Rows, width: int) -> None:
        studio, form = self.studio, self.errand or {}
        rows.add(studio._label("Bring me something", bold=True, size=12, width=width))
        rows.add(studio._label("Somebody asks for a thing and gives something for it. Mesh makes the quest and the talk; the words are yours to "
                               "change.", color=C_MUTED, size=9, width=width))
        who = form.get("who")
        self._pair(rows, "Who asks", f"{who.who}, {who.where}" if who else "Choose...", self._choose_who, width, None, active=not who)
        for label, key in (("Wants", "item"), ("Gives", "give")):
            held = form.get(key)
            self._pair(rows, label, studio.item_forms.name(held) if held else "Choose..." if key == "item" else "+ Item", partial(self._choose_thing, key),
                       width, partial(self._fill_in, give=None) if held and key == "give" else None, active=key == "item" and not held)
            box, words = ("count", "How many") if key == "item" else ("gold", "and gold")
            line = gui.UIBoxLayout(vertical=False, space_between=4)
            line.add(studio._label(words, color=C_MUTED, size=10, width=LABEL_W))
            line.add(studio._field(str(form.get(box, "")), partial(self._typed_in, form, box), width=80, key=f"errand_{box}", number=True))
            rows.add(line)
        if form.get("why"):
            rows.anchor("refused")
            rows.add(studio._label(form["why"], color=C_ERROR, size=9, width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("Make it", self._make_errand, width=110, style=S_ACTIVE))
        row.add(studio._button("Back", self.leave, width=80))
        rows.add(row)

    def _typed_in(self, form: Doc, box: str, text: str) -> None:
        """A box of a form that is only made at "Make it": why it wasn't made goes as soon as something else is typed."""
        said = form["why"]
        form.update({box: text, "why": ""})
        if said:
            self.studio._rebuild()
            self.studio._say("Changed. Click Make it when it is all there.")

    def _fill_in(self, **chosen: Any) -> bool:
        if self.errand is not None:
            self.errand.update(chosen, why="")
        self.studio._rebuild()
        return True

    def _choose_who(self) -> None:
        self._open_list("Who asks for it?", lambda: [Option(f"{p.who}, {p.where}", partial(self._fill_in, who=p)) for p in self._people()],
                        empty="Nobody is there yet: put a person in a room first (Objects, Person).")

    def _choose_thing(self, key: str) -> None:
        self.studio.item_forms.open_picker("What do they want?" if key == "item" else "What do they give for it?",
                                           lambda item: self._fill_in(**{key: item}))

    def _make_errand(self) -> None:
        """The quest and the talk, one undo step; what can't work is said, and the form stays."""
        studio, form = self.studio, self.errand
        if form is None:
            return
        made: list[str] = []

        def number(box: str, words: str) -> int:
            try:
                return int(form[box].strip() or 0)
            except ValueError:
                raise ops.OpError(f"{words} must be a whole number, like 5.") from None

        def make() -> None:
            who = form["who"]
            if who is None:
                raise ops.OpError("Choose who asks for it.")
            if form["item"] is None:
                raise ops.OpError("Choose what they want.")
            made.append(studio.project.add_errand(who.entity_id, form["item"], number("count", "How many"), form["give"],
                                                  gold=number("gold", "Gold"), room=who.room))

        why = self._run(make)
        if why:
            form["why"], studio._scroll_to = why, "refused"
            studio._rebuild()
            studio._say(why, ok=False)
            return
        note = self.note
        self.open_quest(made[0])
        self.errand, self.note = None, note
        studio._after_change(f"{form['who'].who} asks for it now. Go to this answer: there the words are yours to change.")

    # ---------------------------------------------------------------- edits
    def _run(self, change: Callable[[], object]) -> str:
        """``change`` (operations of the project) as one undo step; why it was refused, or ``""``. What the operations say
        about what they did is kept for the panel (``note``)."""
        project = self.studio.project
        project.take_notices()
        try:
            with project.transaction():
                change()
        except ops.OpError as err:
            project.take_notices()
            return str(err)
        said = " ".join(project.take_notices())
        self.note = ("quest", said, project.revision) if said else None
        return ""

    def _change(self, at: str, said: str, change: Callable[[], object]) -> bool:
        """An edit asked for at ``at`` (a part of the form, or an answer's row): why it was refused is said there."""
        self.asking, self.refused = None, None
        why = self._run(change)
        if why:
            self._refuse(at, why)
            return False
        if self.note is not None and at.startswith("answer "):
            self.note = (at, self.note[1], self.note[2])
        self.studio._after_change(said)
        return True

    def _typed(self, change: Callable[[], object], said: str = "Quest changed.") -> None:
        """What was typed in a box: refused, the box keeps it and the panel says why beside it (``Studio._flush_fields``)."""
        self.asking, self.refused = None, None
        why = self._run(change)
        if why:
            self.studio._say(why, ok=False)
        else:
            self.studio._after_change(said)

    def _set(self, **fields: Any) -> None:
        self._typed(lambda: self.studio.project.set_quest(str(self.quest), **fields))

    def _refuse(self, at: str, why: str) -> None:
        self.refused, self.studio._scroll_to = (at, why, self.studio.project.revision), "refused"
        self.studio._rebuild()
        self.studio._say(why, ok=False)

    def _ask(self, at: str, words: str, yes: str, act: Callable[[], object]) -> None:
        self.asking, self.refused, self.studio._scroll_to = (at, words, yes, act, self.studio.project.revision), None, "refused"
        self.studio._rebuild()

    def _link(self, answer: Answer, quest: str, step: str, own_id: bool = False) -> None:
        self.studio.project.link_answer(answer.entity_id, answer.node_id, answer.index, quest, step, answer.room, own_id)

    def _linking(self, at: str, answer: Answer, said: str, change: Callable[[bool], object]) -> None:
        """Link an answer (``change``, told whether it needs an id of its own). One that quests can't tell from another
        person's (both have one id, and a quest listens to it) asks first whether to make it its own."""
        project = self.studio.project
        others = project.answers_sharing(answer.id, answer.room, answer.entity_id) if answer.id in project.listened_answers() else []
        if answer.id and others:
            waiting = " and ".join(ops.quests_listening(self._doc()[0], answer.id))
            self._ask(at, f"For quests this is the same answer as {'; '.join(others)}, and {waiting} waits for it. Make this one an answer "
                      f"of its own? {waiting} then waits for the other only.", "Make it its own", partial(self._change, at, said, partial(change, True)))
        else:
            self._change(at, said, partial(change, False))

    def _entry(self) -> Doc | None:
        """The open quest as the project has it now."""
        if self.pack is None:
            return next((entry for qid, entry in self._own() if qid == self.quest), None)
        return next((entry for pack, doc in self.studio.project.pack_quests() if pack == self.pack
                     for qid, _key, entry in ops.quests_of(doc) if qid == self.quest), None)

    def _stages(self) -> list[Doc]:
        return _steps_of(self._entry() or {})

    def _step_at(self, index: int) -> Doc:
        stages = self._stages()
        if index >= len(stages):
            raise ops.OpError("That step isn't there any more.")
        return stages[index]

    def _write_steps(self, order: list[Doc], changes: dict[int, Doc] | None = None) -> None:
        """The steps in this order (``_stages`` as they are now), each as it is but for ``changes`` (by its place in ``order``;
        None takes a field away). What starts the quest is the first step's: another first step takes it over."""
        if not order:
            raise ops.OpError("A quest needs at least one step: add another first, or delete the quest.")
        before, specs = self._stages(), [_same(s) for s in order]
        for i, change in (changes or {}).items():
            specs[i].update(change)
        if before and order[0] is not before[0]:
            key, trigger = ops.trigger_of(before[0], starts=True)
            own = ops.trigger_of(order[0], starts=True)[1]
            if trigger and (own or not ops.is_link(trigger)):
                odd = before[0] if not ops.is_link(trigger) else order[0]
                raise ops.OpError(f"'{_words(odd.get('title'))}' starts in a way of its own ({IN_FILE}), so another step can't be the first.")
            if trigger:
                specs[0]["start_on_event"] = trigger
                for i, stage in enumerate(order):
                    if stage is before[0]:
                        specs[i][key] = None
        self.studio.project.set_quest(str(self.quest), steps=specs)

    # ---------------------------------------------------------------- the form
    def form(self, rows: Rows, width: int) -> None:
        studio, entry, why = self.studio, self._entry(), self._doc()[1]
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        row.add(studio._button("< Quests", self._list_again, width=100))
        rows.add(row)
        if entry is None:
            rows.add(studio._label(why or "This quest isn't there (it was undone, or deleted).", color=C_ERROR if why else C_MUTED, size=10,
                                   width=width))
            return
        if self.pack is not None:
            self._read_only(rows, entry, width)
            return
        self._noted(rows, "quest", width)
        self._box(rows, "Title", "called", _words(entry.get("title")) or str(self.quest), lambda text: self._set(title=text), width)
        for text in studio.project.quest_warnings(self.quest):
            rows.add(studio._label(text, color=C_WARN, size=9, width=width))
        uses = list(dict.fromkeys(u["place"] for u in studio.project.quest_uses(unread=True, linked=False) if u["quest"] == self.quest))
        self._start_rows(rows, entry, width)
        self._step_rows(rows, entry, width)
        self._pay_rows(rows, entry, width)
        rows.add(gui.UISpace(height=4))
        rows.add(studio._button("Delete", self._delete, width=80, style=S_DANGER))
        self._answer_to(rows, "delete", width)
        if uses:
            rows.add(studio._label("Used in", color=C_MUTED, size=10))
            for place in uses:
                rows.add(studio._label(f"  {place}", size=9, width=width))
        more = studio.expanded == "quest_more"
        rows.add(studio._button(("v" if more else ">") + " More", partial(studio._toggle_expand, "quest_more"), width=width))
        if more:
            self._more(rows, entry, width)

    def _noted(self, rows: Rows, at: str, width: int) -> None:
        """What the last change said about itself, where it was made, until the next one."""
        if self.note is not None and self.note[0] == at and self.note[2] == self.studio.project.revision:
            rows.add(self.studio._label(self.note[1], color=C_WARN, size=9, width=width))

    def _box(self, rows: Rows, label: str, key: str, text: str, commit: Callable[[str], object], width: int, wide: int = 0,
             number: bool = False) -> None:
        line = gui.UIBoxLayout(vertical=False, space_between=4)
        line.add(self.studio._label(label, color=C_MUTED, size=10, width=LABEL_W))
        line.add(self.studio._field(text, commit, width=wide or width - LABEL_W - 4, key=f"quest_{key}", number=number))
        rows.add(line)
        self._beside(rows, f"quest_{key}", width)

    def _beside(self, rows: Rows, key: str, width: int) -> None:
        why = self.studio.why_refused(key)
        if why:
            rows.anchor("refused")
            rows.add(self.studio._label(why, color=C_ERROR, size=9, width=width))

    def _answer_to(self, rows: Rows, at: str, width: int) -> None:
        """Under what was clicked: the question it asks first, or why it wasn't done."""
        studio = self.studio
        if self.refused is not None and self.refused[0] == at and self.refused[2] == studio.project.revision:
            rows.anchor("refused")
            rows.add(studio._label(self.refused[1], color=C_ERROR, size=9, width=width))
        if self.asking is not None and self.asking[0] == at and self.asking[4] == studio.project.revision:
            rows.add(studio._label(self.asking[1], color=C_WARN, size=9, width=width))
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            row.add(studio._button(self.asking[2], self.asking[3], width=130, style=S_DANGER))
            row.add(studio._button("Leave it as it is", self.leave, width=130))
            rows.anchor("refused")
            rows.add(row)

    def _pair(self, rows: Rows, label: str, text: str, pick: Callable[[], object], width: int, remove: Callable[[], object] | None,
              *, active: bool = False) -> None:
        """What is chosen (a click chooses another; one too long for its button is said in full below), and the bin."""
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(self.studio._label(label, color=C_MUTED, size=10, width=LABEL_W))
        row.add(self.studio._button(_short(text, 28), pick, width=width - LABEL_W - 4 - (34 if remove else 0),
                                    style=S_ACTIVE if active else S_BUTTON))
        if remove is not None:
            row.add(self.studio._button("", remove, width=30, style=S_DANGER, icon="trash-2"))
        rows.add(row)
        if len(text) > 28:
            rows.add(self.studio._label(text, color=C_MUTED, size=9, width=width))

    # ---------------------------------------------------------------- how it starts
    def _linked(self, rows: Rows, choice_id: str, pick: Callable[[], object], width: int, remove: Callable[[], object]) -> None:
        """The answer linked to the quest, and the way to it."""
        self._pair(rows, "  Answer", self._said(choice_id), pick, width, remove)
        answer = self._answer(choice_id)
        if answer is not None:
            rows.add(self.studio._button("Go to this answer", partial(self._go, answer), width=150))

    def _go(self, answer: Answer) -> None:
        """To the answer itself: its room, its person, its line in the conversation."""
        studio = self.studio
        if answer.room != studio.project.current:
            studio.switch_room(answer.room)
            if answer.room != studio.project.current:  # (its file is damaged: it said so)
                return
        studio.select(None)
        studio.select(answer.entity_id)
        studio.tab, studio.dlg_line, studio.dlg_choice, studio._scroll_to = "dialogue", answer.node_id, answer.index, "line_editor"
        studio._rebuild()

    def _start_rows(self, rows: Rows, entry: Doc, width: int) -> None:
        studio, stages = self.studio, self._stages()
        rows.add(studio._label("Starts", bold=True, size=11))
        trigger = ops.trigger_of(stages[0], starts=True)[1] if stages else None
        if trigger and not ops.is_link(trigger):
            rows.add(studio._label(f"In a way {IN_FILE}{_kind(trigger)}.", color=C_WARN, size=9, width=width))
            return
        with_game = ops.start_of(entry) == "game"
        row, half = gui.UIBoxLayout(vertical=False, space_between=4), (width - 4) // 2
        row.add(studio._button("With an answer", partial(self._start_with_answer, with_game), width=half,
                               style=S_BUTTON if with_game else S_ACTIVE))
        row.add(studio._button("As the game starts", partial(self._start_with_game, with_game), width=half,
                               style=S_ACTIVE if with_game else S_BUTTON))
        rows.add(row)
        if trigger:
            self._linked(rows, trigger["payload"]["choice_id"], self._choose_start, width, self._unlink_start)
        elif not with_game:
            self._pair(rows, "  Answer", "Choose the answer...", self._choose_start, width, None, active=True)
        self._answer_to(rows, "start", width)

    def _choose_start(self) -> None:
        self._open_list("Which answer starts it?", partial(self._answer_options, True, self._start_by), empty=NO_ANSWERS)

    def _start_by(self, answer: Answer) -> None:
        self._linking("start", answer, f"It starts with {_spoken(answer)}.", lambda own: self._link(answer, str(self.quest), "start", own))

    def _start_with_answer(self, with_game: bool) -> None:
        if with_game:
            self._change("start", "It starts with an answer: choose which.",
                         lambda: self.studio.project.set_quest(str(self.quest), start="answer"))

    def _start_with_game(self, with_game: bool) -> None:
        if with_game:
            return
        gone = self._starter()

        def change() -> None:
            if gone:
                self.studio.project.set_step_done(str(self.quest), "start")
            self.studio.project.set_quest(str(self.quest), start="game")

        self._change("start", f"It starts as the game starts.{gone}", change)

    def _starter(self) -> str:
        """That the answer linked to the quest's start no longer starts it, in words ("": none is)."""
        linked = next((cid for _step, starts, cid in ops.linked_answers(self._entry() or {}) if starts), None)
        return f" {self._said(linked)} no longer starts it." if linked else ""

    def _unlink_start(self) -> None:
        self._change("start", self._starter().strip(), lambda: self.studio.project.set_step_done(str(self.quest), "start"))

    def _answer_options(self, starts: bool, act: Callable[[Answer], object]) -> list[Option]:
        """Every answer there is; one a quest listens to already says for what (choosing it takes it from there)."""
        doc, out, stages = self._doc()[0], [], self._stages()
        at = 0 if starts else self.step or 0
        here = (self.quest, str(stages[at].get("id") or "") if at < len(stages) else "", starts)
        for answer in self._answers():
            links = ops.links_of(doc, answer.id)
            if here in links:
                out.append(Option(_spoken(answer), None, "It does already."))
            else:
                words = ", ".join(self._link_words(link) for link in links)
                out.append(Option(_spoken(answer), partial(act, answer), f"Now it {words}: that ends if you choose it." if words else ""))
        return out

    def _link_words(self, link: tuple[str, str, bool]) -> str:
        qid, sid, starts = link
        if starts:
            return f"starts {self._title(qid)}"
        entry = next((e for q, e in self._own() if q == qid), {})
        return f"finishes {next((_words(s.get('title')) for s in _steps_of(entry) if s.get('id') == sid), sid)} ({self._title(qid)})"

    # ---------------------------------------------------------------- the steps
    def _step_rows(self, rows: Rows, entry: Doc, width: int) -> None:
        studio, stages, raw = self.studio, self._stages(), entry.get("stages")
        rows.add(studio._label("Steps, one after the other", bold=True, size=11))
        if "stages" in entry and not isinstance(raw, list):
            rows.add(studio._label(f"They are {IN_FILE}.", color=C_WARN, size=9, width=width))
            return
        if isinstance(raw, list) and len(stages) < len(raw):
            rows.add(studio._label(f"{len(raw) - len(stages)} more {IN_FILE}: the steps can't be changed here until that is put right in "
                                   "the file.", color=C_WARN, size=9, width=width))
        for i, stage in enumerate(stages):
            title = _words(stage.get("title")) or f"Step {i + 1}"
            if i == self.step:
                rows.anchor("quest_step")
            rows.add(studio._button(f"{i + 1}. {_short(title, 24)} ({_short(self._done_words(stage), 20)})", partial(self._open_step, i),
                                    width=width, style=S_ACTIVE if i == self.step else S_BUTTON))
            if i == self.step:
                self._step(rows, i, stage, width)
        rows.add(studio._button("+ Step", self._add_step, width=100))
        self._answer_to(rows, "steps", width)

    def _open_step(self, index: int) -> None:
        self.step, self.flag_step, self.asking, self.refused = None if self.step == index else index, False, None, None
        self.studio._scroll_to = "quest_step"
        self.studio._rebuild()

    def _add_step(self) -> None:
        stages = self._stages()
        if self._change("steps", "A new step: say what the player has to do.", lambda: self.studio.project.set_quest(
                str(self.quest), steps=[*map(_same, stages), {"title": f"Step {len(stages) + 1}"}])):
            self.step, self.flag_step = len(stages), False
            self.studio._scroll_to, self.studio._focus_after_build = "quest_step", "quest_step"
            self.studio._rebuild()

    def _step(self, rows: Rows, i: int, stage: Doc, width: int) -> None:
        studio, stages = self.studio, self._stages()

        def write(field: str, text: str) -> None:
            value = text if text.strip() or field == "title" else None
            self._typed(lambda: self._write_steps(self._stages(), {i: {field: value}}), "Step changed.")

        self._box(rows, "  To do", "step", _words(stage.get("title")), partial(write, "title"), width)
        if "\n" in _words(stage.get("text")):
            rows.add(studio._label(f"  Log says: {IN_FILE}.", color=C_MUTED, size=9, width=width))
        else:
            self._box(rows, "  Log says", "log", _words(stage.get("text")), partial(write, "text"), width)
        rows.anchor("quest_done")
        rows.add(studio._label("  Done when", color=C_MUTED, size=10))
        kind, value = ops.done_of(stage)
        if kind == "other":
            rows.add(studio._label(f"In a way {IN_FILE}{_kind(ops.trigger_of(stage, starts=False)[1])}.", color=C_WARN, size=9, width=width))
        else:
            kind = "flags" if self.flag_step else kind
            row = gui.UIBoxLayout(vertical=False, space_between=4)
            for name, text, act in (("answer", "An answer", self._choose_answer), ("defeated", "A defeat", self._choose_beaten),
                                    ("flags", "A flag is set", self._choose_flag)):
                row.add(studio._button(text, act, width=(width - 8) // 3, style=S_ACTIVE if kind == name else S_BUTTON))
            rows.add(row)
            self._done_rows(rows, kind, value, width)
        self._answer_to(rows, "done", width)
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._button("Up", partial(self._move, i, -1), width=60, disabled=i == 0))
        row.add(studio._button("Down", partial(self._move, i, 1), width=60, disabled=i == len(stages) - 1))
        row.add(studio._button("Take it out", partial(self._ask_out, i), width=110, style=S_DANGER))
        rows.add(row)
        self._answer_to(rows, "step", width)

    def _done_words(self, stage: Doc) -> str:
        kind, value = ops.done_of(stage)
        if kind == "answer":
            answer = self._answer(value)
            return f"{answer.who}'s answer" if answer is not None else "answer is gone"
        return {"defeated": f"{value} defeated", "flags": f"flag {', '.join(value or [])}", "other": "made in the file"}.get(kind, "nothing yet")

    def _done_rows(self, rows: Rows, kind: str, value: Any, width: int) -> None:
        studio = self.studio
        if kind == "answer":
            self._linked(rows, value, self._choose_answer, width, self._undone)
        elif kind == "defeated":
            self._pair(rows, "  Who", value, self._choose_beaten, width, self._undone)
            rooms = self._beaten().get(value, [])
            rows.add(studio._label(f"Nobody called {value} can be defeated in any room." if not rooms else (f"In {rooms[0]}." if len(rooms) == 1
                                   else f"There are {len(rooms)} called {value}: the first one defeated finishes the step.")
                                   + " It counts only while this step is the one to do.",
                                   color=C_MUTED if rooms else C_WARN, size=9, width=width))
        elif kind == "flags":
            studio._flag_field(rows, "  Flags", value if ops.done_of(self._stages()[self.step or 0])[0] == "flags" else [], self._set_flags,
                               width, "quest_done_flags")
            self._beside(rows, "quest_done_flags", width)
        else:
            rows.add(studio._label("Nothing finishes this step yet.", color=C_WARN, size=9, width=width))

    def _finish(self, link: Answer | None = None, defeated: str | None = None, flags: str | None = None,
                own_id: bool = False) -> None:
        """What finishes the open step: what did until now goes, in the same undo step."""
        stage = self._step_at(self.step or 0)
        step = str(stage.get("id") or stage.get("title") or "")
        self.studio.project.set_step_done(str(self.quest), step, defeated, flags)
        if link is not None:
            self._link(link, str(self.quest), step, own_id)

    def _choose_answer(self) -> None:
        self.flag_step = False
        self._open_list("Which answer finishes this step?", partial(self._answer_options, False, self._finish_by), empty=NO_ANSWERS)

    def _finish_by(self, answer: Answer) -> None:
        self._linking("done", answer, f"{_spoken(answer)} finishes the step.", lambda own: self._finish(answer, own_id=own))

    def _choose_beaten(self) -> None:
        self.flag_step = False
        self._open_list("Who has to be defeated?", self._beaten_options,
                        empty="Nobody can be defeated yet: give somebody the behaviour Has health.")

    def _beaten_options(self) -> list[Option]:
        def finish(name: str) -> None:
            self._change("done", f"The step is done when {name} is defeated.",
                         lambda: self._finish(defeated=name))

        return [Option(name, partial(finish, name), f"In {', '.join(dict.fromkeys(rooms))}") for name, rooms in self._beaten().items()]

    def _choose_flag(self) -> None:
        self.flag_step, self.studio._scroll_to, self.studio._focus_after_build = True, "quest_done", "quest_done_flags"
        self.studio._rebuild()

    def _set_flags(self, text: str) -> None:
        self._typed(lambda: self._finish(flags=text), "Step changed.")

    def _undone(self) -> None:
        self._change("done", "Nothing finishes this step now.", self._finish)

    def _move(self, index: int, by: int) -> None:
        order = self._stages()
        if not 0 <= index + by < len(order):
            return
        order[index], order[index + by] = order[index + by], order[index]
        self.step = index + by
        if not self._change("step", "Step moved.", lambda: self._write_steps(order)):
            self.step = index
            self.studio._rebuild()

    def _ask_out(self, index: int) -> None:
        """Taking a step out: first what that means for players who are at it, and for the answer linked to it."""
        stages, project = self._stages(), self.studio.project
        kind, value = ops.done_of(stages[index])
        if len(stages) == 1:
            self._refuse("step", "A quest needs at least one step: add another first, or delete the quest.")
            return
        trial = project.clone()  # (what the operation says, before anything changes)
        try:
            trial.set_quest(str(self.quest), steps=[_same(s) for i, s in enumerate(stages) if i != index])
        except ops.OpError as err:
            self._refuse("step", str(err))
            return
        words = " ".join(trial.take_notices())

        def out() -> None:
            self.step = None
            said = f" {self._said(value)} is linked to nothing now." if kind == "answer" else ""
            if not self._change("step", f"Step taken out.{said}", lambda: self._write_steps(
                    [s for i, s in enumerate(self._stages()) if i != index])):
                self.step = index
                self.studio._rebuild()

        self._ask("step", f"If you take it out: {words}" + (f" {self._said(value)} is then linked to nothing." if kind == "answer" else ""), "Take it out", out)

    # ---------------------------------------------------------------- what it pays, delete, more
    def _pay_rows(self, rows: Rows, entry: Doc, width: int) -> None:
        studio, reward = self.studio, entry.get("reward")
        rows.add(studio._label("At the end the player gets", bold=True, size=11))
        if "reward" in entry and (not isinstance(reward, dict) or not isinstance(reward.get("set_flags", {}), dict)):
            rows.add(studio._label(f"What it pays is {IN_FILE}.", color=C_WARN, size=9, width=width))
            return
        for label, key in (("  Gold", "gold"), ("  Experience", "xp")):
            self._box(rows, label, key, _words((reward or {}).get(key)), partial(self._pay, key, label.strip()), width, 80, number=True)
        rows.add(studio._label("An item too? The answer that finishes the quest gives it (its Gives row).", color=C_MUTED, size=9, width=width))

    def _pay(self, key: str, label: str, text: str) -> None:
        try:
            amount = float(text.strip() or 0)
        except ValueError:
            self.studio._say(f"{label} must be a number, like 20 (empty: none).", ok=False)
            return
        self._set(**{key: int(amount) if amount.is_integer() else amount})

    def _delete(self) -> None:
        answers = list(dict.fromkeys(self._said(cid) for _step, _starts, cid in ops.linked_answers(self._entry() or {})))
        if not answers:
            self._delete_now()
            return
        many = len(answers) > 1
        self._ask("delete", f"{' and '.join(answers)} {'are' if many else 'is'} linked to it. The quest goes, the answer{'s stay' if many else ' stays'}, "
                  "linked to nothing.", "Delete it", self._delete_now)

    def _delete_now(self) -> None:
        title, qid = self._title(str(self.quest)), str(self.quest)

        def delete() -> None:
            for step, starts, _cid in ops.linked_answers(self._entry() or {}):  # (they let go first: what else names it still keeps it)
                self.studio.project.set_step_done(qid, "start" if starts else step)
            self.studio.project.remove_quest(qid)

        if self._change("delete", "", delete):
            self._list_again()
            self.studio._rebuild()  # (no box has the keyboard: Ctrl+Z brings it back)
            self.studio._say(f"Deleted {title}. Undo brings it back.")

    def _more(self, rows: Rows, entry: Doc, width: int) -> None:
        studio, view, text = self.studio, ops.quest_view(str(self.quest), entry), _words(entry.get("description"))
        if "\n" not in text:
            self._box(rows, "Description", "about", text, lambda typed: self._set(description=typed), width)
        else:
            rows.add(studio._label(f"Description: {IN_FILE}.", color=C_MUTED, size=9, width=width))
        rows.add(studio._label("Flags it sets (an opening or Show when can ask for them)", color=C_MUTED, size=9, width=width))
        for label, key in (("  As it starts", "start_flags"), ("  At its end", "flags")):
            studio._flag_field(rows, label, view[key], partial(self._set_own_flags, key), width, f"quest_{key}")
            self._beside(rows, f"quest_{key}", width)
        reward = entry.get("reward")
        others = [str(key) for key in entry if key not in SHOWN]
        others += [f"at the end: {key}" for key in reward if key not in ("gold", "xp", "set_flags")] if isinstance(reward, dict) else []
        if others:
            rows.add(studio._label(f"Also in the file, kept: {_short(', '.join(others), 300)}", color=C_MUTED, size=9, width=width))
        rows.add(studio._label(f"Its id, which never changes: {self.quest}", color=C_MUTED, size=9, width=width))

    def _set_own_flags(self, key: str, text: str) -> None:
        self._set(**{key: text})

    def _read_only(self, rows: Rows, entry: Doc, width: int) -> None:
        """A quest a pack brings, as it is."""
        studio = self.studio
        rows.add(studio._label(_words(entry.get("title")) or str(self.quest), bold=True, size=12, width=width))
        rows.add(studio._label(f"It comes from the pack {self.pack}: Mesh shows it, and doesn't change a pack's quests.", color=C_WARN, size=9,
                               width=width))
        if _words(entry.get("description")):
            rows.add(studio._label(_words(entry.get("description")), color=C_MUTED, size=10, width=width))
        for i, stage in enumerate(self._stages()):
            rows.add(studio._label(f"{i + 1}. {_words(stage.get('title')) or 'a step'} ({self._done_words(stage)})", size=10, width=width))

    # ---------------------------------------------------------------- a conversation's answer
    def answer_row(self, rows: Rows, target: str, node_id: str, index: int, choice: Doc, width: int) -> None:
        """What the answer does for a quest: starts it, or finishes one of its steps."""
        own = choice.get("id")
        answer = Answer(self.studio.project.current, "", target, "", node_id, index, str(choice.get("text") or ""),
                        own if isinstance(own, str) else None)
        links = ops.links_of(self._doc()[0], answer.id)

        def choose() -> None:
            self._open_list("What does it do for a quest?", partial(self._role_options, answer), empty=EMPTY, new=partial(self._open_new, answer))

        for n, link in enumerate(links):
            words = self._link_words(link)
            self._pair(rows, "    Quest" if n == 0 else "", words[0].upper() + words[1:], choose, width, partial(self._unlink, answer))
        if not links:
            self._pair(rows, "    Quest", "None", choose, width, None)
        self._answer_to(rows, _at(answer), width)
        self._noted(rows, _at(answer), width)

    def _role_options(self, answer: Answer) -> list[Option]:
        """What an answer can do: start each quest, or finish each of its steps; one that can't be said why."""
        out: list[Option] = []
        links = ops.links_of(self._doc()[0], answer.id)
        for qid, entry in sorted(self._own(), key=lambda pair: _words(pair[1].get("title")).casefold()):
            title, steps = _words(entry.get("title")) or qid, _steps_of(entry)
            for stage, starts in [(s, True) for s in steps[:1]] + [(s, False) for s in steps]:
                text = f"Starts {title}" if starts else f"Finishes {_words(stage.get('title')) or 'a step'} ({title})"
                trigger = ops.trigger_of(stage, starts=starts)[1]
                kind = ops.done_of(stage)[0]
                if (qid, str(stage.get("id") or ""), starts) in links:
                    out.append(Option(text, None, "It does already."))
                elif (trigger and not ops.is_link(trigger)) if starts else kind in ("defeated", "flags", "other"):
                    how = IN_FILE if starts or kind == "other" else self._done_words(stage)
                    out.append(Option(text, None, f"No: it {'starts' if starts else 'is done'} another way ({how})."))
                else:
                    note = f"Now: {self._said(trigger['payload']['choice_id'])}. This one takes its place." if trigger else (
                        "It starts as the game starts now: this switches that off." if starts and ops.start_of(entry) == "game" else "")
                    step = "start" if starts else str(stage.get("id"))
                    out.append(Option(text, partial(self._linking, _at(answer), answer, f"This answer {text[0].lower()}{text[1:]}.",
                                                    partial(self._link, answer, qid, step)), note))
        return out

    def _unlink(self, answer: Answer) -> None:
        self._change(_at(answer), "This answer does nothing for a quest now.", lambda: self.studio.project.link_answer(
            answer.entity_id, answer.node_id, answer.index, None, room=answer.room))

    # ---------------------------------------------------------------- the flags quests set, in words
    def flag_words(self) -> list[tuple[str, str]]:
        """``("Wolf Pelts is started", "wolf_pelts_started")`` and "is finished", for every flag a quest sets (the flag's name
        too where one sets several)."""
        out: list[tuple[str, str]] = []
        for qid, entry in self._own():
            view, title = ops.quest_view(qid, entry), _words(entry.get("title")) or qid
            for words, names in (("is started", view["start_flags"]), ("is finished", view["flags"])):
                out += [(f"{title} {words}" + (f" ({name})" if len(names) > 1 else ""), name) for name in names]
        return out

    def late_row(self, rows: Rows, target: str, node_id: str, choice: Doc, width: int) -> None:
        """An answer that asks for a flag the answer leading straight to its line only just makes a quest set: it isn't seen yet."""
        asked = {*ops.flags_of(choice.get("require_flags")), *ops.flags_of(choice.get("forbid_flags"))}
        lines = ops.conversation(self.studio._entity(target) or {})["nodes"] if asked else {}
        before = [c.get("id") for node in lines.values() for c in node.get("choices") or [] if c.get("next") == node_id]
        links = [link for cid in before if isinstance(cid, str) for link in ops.links_of(self._doc()[0], cid)]
        for qid, entry in self._own() if links else ():
            view = ops.quest_view(qid, entry)
            if any(q == qid and asked & set(view["start_flags" if starts else "flags"]) for q, _step, starts in links):
                rows.add(self.studio._label(f"Coming here straight from the answer for {_words(entry.get('title')) or qid}, the player doesn't "
                                            "have that yet: it counts from the next line on.", color=C_WARN, size=9, width=width))


def _words(value: Any) -> str:
    """A file's value as text a box can show ("" for none)."""
    return value if isinstance(value, str) else "" if value is None else f"{value:g}" if isinstance(value, float) else str(value)


def _spoken(answer: Answer) -> str:
    """An answer in words: who gives it, where, and what it says."""
    return f"{answer.who}, {answer.where}: \"{answer.text}\""


def _at(answer: Answer) -> str:
    """Where what an answer's row asks and says belongs."""
    return f"answer {answer.room} {answer.entity_id} {answer.node_id} {answer.index}"


def _steps_of(entry: Doc) -> list[Doc]:
    """The steps of a quest a form can show."""
    found = entry.get("stages")
    return [s for s in found if isinstance(s, dict)] if isinstance(found, list) else []


def _same(stage: Doc) -> Doc:
    """A step given back as it is (``set_quest``: by its id; one without an id as a whole)."""
    return {"id": stage["id"]} if isinstance(stage.get("id"), str) and stage["id"].strip() else dict(stage)


def _kind(trigger: Any) -> str:
    """What event a trigger waits for, in brackets."""
    spec = trigger.get("type") or trigger.get("event") if isinstance(trigger, dict) else trigger
    return f" ({spec.strip().replace('_', ' ')})" if isinstance(spec, str) and spec.strip() else ""
