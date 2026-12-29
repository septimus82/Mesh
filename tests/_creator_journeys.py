"""What the person does in tests/test_creator_journeys.py, sitting by sitting: loaded by tests/_e2e_creator_driver.py, in
its process, for a MODE ``HOW:play``. Keys, mouse and text go to the window's own handlers; frames are 1/60 s of game time,
stepped. What is read back is what the screen was given to draw where there is something to see, and the game's state for
the rest. Nothing here sets a state.

Self-contained as the driver is (an exported game runs it too): only the engine that runs, and the driver it was loaded by.
Studio's sittings also use tooling/hd2d_studio_demo.py's StudioDriver.
"""

from __future__ import annotations

import copy
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from tests._e2e_creator_driver import GAME, K, Player, facts

PX = 32.0
DESK = Path(os.environ["MESH_USER_DIR"]).resolve().parents[1]  # (the test's own folder: the projects, and ``home``)


# ------------------------------------------------------------------------------------------------- playing
class Person(Player):
    """The driver's player, who also reads the screen, fights and uses the menus."""

    def __init__(self, window: Any) -> None:
        super().__init__(window)
        self.blows: list[tuple[str, float]] = []  # (who was hurt, by how much: what the game announced)
        window.event_bus.subscribe("combat_damage", lambda event: self.blows.append(
            (str(event.payload.get("target")), float(event.payload.get("amount") or 0))))

    def keeps_to(self, folder: Path) -> None:
        """Before anything is played, and again before each save: this window's saves land in ``folder``. Else the journey ends
        here: also with a broken Mesh, nobody's own saves are ever written."""
        saves = self.window.save_manager
        slots = ("quicksave", self.window.pause_menu._new_save_slot_name())  # (F5, and the pause menu's New save)
        for place in (saves.save_dir, *(saves.get_save_path(slot) for slot in slots)):  # (the files themselves too)
            assert Path(place).resolve().is_relative_to(folder), f"the game would be saved in {Path(place).resolve()}, not in {folder}"

    def own_places(self) -> None:
        """Before anything is pressed: a person's other files (the list of projects, logs) are the test's own too."""
        from engine import projects, user_dir_guard

        for place in (user_dir_guard.user_data_dir(), projects._resolve_projects_path()):
            assert place is not None and place.resolve().is_relative_to(DESK), f"{place} would be written, outside {DESK}"

    def quick_save(self) -> None:
        """F5."""
        self.keeps_to(DESK)
        self.press(K.F5, 5)

    # ---- reading the screen
    def screen(self) -> list[str]:
        """Every text one drawn frame puts on the window, line breaks and all runs of spaces as one space."""
        import engine.optional_arcade as optional_arcade

        text, shown = optional_arcade.arcade.Text, []
        drawn = text.draw

        def draw(this: Any) -> None:
            shown.append(" ".join(str(this.text).split()))
            drawn(this)

        text.draw = draw
        try:
            self.draw()
        finally:
            text.draw = drawn
        return [line for line in shown if line]

    def seen(self, name: str) -> int:
        """How many pixels of the picture are ``name``'s: those that change when it alone isn't drawn. 0: not to be seen,
        or only the plain square that stands in for a picture Mesh couldn't find."""
        from PIL import ImageChops

        import engine.optional_arcade as optional_arcade

        sprite = self.named(name)
        if sprite is None or sprite.texture is None or sprite.texture is self.window.assets._placeholder:
            return 0
        renderer = self.window.hd2d_renderer
        if renderer is not None:
            self.draw()
            return int(renderer.visible_pixels(sprite))
        pictures = []
        for alpha in (sprite.alpha, 0):
            kept, sprite.alpha = sprite.alpha, alpha
            self.draw()
            pictures.append(optional_arcade.arcade.get_image(0, 0, *self.window.get_framebuffer_size()).convert("L"))
            sprite.alpha = kept
        return sum(ImageChops.difference(*pictures).histogram()[1:])

    def hud(self) -> dict[str, str]:
        """The HUD's texts as drawn now: ``hp``, ``objective``, ``toast:0`` ..."""
        self.draw()
        return {name: drawn[0] for name, drawn in self.window.player_hud.drawn.items()}

    def hp(self, name: str | None = None) -> float | None:
        sprite = self.named(name) if name else self.hero()
        health = next((b for b in (sprite.mesh_behaviours_runtime if sprite else []) if type(b).__name__ == "Health"), None)
        return None if health is None else round(float(health.hp), 2)

    def bag(self) -> dict[str, int]:
        from engine.inventory import get_or_create_inventory

        return dict(get_or_create_inventory(self.gs.state.values).list_items())

    def bag_on_screen(self) -> list[str]:
        """TAB, the bag's lines as drawn, TAB."""
        self.press(K.TAB)
        self.draw()
        lines = self.window.ui_controller.inventory_overlay._text.text.splitlines()
        self.press(K.TAB)
        return [str(line) for line in lines]

    def quest_log(self) -> list[str]:
        """Q, what the Quest Log writes, Q."""
        self.press(K.Q)
        self.draw()
        log = self.window.ui_controller.quest_log
        lines = [" ".join(str(line[1]).split()) for line in log.drawn_lines] if log.is_visible() else []
        self.press(K.Q)
        return lines

    # ---- talking, doors, menus
    def talk_to(self, name: str, answer: str | None = None) -> dict[str, Any]:
        """Walk up to ``name``, E, read each page, give ``answer`` (arrow keys, E) when it is there, E to the end."""
        out: dict[str, Any] = {"walk": self.approach(name), "said": [], "answers": [], "gave": False}
        self.press(K.E, 3)
        for _ in range(12):
            if not self.talking():
                break
            box = self.window.ui_controller.dialogue_box
            shown = self.screen()
            body = " ".join(box._body_text.text.split())
            if body in shown and (not out["said"] or out["said"][-1] != body):
                out["said"].append(body)
            texts = [str(c.get("text")) for c in box.get_choices()]
            out["answers"] += [t for t in texts if t not in out["answers"] and any(t in line for line in shown)]
            if answer in texts and not out["gave"]:
                out["gave"] = self.choose(str(answer))
            else:
                self.press(K.E, 5)
        out["over"] = not self.talking()
        return out

    def through(self, door: str) -> str:
        """Walk into the door named ``door`` (the last one made, if there are more) and on, southwards, if it is reached only
        by stepping into its doorway; the room it led to, once it is faded in."""
        target = [s for s in self.sc.all_sprites if getattr(s, "mesh_name", "") == door][-1]
        if self.walk_to(target.center_x, target.center_y) == "arrived":
            self.walk_to(target.center_x, target.center_y - 64, frames=60)
        self.step(60)
        return self.room()

    def title(self, item: str) -> list[str]:
        """The title screen's lines as drawn; then the arrow keys to ``item`` and ENTER."""
        menu, shown = self.window.main_menu_overlay, self.screen()
        for _ in range(8):
            if any(line.startswith(">") and line[1:].strip().startswith(item) for line in menu.get_lines()):
                break
            self.press(K.DOWN)
        else:
            raise AssertionError(f"no {item} on the title screen: {menu.get_lines()}")
        self.press(K.ENTER)
        self.step(60)
        return shown

    def pause(self, *rows: str) -> list[str]:
        """ESC, then a click on each row of the pause menu in turn (its action, or the start of it), where it is drawn."""
        self.press(K.ESCAPE)
        shown = self.screen()
        for row in rows:
            self.draw()
            r = next(t.rect for t in self.window.pause_menu.layout_current_state().hit_targets if t.action_id.startswith(row))
            x, y = r.x + r.width / 2, r.y + r.height / 2
            self.window.dispatch_event("on_mouse_motion", x, y, 0, 0)
            self.window.dispatch_event("on_mouse_press", x, y, 1, 0)
            if row == "pause.main.quit":  # (the window is gone)
                break
            self.window.dispatch_event("on_mouse_release", x, y, 1, 0)
            self.step(3)
        return shown

    def quit(self) -> dict[str, Any]:
        """ESC, Quit: the game closes its window."""
        import engine.optional_arcade as optional_arcade

        shown = self.pause("pause.main.quit")
        return {"menu": shown, "closed": optional_arcade.arcade.window_commands._window is None}

    # ---- fighting
    def fight(self, name: str, most: int = 60) -> dict[str, Any]:
        """SPACE beside ``name``, turned to it, until it is gone (or ``most`` swings). What both lost, blow by blow."""
        before, swings = len(self.blows), 0
        for _ in range(most * 4):
            enemy, hero = self.named(name), self.hero()
            if enemy is None or hero is None or swings >= most:
                break
            dx, dy = enemy.center_x - hero.center_x, enemy.center_y - hero.center_y
            if abs(dx) > 40 or abs(dy) > 16:
                self.walk_to(enemy.center_x - (28 if dx > 0 else -28), enemy.center_y, tol=6, frames=15)
                continue
            self.press(K.RIGHT if dx > 0 else K.LEFT, 0)
            self.press(K.SPACE, 20)
            swings += 1
        self.step(20)
        return {"swings": swings, "blows": self.blows[before:], "gone": self.named(name) is None}


