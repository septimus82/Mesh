"""Mesh Studio's item forms worked as a person works them, for the hidden-window tests of them (tests/test_studio_items_gpu.py):
Studio over a fresh project, the buttons beside a row's name, and a play-test (F4) walked with the arrow keys. All input goes
to the window's own handlers (tooling/hd2d_studio_demo.py's StudioDriver)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))
START = "packs/core_regions/scenes/start.json"
ITEMS = "assets/data/items.json"


def project(root: Path, items: list[dict[str, Any]] = (), entities: list[dict[str, Any]] = ()) -> Path:  # type: ignore[assignment]
    """A new 2D project, with these items and objects beside the starter's own."""
    from engine.project_scaffold import create_project

    create_project(root, root.name, "starter")
    for rel, key, more in ((ITEMS, "items", items), (START, "entities", entities)):
        doc = json.loads((root / rel).read_text(encoding="utf-8"))
        doc[key] += list(more)
        (root / rel).write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return root


def studio(root: Path) -> Any:
    from hd2d_studio_demo import StudioDriver
    from pyglet.media import get_audio_driver

    d = StudioDriver(root)
    assert d.window.visible is False and type(get_audio_driver()).__name__ == "SilentDriver", "hidden and silent"
    return d


def resize(d: Any, width: int, height: int) -> None:
    d.window.set_size(width, height)
    d.window.dispatch_event("on_resize", width, height)
    d.advance(2)


def panel(d: Any) -> list[str]:
    """What the right panel shows, top to bottom, each text once (a button's own label is its text)."""
    edge, out = d.window.width - 330, []
    for w in d.studio.ui.walk_widgets():
        text = getattr(w, "mesh_text", None) or getattr(w, "text", None)
        if isinstance(text, str) and text.strip() and w.rect.left >= edge and w.rect.top < d.window.height - 44:
            if type(w).__name__ != "UILabel" or not hasattr(w.parent, "on_click"):
                out.append((-round(w.rect.y / 8), w.rect.left, text.strip()))
    return [text for _y, _x, text in sorted(out)]


def scrolled(d: Any) -> list[str]:
    """What the right panel shows, scrolled from its top to its end with the wheel."""
    out: list[str] = []
    for side, step in ((0, 1), (1, -1)):
        for _ in range(60):
            if step < 0:
                out += [text for text in panel(d) if text not in out]
            if not d.studio._panel_more[side]:
                break
            d.window.dispatch_event("on_mouse_scroll", d.window.width - 100, d.window.height / 2, 0, step)
            d.advance()
    return out


def beside(d: Any, label: str, button: str) -> None:
    """Click ``button`` ("" is a bin) on the row called ``label``, or else on the nearest row under it."""
    def find() -> Any:
        edge = d.window.width - 330
        mine = [w for w in d.studio.ui.walk_widgets() if w.rect.left >= edge and isinstance(getattr(w, "text", None), str)]
        words = lambda w: str(getattr(w, "mesh_text", None) or w.text).strip()  # noqa: E731  # (as written: other fonts wrap it)
        row = next((w for w in mine if words(w) == label and not hasattr(w, "on_click")), None)
        under = [w for w in mine if row is not None and w.text == button and hasattr(w, "on_click") and w.rect.y < row.rect.top]
        return max(under, key=lambda w: w.rect.y, default=None)

    assert d._scroll_panels(find), f"no '{button}' at '{label}': {panel(d)}"
    d.advance()
    rect = find().rect
    d.click(rect.x, rect.y)


def types(d: Any, text: str, *, over: bool = False) -> None:
    """Type into the box that has the keyboard (``over``: in place of what is in it)."""
    k = d.arcade.key
    if over:
        d.window.dispatch_event("on_key_press", k.A, k.MOD_CTRL)
    d.window.dispatch_event("on_text", text)
    d.advance()


