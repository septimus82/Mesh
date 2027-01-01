"""The list Mesh Studio's forms choose from (``SearchList``): a title, a search box that narrows it as one types (Enter takes the
first), its lines, "+ New ...", Close or Cancel, and the way back to where it was opened, scrolled as it was. The items' forms
(``engine.studio_items.ItemForms``) and the quests' (``engine.studio_quests.QuestForms``) are such lists, each with forms of its own;
the list of flags beside a flag box ("Pick") is opened through the quests'.

Owned by the Studio, as part of those two; the Studio members it uses are pinned in ``tests/test_studio_units.py``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any

from engine.studio_inspector import LazyRow, _short
from engine.studio_ui import C_ERROR, C_MUTED, S_ACTIVE, gui

if TYPE_CHECKING:
    from engine.studio import Studio
    from engine.studio_inspector import Rows

Doc = dict[str, Any]


@dataclass(frozen=True)
class Option:
    """One line of a list: what it says, what a click does (None: it can't be chosen, and ``note`` says why)."""
    text: str
    act: Callable[[], object] | None
    note: str = ""
    picture: str | None = None  # a project picture beside it ("": the room for one, empty)
    also: str = ""  # what else finds it
    tail: str = ""  # what stands after the text however long that is (the id, where two have one name)


class SearchList:
    def __init__(self, studio: Studio) -> None:
        self.studio = studio
        self._list_in("", "")

    def _list_in(self, panel: str, box: str) -> None:
        """The forms' list is shown in the right panel ``panel``; ``box``: the key of its search box."""
        self.shown_in, self.box = panel, box
        # The list open: {"title", "options": makes its lines, "empty", "nothing": said when none is found, "new": (what its button
        # says, what a click does) or None, "own": whether it is the forms' own list, "back": the panel it was opened from, "scroll"}
        self.pick: Doc | None = None
        self.query = ""
        self.new: Doc | None = None  # what is being made in it
        self.last: tuple[str, int] = ("", 0)  # what the own list was searched for and scrolled to when one of its lines was opened
        self._shown: tuple[Rows, int, int] | None = None  # its rows, where its lines start, its width

    def open_list(self, title: str, options: Callable[[], list[Option]], *, empty: str = "Nothing here yet.",
                  nothing: str = "Nothing is called that.", new: tuple[str, Callable[[], object]] | None = None, own: bool = False,
                  say: str = "Click one, or type its name and press Enter for the first one listed. Esc goes back.") -> None:
        studio = self.studio
        back, scroll = ("inspect", 0) if own else (studio.panel, studio.panel_scroll)
        self.pick = {"title": title, "options": options, "empty": empty, "nothing": nothing, "new": new, "own": own, "back": back, "scroll": scroll}
        self.query, self.new = "", None
        studio.panel, studio.panel_scroll, studio._focus_after_build = self.shown_in, 0, self.box
        studio._rebuild()
        studio._say(say)

    def listing(self) -> bool:
        """Whether the list open is the forms' own (the Items panel, the Quests panel)."""
        return self.studio.panel == self.shown_in and bool((self.pick or {}).get("own"))

    def _back(self) -> None:
        pick, self.pick, self.new = self.pick or {"back": "inspect", "scroll": 0}, None, None
        self.studio.panel, self.studio.panel_scroll = pick["back"], pick["scroll"]

    def leave(self) -> None:
        """Cancel, or Esc: out of what is being made in the list, else out of the list."""
        if self.new is not None:
            self.new, self.studio._focus_after_build = None, self.box
        else:
            self._back()
        self.studio._rebuild()

    def _search_again(self) -> None:
        """The own list, just opened, as it was left: the same search, the same place."""
        (self.query, self.studio.panel_scroll), self.studio._focus_after_build = self.last, self.box
        self.studio._rebuild()

    def _take(self, option: Option) -> None:
        if self.listing():
            self.last = (self.query, self.studio.panel_scroll)
        self._back()
        if option.act is not None:
            option.act()

    def take_first(self) -> None:
        """Enter in the search box: the first line that can be chosen, once something was searched for."""
        first = next((o for o in self._matches() if o.act is not None), None)
        if self.query.strip() and first is not None:
            self._take(first)

    def _matches(self) -> list[Option]:
        query = " ".join(self.query.split()).casefold()
        options: list[Option] = (self.pick or {"options": list})["options"]()
        return [o for o in options if query in o.text.casefold() or query in o.also.casefold()]

    def _unread(self) -> str:
        """Why nothing can be listed: the file can't be read."""
        return ""

    def _list_rows(self, rows: Rows, width: int) -> None:
        studio, pick = self.studio, self.pick or {}
        rows.add(studio._label(str(pick.get("title", "")), bold=True, size=12, width=width))
        row = gui.UIBoxLayout(vertical=False, space_between=6)
        if pick.get("new") is not None:
            row.add(studio._button(pick["new"][0], pick["new"][1], width=130))
        row.add(studio._button("Close" if self.listing() else "Cancel", self.leave, width=80))
        rows.add(row)
        search = studio._field(self.query, lambda text: None, width=width - 54, key=self.box)
        search.on_change = lambda _event: self._search(search.text)
        row = gui.UIBoxLayout(vertical=False, space_between=4)
        row.add(studio._label("Search", color=C_MUTED, size=10, width=50))
        row.add(search)
        self._own_buttons(rows, width)
        rows.add(row)
        self._shown = (rows, len(rows.items), width)
        self._fill(rows, width)

    def _own_buttons(self, rows: Rows, width: int) -> None:
        """What else a list offers, above its search box."""

    def _fill(self, rows: Rows, width: int) -> None:
        found, pick, why = self._matches(), self.pick or {}, self._unread()
        if why:
            rows.add(self.studio._label(why, color=C_ERROR, size=10, width=width))
        elif not found:
            query = " ".join(self.query.split())
            rows.add(self.studio._label(str(pick.get("nothing" if query else "empty")), color=C_MUTED, size=10, width=width))
            if query and pick.get("new") is not None:
                rows.add(self.studio._button(f"+ Make \"{_short(query, 24)}\"", pick["new"][1], width=width, style=S_ACTIVE))
        for option in found:
            rows.add(LazyRow(48 if option.note else 32 if option.picture is not None else 28, partial(self._line, option, width)))

    def _line(self, option: Option, width: int) -> Any:
        studio, side = self.studio, 38 if option.picture is not None else 0
        words = _short(option.text, (38 if side else 44) - len(option.tail)) + option.tail
        button = studio._button(words, partial(self._take, option), width=width - side, disabled=option.act is None)
        if side:
            row = gui.UIBoxLayout(vertical=False, space_between=6)
            space = gui.UISpace(width=32, height=32)
            if option.picture:
                studio._thumbs.append((space, str(studio.project.root / option.picture)))
            row.add(space)
            row.add(button)
            return row
        box = gui.UIBoxLayout(vertical=True, align="left", space_between=2)
        box.add(button)
        if option.note:
            box.add(studio._label(_short(option.note, 62), color=C_MUTED, size=9))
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
        field = studio._focusable[self.box]
        at = field.caret.position
        if studio._rewindow("right"):
            field.activate()
            field.caret.position = at
        else:
            studio._focus_after_build = self.box
            studio._rebuild()