# ------------------------------------------------------------------------------------------------- Mesh Studio
class Studio:
    """Mesh Studio as ``mesh edit`` opened it, worked with mouse and keys (StudioDriver's own)."""

    def __new__(cls, window: Any) -> Any:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tooling"))
        from hd2d_studio_demo import StudioDriver

        import engine.optional_arcade as optional_arcade

        d = object.__new__(StudioDriver)
        d.game = SimpleNamespace(window=window, close=window.close)
        d.studio, d.arcade, d._kept_environment = window.studio, optional_arcade.arcade, None
        d.advance(3)
        return d


def spot(d: Any, x: float, y: float) -> tuple[float, float]:
    """Where a point (px) of the 2D room is on the window."""
    left, right, bottom, top = d.studio._map_rect()
    cx, cy = (left + right) / 2, (bottom + top) / 2
    (x0, y0), (x1, y1) = d.studio._to_world(cx, cy), d.studio._to_world(cx + 100, cy + 100)
    return cx + (x - x0) * 100 / (x1 - x0), cy + (y - y0) * 100 / (y1 - y0)


def made(d: Any, name: str) -> dict[str, Any] | None:
    """The object ``name`` in Studio's open room."""
    return next((dict(e) for e in d.studio.project.scene()["entities"] if e.get("name") == name), None)