def spot(d: Any, x: float, y: float) -> tuple[float, float]:
    """Where a point (px) of the 2D room is on the window."""
    left, right, bottom, top = d.studio._map_rect()
    cx, cy = (left + right) / 2, (bottom + top) / 2
    (x0, y0), (x1, y1) = d.studio._to_world(cx, cy), d.studio._to_world(cx + 100, cy + 100)
    return cx + (x - x0) * 100 / (x1 - x0), cy + (y - y0) * 100 / (y1 - y0)


def made(d: Any, name: str) -> dict[str, Any]:
    found: dict[str, Any] = next(e for e in d.studio.project.scene()["entities"] if e.get("name") == name)
    return found


def place(d: Any, what: str, at: tuple[float, float], name: str, picture: str = "") -> None:
    d.key(d.arcade.key.ESCAPE)
    d.button("Objects")
    d.button(what)
    d.click(*spot(d, *at))
    d.type_into("name", name)
    if picture:
        d.button("Look")
        d.button("Choose picture...")
        d.button(picture)


def give_behaviour(d: Any, label: str) -> None:
    """The Behaviours tab, + Add behaviour, its name typed, it clicked: opened on its settings."""
    d.button("Behaviours")
    d.button("+ Add behaviour")
    d.type_into("picker", label)
    d.button(label)
    d.button("Behaviours")
    if not d.has_button("v " + label):
        d.button("> " + label)


# ------------------------------------------------------------------------------------------------- the play-test
class Game:
    """F4: the game inside Studio, played with the keyboard. Stopped with F4."""

    def __init__(self, d: Any) -> None:
        self.d, self.k, self.window = d, d.arcade.key, d.window

    def __enter__(self) -> Game:
        self.d.key(self.k.F4)
        assert self.d.studio.mode == "play", self.d.studio.message
        self.step(30)
        return self

    def __exit__(self, *_exc: object) -> None:
        self.d.key(self.k.F4)
        assert self.d.studio.mode == "edit"

    def step(self, frames: int) -> None:
        for _ in range(frames):
            self.window.dispatch_event("on_update", 1 / 60)

    def press(self, symbol: int) -> None:
        self.window.dispatch_event("on_key_press", symbol, 0)
        self.step(1)
        self.window.dispatch_event("on_key_release", symbol, 0)
        self.step(4)

    def named(self, name: str) -> Any:
        return next((s for s in self.window.scene_controller.all_sprites if getattr(s, "mesh_name", "") == name), None)

    def walk_to(self, x: float, y: float) -> None:
        k, held = self.k, set[int]()
        for _ in range(900):
            hero = self.window.scene_controller._find_player_sprite()
            dx, dy = x - hero.center_x, y - hero.center_y
            keys = {key for key, on in ((k.RIGHT, dx > 6), (k.LEFT, dx < -6), (k.UP, dy > 6), (k.DOWN, dy < -6)) if on}
            for key in held - keys:
                self.window.dispatch_event("on_key_release", key, 0)
            for key in keys - held:
                self.window.dispatch_event("on_key_press", key, 0)
            held = keys
            if not keys:
                return
            self.step(1)
        raise AssertionError(f"never reached {(x, y)}")

    def use(self, name: str) -> None:
        """Walk to just below ``name``, face it, press E."""
        sprite = self.named(name)
        self.walk_to(sprite.center_x, sprite.center_y - 40)
        self.press(self.k.UP)
        self.press(self.k.E)

    def answers(self) -> dict[str, bool]:
        """The answers on screen, and whether each can be given."""
        box = self.window.ui_controller.dialogue_box
        return {str(c.get("text")): not c.get("disabled", False) for c in box.get_choices()}

    def answer(self, text: str) -> None:
        box = self.window.ui_controller.dialogue_box
        texts = [str(c.get("text")) for c in box.get_choices()]
        for _ in texts:
            if box.get_choice_cursor() == texts.index(text):
                break
            self.press(self.k.DOWN)
        self.press(self.k.E)

    def bag(self) -> dict[str, int]:
        from engine.inventory import get_or_create_inventory

        return dict(get_or_create_inventory(self.window.game_state_controller.state.values).list_items())

    def gold(self) -> float:
        return float(self.window.game_state_controller.get_counter("gold", 0) or 0)