def place(d: Any, what: str, at: tuple[float, float], name: str) -> None:
    """The Objects tab, the object's button, a click in the room; then its name."""
    d.key(K.ESCAPE)
    d.button("Objects")
    d.button(what)
    d.click(*spot(d, *at))
    assert d.studio.selected, f"{what} not placed: {d.studio.message}"
    d.type_into("name", name)


def add_behaviour(d: Any, name: str, label: str, **settings: str) -> None:
    """The Behaviours tab, + Add behaviour, type what it is called, click it; then type its settings."""
    d.button("Behaviours")
    d.button("+ Add behaviour")
    d.type_into("picker", label)
    d.button(label)
    d.button("Behaviours")
    if not settings:
        return
    if d.studio.expanded != name:
        d.button("> " + label)
    for key, value in settings.items():
        field = f"param_{name}_{key}"
        if not d._scroll_panels(lambda field=field: field in d.studio._focusable):
            d.button("> More settings", prefix=True)
        d.type_into(field, value)
    d.button("v " + label)


def remove_behaviour(d: Any, label: str) -> None:
    """The Remove button beside the behaviour's name."""
    d.button("Behaviours")
    assert d._scroll_panels(lambda: d.has_button("> " + label)), f"no {label}"
    mine = next(w for w in d.studio.ui.walk_widgets() if getattr(w, "text", None) == "> " + label)
    remove = next(w for w in d.studio.ui.walk_widgets() if getattr(w, "text", None) == "Remove" and hasattr(w, "on_click")
                  and abs(w.rect.y - mine.rect.y) < 6)
    d.click(remove.rect.x, remove.rect.y)


# --------------------------------------------------------------------------- 1. an enemy made in Studio
def edit_enemy(p: Person) -> None:
    d = Studio(p.window)
    d.click(*spot(d, 128, 128))
    facts["player"] = (d.studio._entity(d.studio.selected) or {}).get("name")
    add_behaviour(d, "Combat", "Can attack", damage="5")
    place(d, "Person", (500, 330), "Goblin")
    remove_behaviour(d, "Talk")
    add_behaviour(d, "Health", "Has health", max_hp="20")
    add_behaviour(d, "Combat", "Can attack", damage="5")
    add_behaviour(d, "EnemyAI", "Enemy: chase and attack", detect_radius="200")
    add_behaviour(d, "DropTable", "Drops items when defeated")
    d.button("+ Item")
    d.type_into("item_search", "potion")  # (Enter: the first one listed)
    d.button("+ Gold")
    d.type_into("param_DropTable_drops_1_gold", "7")
    facts["goblin"] = made(d, "Goblin")
    d.key(K.S, K.MOD_CTRL)
    facts["saved"], facts["made"] = not d.studio.project.is_dirty, rooms(d)
    facts["rounds"] = [play_the_goblin(p, d) for _ in range(2)]
    facts["dirty_after_play"], facts["after_play"] = d.studio.project.is_dirty, rooms(d)
    d.key(K.S, K.MOD_CTRL)  # (saved once more: what a play-test left in the room would be in the file now)


def play_the_goblin(p: Person, d: Any) -> dict[str, Any]:
    """F4; towards the goblin until it comes; it hits; then the fight; F4."""
    d.key(K.F4)
    p.step(30)
    out: dict[str, Any] = {"mode": d.studio.mode, "start": {"hud": p.hud(), "bag": p.bag(), "gold": p.gold()}}
    goblin = p.named("Goblin")
    x0, out["seen"] = goblin.center_x, p.seen("Goblin")
    p.walk_to(330, 330, frames=400)
    for _ in range(600):  # (stand still: it comes and hits)
        if (p.hp() or 0) < 30:
            break
        p.step(1)
    out["came"] = round(x0 - goblin.center_x)
    out["hurt"] = {"hp": p.hp(), "hud": p.hud()}
    out["fight"] = p.fight("Goblin")
    out["after"] = {"hp": p.hp(), "hud": p.hud(), "bag": p.bag(), "bag_drawn": p.bag_on_screen(), "gold": p.gold()}
    d.key(K.F4)
    d.advance(3)
    out["back"] = {"mode": d.studio.mode, "goblin": made(d, "Goblin") is not None}
    return out


# ---------------------------------------------------------- 2., 3., 6. a quest over three rooms (test's _adventure)
def state(p: Person) -> dict[str, Any]:
    """Where the game stands, as far as a save has to keep it."""
    hero, quest = p.hero(), dict((p.gs.state.values.get("quests") or {}).get("lamp_key") or {})
    return {"room": p.room(), "at": [round(hero.center_x), round(hero.center_y)], "hp": p.hp(), "bag": p.bag(),
            "gold": p.gold(), "xp": p.gs.get_xp(), "quests": sorted(p.gs.state.values.get("quests") or {}),
            "quest": [quest.get("status"), quest.get("current_stage")],
            "flags": sorted(f for f, on in p.gs.state.flags.items() if on and not f.startswith("_")),
            "here": sorted(str(getattr(s, "mesh_name", "")) for s in p.sc.all_sprites if getattr(s, "mesh_name", ""))}


def look(p: Person) -> dict[str, Any]:
    return {"hud": p.hud(), "log": p.quest_log(), **state(p)}


def take_the_job(p: Person) -> None:
    facts["at_start"] = look(p)
    facts["mira_seen"] = p.seen("Mira")
    facts["job"] = p.talk_to("Mira", "I will help")
    facts["job_taken"] = look(p)
    facts["mira_again"] = p.talk_to("Mira")


def catch_the_thief(p: Person) -> None:
    facts["harbour"] = p.through("Door to Harbour")
    facts["thief_seen"] = p.seen("Thief")
    facts["thief"] = p.fight("Thief")
    facts["thief_caught"] = look(p)
    facts["key_drawn"] = p.bag_on_screen()


def bring_the_key(p: Person) -> None:
    facts["lighthouse"] = p.through("Door to Lighthouse")
    facts["keeper"] = p.talk_to("Keeper", "Here is your key")
    facts["key_given"] = look(p)


def tell_mira(p: Person) -> None:
    facts["way_back"] = [p.through("Door to Harbour"), p.named("Thief") is None, p.through("Door to Start")]
    facts["reward"] = p.talk_to("Mira", "The lamp is lit")
    facts["paid"] = look(p)
    facts["after"] = [p.talk_to("Mira"), p.through("Door to Harbour"), p.named("Thief") is None, p.through("Door to Start"),
                      p.talk_to("Mira")]
    facts["end"] = look(p)


def play_quest(p: Person) -> None:
    facts["title"] = p.title("Start Game")
    for part in (take_the_job, catch_the_thief, bring_the_key, tell_mira):
        part(p)


def save_from_the_menu(p: Person) -> None:
    """A walk to a spot of one's own; ESC, Save Game, New save, with the mouse; ESC until the menu is gone; ESC, Quit."""
    facts["walk"] = p.walk_to(400, 200)
    p.keeps_to(DESK)
    p.pause("pause.main.save", "pause.save.new")
    facts["saved_says"] = p.screen()
    for _ in range(3):
        if p.window.pause_menu.visible:
            p.press(K.ESCAPE)
    facts["saved"] = state(p)
    facts["slots"] = p.window.save_manager.list_saves()
    facts["quit"] = p.quit()


def from_elsewhere() -> list[str]:
    """Mesh's own modules this process has loaded from anywhere but the game's folder."""
    game = str(GAME.resolve()).lower()
    return sorted(name for name, module in list(sys.modules.items())
                  if name.split(".")[0] in ("engine", "mesh_cli", "mesh_net", "tooling")
                  and not str(Path(getattr(module, "__file__", None) or GAME).resolve()).lower().startswith(game))


def start_and_save(p: Person) -> None:
    facts["title"] = p.title("Start Game")
    take_the_job(p)
    catch_the_thief(p)
    save_from_the_menu(p)


def continue_and_finish(p: Person) -> None:
    facts["title"] = p.title("Continue")
    facts["continued"] = state(p)
    facts["drawn"] = {"player": p.seen("Player"), "hud": p.hud(), "log": p.quest_log(), "bag": p.bag_on_screen()}
    bring_the_key(p)
    tell_mira(p)
    facts["quit"] = p.quit()


def exported_start(p: Person) -> None:
    start_and_save(p)
    facts["elsewhere"] = from_elsewhere()


def exported_finish(p: Person) -> None:
    continue_and_finish(p)
    facts["elsewhere"] = from_elsewhere()


def browse(p: Person, project: str) -> None:
    """Mesh's own window (``python main.py`` in its folder): the project browser, and ``project`` out of it; a project it
    doesn't list yet is opened by typing its folder."""
    menu, folder = p.window.main_menu_overlay, DESK / project
    facts["browser"] = p.screen()
    wanted = project if any(line[1:].strip().startswith(project) for line in menu.get_lines()) else "Open Existing Project"
    for _ in range(12):
        if any(line.startswith(">") and line[1:].strip().startswith(wanted) for line in menu.get_lines()):
            break
        p.press(K.DOWN)
    else:
        raise AssertionError(f"no {wanted} in the project browser: {menu.get_lines()}")
    facts["listed"] = wanted == project
    p.press(K.ENTER)
    if wanted != project:
        p.window.dispatch_event("on_text", str(folder))
        p.press(K.ENTER)
    p.keeps_to(folder)  # (until the switch it was Mesh's own ``saves``: one that didn't move with it would write there)
    p.step(60)


def first_project(p: Person) -> None:
    browse(p, "lamp")
    start_and_save(p)


def second_project(p: Person) -> None:
    browse(p, "bell")
    facts["title"] = p.title("Start Game")
    take_the_job(p)
    facts["harbour"] = p.through("Door to Harbour")
    p.quick_save()
    facts["saved"] = state(p)
    facts["slots"] = p.window.save_manager.list_saves()
    facts["quit"] = p.quit()


def first_project_again(p: Person) -> None:
    browse(p, "lamp")
    continue_and_finish(p)


# ----------------------------------------------------------- 4. chased over a bridge and down stairs, fighting on each level
FEET = 18.0  # px from a character's feet up to its centre


def stand(sprite: Any) -> dict[str, Any] | None:
    """Where its feet are (m), how high, and on which floor."""
    if sprite is None:
        return None
    return {"at": [round(sprite.center_x / PX, 1), round((sprite.center_y - FEET) / PX, 1)],
            "up": round(float((sprite.mesh_entity_data or {}).get("elevation") or 0) / PX, 2),
            "floor": getattr(sprite, "mesh_hd2d_floor", None)}


def trade_blows(p: Person, name: str, hits: int) -> dict[str, Any]:
    """Stand and fight where one is until ``name`` was hit ``hits`` times and hit back at least once."""
    before, swings = len(p.blows), 0
    for _ in range(40):
        enemy, hero = p.named(name), p.hero()
        who = [target for target, _amount in p.blows[before:]]
        if enemy is None or hero is None or (who.count(name) >= hits and "Player" in who):
            break
        dx, dy = enemy.center_x - hero.center_x, enemy.center_y - hero.center_y
        if abs(dx) + abs(dy) > 60:  # (it is still on its way)
            p.step(10)
            continue
        key = (K.RIGHT if dx > 0 else K.LEFT) if abs(dx) >= abs(dy) else (K.UP if dy > 0 else K.DOWN)
        p.press(key, 0)
        p.press(K.SPACE, 30)
        swings += 1
    out = {"swings": swings, "blows": p.blows[before:], "player": stand(p.hero()), "goblin": stand(p.named(name)), "hp": p.hp()}
    out["seen"] = [p.seen("Player"), p.seen(name)]
    return out


def go(p: Person, x: float, y: float, frames: int = 900) -> str:
    return p.walk_to(x * PX, y * PX + FEET, frames=frames)


def lure(p: Person, name: str, *spots: tuple[float, float]) -> dict[str, Any]:
    """Walk these spots (m), then stand until ``name`` is beside the player: each floor it stepped on, in turn, and the
    furthest its feet were from the floors there are under it."""
    floors: list[str] = []
    gap, world = 0.0, p.window.hd2d_world

    def watch() -> None:
        nonlocal gap
        its = stand(p.named(name))
        assert its is not None, f"{name} is gone"
        if not floors or floors[-1] != its["floor"]:
            floors.append(its["floor"])
        gap = max(gap, min(abs(height - its["up"]) for height, _surface in world.heights_at(*its["at"])))

    walked = []
    for x, y in spots:
        for _ in range(60):
            walked.append(go(p, x, y, frames=12))
            watch()
            if walked[-1] != "timeout":
                break
    for _ in range(200):
        enemy, hero = p.named(name), p.hero()
        if abs(enemy.center_x - hero.center_x) + abs(enemy.center_y - hero.center_y) < 60:
            break
        p.step(4)
        watch()
    return {"walked": [w for w in walked if w != "timeout"], "floors": floors, "gap": round(gap, 2)}


def play_bridge(p: Person) -> None:
    """Up the west hill's stairs and onto the bridge: the goblin comes over it from the east hill. Back and down the stairs, a
    fight half way; out on the grass, a fight there; and up the stairs again, where it ends."""
    p.step(60)
    facts["hd2d"] = p.window.hd2d_renderer is not None
    facts["start"] = {"player": stand(p.hero()), "goblin": stand(p.named("Goblin")), "seen": p.seen("Player")}
    for part, spots in {"bridge": ((15, 16.5), (15, 23.5), (18.5, 24)), "stairs": ((15, 23.5), (15, 18.5)),
                        "grass": ((15, 13),), "hill": ((15, 23.5),)}.items():
        facts[part] = {"lured": lure(p, "Goblin", *spots), "fight": trade_blows(p, "Goblin", 2)}
        if part == "bridge":  # (in the middle of it: F5, away from there with the goblin after, F9)
            p.quick_save()
            both = [stand(p.hero()), stand(p.named("Goblin")), p.hp("Goblin")]
            go(p, 15.5, 24)
            p.step(60)
            facts["away"] = [stand(p.hero()), stand(p.named("Goblin"))]
            p.press(K.F9, 3)
            facts["saved"], facts["loaded"] = both, [stand(p.hero()), stand(p.named("Goblin")), p.hp("Goblin")]
    p.step(30)
    facts["end"] = {"goblin": stand(p.named("Goblin")), "player": stand(p.hero()), "hud": p.hud()}


# ----------------------------------------------- 5. a well-filled HD-2D room edited after a play-test, saved, opened again
def look_at(d: Any, x: float, y: float) -> tuple[float, float]:
    """Pan with the middle mouse button until the spot on the ground (m) is well inside the 3D view: where it is there."""
    for _ in range(20):
        left, right, bottom, top = d.studio.hd2d._rect()
        cx, cy = (left + right) / 2, (bottom + top) / 2
        sx, sy = d.screen((x, y, 0.0))
        if abs(sx - cx) < (right - left) * 0.3 and abs(sy - cy) < (top - bottom) * 0.3:
            return sx, sy
        dx, dy = max(-200, min(200, cx - sx)), max(-200, min(200, cy - sy))
        d.drag((cx, cy), (cx + dx, cy + dy), button=d.arcade.MOUSE_BUTTON_MIDDLE)
    raise AssertionError(f"{(x, y)} never came into view")


def on_object(d: Any, name: str) -> tuple[float, float]:
    """The middle of the picture of ``name`` in the 3D view."""
    sprite = next(s for s in d.window.scene_controller.all_sprites if getattr(s, "mesh_name", "") == name)
    x, y = sprite.center_x / PX, sprite.bottom / PX
    look_at(d, x, y)
    return d.screen((x, y, float((sprite.mesh_entity_data or {}).get("elevation") or 0) / PX + sprite.height / PX / 2))


def rooms(d: Any) -> dict[str, Any]:
    """Every room as Studio has it now (the shared player written out in each)."""
    return {key: copy.deepcopy(d.studio.project.scene(key)) for key, _label, _path in d.studio.project.rooms()}


def play_in_the_village(p: Person, d: Any) -> dict[str, Any]:
    """F4: the goblin beaten, the potion taken, in at the cottage's door and out again; F4."""
    d.key(K.F4)
    p.step(60)
    out: dict[str, Any] = {"here": sorted(state(p)["here"]), "fight": p.fight("Goblin")}
    p.approach("Potion")
    p.press(K.E, 3)
    out["bag"] = p.bag()
    out["doors"] = [p.through("Door to Cottage"), p.through("Door to Village")]
    out["left"] = state(p)
    d.key(K.F4)
    d.advance(3)
    return out


def edit_village(p: Person) -> None:
    d = Studio(p.window)
    facts["opened"] = rooms(d)
    facts["played"] = play_in_the_village(p, d)
    facts["after_play"] = rooms(d)
    facts["dirty_after_play"] = d.studio.project.is_dirty
    # place: the Sign out of the Objects tab
    d.button("Objects")
    at = look_at(d, 17, 3)
    d.button("Sign")
    d.window.dispatch_event("on_mouse_motion", *at, 0, 0)
    d.click(*at)
    d.type_into("name", "New Sign")
    d.key(K.ESCAPE)
    # paste: the goblin once more
    d.click(*on_object(d, "Goblin"))
    d.key(K.C, K.MOD_CTRL)
    at = look_at(d, 30, 3.5)
    d.window.dispatch_event("on_mouse_motion", *at, 0, 0)
    d.key(K.V, K.MOD_CTRL)
    # move: the potion, dragged
    grab, goal = on_object(d, "Potion"), d.screen((13, 5, 0.0))
    foot = d.screen((15, 3.5, 0.0))
    d.drag(grab, (grab[0] + goal[0] - foot[0], grab[1] + goal[1] - foot[1]))
    # delete: the old sign
    d.click(*on_object(d, "Sign"))
    d.key(K.DELETE)
    # a door, from the right-click menu
    d.click(*look_at(d, 34, 6), button=d.arcade.MOUSE_BUTTON_RIGHT)
    d.button("Add door to Cottage")
    facts["edited"] = rooms(d)
    for _ in range(6):  # (as many as there were edits: place, name, paste, move, delete, door)
        d.key(K.Z, K.MOD_CTRL)
    facts["undone"] = rooms(d)
    for _ in range(6):
        d.key(K.Y, K.MOD_CTRL)
    facts["redone"] = rooms(d)
    d.key(K.S, K.MOD_CTRL)
    facts["saved"] = not d.studio.project.is_dirty


def edit_village_again(p: Person) -> None:
    """Studio closed and opened again: the room as it was left, and played."""
    d = Studio(p.window)
    facts["reopened"] = rooms(d)
    d.key(K.F4)
    p.step(60)
    facts["here"] = state(p)["here"]
    facts["start"] = {**state(p), "hud": p.hud()}
    facts["fights"] = {}
    for name in ("Goblin", "Goblin 2"):
        facts["fights"][name] = {"seen": p.seen(name), **p.fight(name)}
    facts["sign"] = {**p.talk_to("New Sign"), "seen": p.seen("New Sign")}
    p.approach("Potion")
    facts["potion_seen"] = p.seen("Potion")
    p.press(K.E, 3)
    facts["bag"] = p.bag()
    facts["door"] = p.through("Door to Cottage")
    facts["cottage"] = {**state(p), "seen": p.seen("Player"), "floor": getattr(p.hero(), "mesh_hd2d_floor", None)}
    facts["way_back"] = {"room": p.through("Door to Village")}  # (the new door inside, the way back)
    facts["way_back"].update(at=state(p)["at"], seen=p.seen("Player"))
    d.key(K.F4)
    d.advance(3)
    facts["after_play"] = rooms(d)
    facts["dirty_after_play"] = d.studio.project.is_dirty


PLAYS: dict[str, Callable[[Person], None]] = {
    "edit:enemy": edit_enemy, "play:quest": play_quest, "play:bridge": play_bridge, "edit:village": edit_village,
    "edit:again": edit_village_again, "mesh:first": first_project, "mesh:second": second_project,
    "mesh:back": first_project_again, "export:start": exported_start, "export:finish": exported_finish}


def play_of(mode: str) -> Callable[[Player], None]:
    def sit_down(player: Player) -> None:
        person = Person(player.window)
        person.own_places()
        if not mode.startswith("mesh:"):  # (those start on Mesh's own project: asked as soon as another is chosen)
            person.keeps_to(DESK)
        PLAYS[mode](person)

    return sit_down
