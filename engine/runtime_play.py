"""An AI plays a Mesh Studio play-test with the player's own controls, in bounded steps (D2, #422).

D1 (``engine.runtime_debug``) lets an AI look at the running game. Here, once the person allows it in Studio's AI
panel (``StudioAIHost.gameplay_control``: separate from starting and stopping play-tests, off until turned on, for
that Studio session only), it can also act in the game, through five bounded actions:

- ``move``: hold a direction (``up``, ``down``, ``left``, ``right``) for 1 to ``MOVE_FRAMES_MAX`` frames;
- ``interact``: press the interact key once, to talk to or use what's in front of the player;
- ``advance``: press it once in a conversation, to go on to the next line;
- ``choose``: pick one of the conversation's choices (its number or its words), moving the cursor with the
  up and down keys and confirming with the interact key, as a player does;
- ``attack``: press the attack key once, as a player's attack (Combat's cooldown and aim apply: a player standing
  still aims where the game aims, not where this action says; the answer's snapshot shows the result).

Every action is the game's own input: key presses and releases sent to the window, for the keys the game binds to
``move_up`` / ``move_down`` / ``move_left`` / ``move_right``, ``interact`` and ``attack``. So the game's rules apply as they do to
a player (collisions, doors, dialogue, quests), and nothing else is reachable: no other keys, no code, no state set
directly, no project files.

``PlayDriver`` runs one action at a time on Studio's main thread, a frame at a time (``tick``, from
``Studio.on_update`` before the game's own update). Starting an action and reading how it went are each a short
request over the live-session bridge (its queue, its timeout), so a slow or frozen Studio answers ``timeout`` as for
every other request. An action is refused when the person hasn't allowed it, when Studio isn't playing, when the
game is paused or has taken the controls (a cutscene), when the person is holding the same key, when another action
is running, or when it doesn't fit what's on screen (moving or interacting during a conversation, advancing past a
choice, choosing where there are none). A running action is cancelled, its keys released, when the person takes
back the permission, the play-test stops, the game pauses or Studio closes; it never outlasts its frames. A move also
ends when Studio's window loses focus (the person clicked away: the game lets go of every key), and says so.

**Step mode:** ``wait`` lets the game run on without a key; ``until`` ends a wait or a move in the frame in which something
happens; ``hold`` keeps the game still after an action, until the next one. Studio holds it by not giving it the frame
(``PlayDriver.frame``): the game doesn't know, so no update is left out or longer. Never at the person's cost: only a play-test
an AI started is held, and ``person_plays`` (any key, a click in the game, the pad) lets it run on at once and keeps it theirs.

``request_action`` is the MCP side: start the action, wait for it, then read a snapshot (``runtime_debug``), so the
AI sees what its action did.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.game import GameWindow

Doc = dict[str, Any]

ACTIONS = ("move", "interact", "advance", "choose", "attack", "wait")
DIRECTIONS = {"up": "move_up", "down": "move_down", "left": "move_left", "right": "move_right"}
MOVE_FRAMES_MAX = 120  # two seconds at 60 frames a second
WAIT_FRAMES_MAX = 600
UNTIL = ("hit", "talk", "room")
HOLD_FRAME = 1 / 60  # s the game gets for each frame of an action with ``hold``, however long the frame took
HOLD_SECONDS = 300.0  # a hold ends by itself after that long without an action,
UNREAD_SECONDS = 10.0  # ... and after this when nobody asked how the action went: the AI's side is gone
LOOK_WAITS = 1.0  # s an action's ``look`` waits for its picture at most (after look_at_room that can take far longer)
TAP_FRAMES = 2  # a key pressed and let go, as a quick tap
SETTLE_FRAMES = 4  # frames after the last key, for the game to show what it did
RESULTS_KEPT = 20
CHOICES_MAX = 20  # a conversation's choices listed (and so choosable)
WAIT_SECONDS = 90.0  # (the MCP side) the longest it waits for an action: a slow software renderer is slow


def _refused(reason: str, message: str, **extra: Any) -> Doc:
    return {"ok": False, "mode": "live_studio", "reason": reason, "message": message, **extra}


def dialogue_view(window: Any) -> Doc:
    """The conversation on screen, if any: who says what, its choices and which one is selected."""
    box = getattr(getattr(window, "ui_controller", None), "dialogue_box", None)
    if box is None or not callable(getattr(box, "is_active", None)):
        return {"available": False, "reason": "the game has no dialogue box"}
    if not box.is_active():
        return {"available": True, "open": False}
    from engine.runtime_debug import plain  # noqa: PLC0415

    entry = box.get_current_entry() or {}
    choices = box.get_choices() if box.has_choices() else []
    return {"available": True, "open": True, "speaker": plain(entry.get("speaker") or entry.get("name")),
            "text": plain(entry.get("text")),
            "choices": [{"index": i, "text": plain(c.get("text")), "available": not c.get("disabled")}
                        for i, c in enumerate(choices[:CHOICES_MAX])],
            "selected": box.get_choice_cursor() if choices else None}


def _presses(choices: list[Doc], selected: int | None, target: int, step: int) -> int | None:
    """How many presses (``step`` +1: down, -1: up) take the choice cursor from ``selected`` to ``target``, moving as
    the game's dialogue box moves it (``DialogueBox.move_choice_cursor``): round the list, past choices that can't
    be made. None if it never gets there."""
    if selected == target:
        return 0
    count, at = len(choices), selected if selected is not None and selected >= 0 else 0
    for presses in range(1, count + 1):
        for _ in range(count):  # (one press: on to the next choice that can be made)
            at = (at + step) % count
            if choices[at]["available"]:
                break
        if at == target:
            return presses
    return None


def _not_the_choice(dialogue: Doc, target: int, text: str) -> str:
    """Why the cursor isn't on the choice that was asked for (it moved elsewhere, or the choices changed), or ""."""
    choices = dialogue.get("choices") or []
    if not dialogue.get("open") or not choices:
        return "the choice is no longer on screen"
    if dialogue.get("selected") != target:
        return f"the choice cursor is on {dialogue.get('selected')}, not {target}"
    if target >= len(choices) or choices[target]["text"] != text:
        return f"the choices changed: {target} is no longer {text!r}"
    if not choices[target]["available"]:
        return f"{text!r} can no longer be chosen"
    return ""


PANELS = {"InventoryOverlay": "the bag", "ShopPanel": "a shop", "QuestLog": "the quest log",
          "CharacterPanel": "the character panel", "MenuStackOverlay": "a menu", "MonsterBattleOverlay": "a battle"}


FADE = "TransitionFadeOverlay"  # (a door's fade: it takes the keys while it runs and ends by itself: no person closes it)


def open_panels(window: "GameWindow") -> list[Doc]:
    """The panels that have the player's keys now (a bag, a shop, a menu, ...): what the game itself calls blocking
    (``UIElement.blocks_input``, as ``UIController.input_blocked`` reads it), except the conversation box, which
    ``dialogue_view`` reports, and a door's fade (``room_is_changing``). While one is open, pressing interact does that
    panel's own thing (equips an item), not what it does in the world."""
    try:
        ui = window.ui_controller
    except AttributeError:  # (a window with no UI controller has no panels)
        return []
    elements = getattr(ui, "ui_elements", None)
    return [{"panel": PANELS.get(type(element).__name__, type(element).__name__), "kind": type(element).__name__}
            for element in (elements if isinstance(elements, list) else [])
            if element is not getattr(ui, "dialogue_box", None) and type(element).__name__ != FADE
            and bool(getattr(element, "blocks_input", False))]


def room_is_changing(window: "GameWindow") -> bool:
    """A door's fade is running: the game takes no keys until it ends, in a moment, by itself."""
    try:
        elements = window.ui_controller.ui_elements
    except AttributeError:
        return False
    return any(type(e).__name__ == FADE and bool(getattr(e, "blocks_input", False)) for e in elements) \
        if isinstance(elements, list) else False

def _player(window: Any) -> Any:
    finder = getattr(window.scene_controller, "_find_player_sprite", None)
    return finder() if callable(finder) else None


def _where(window: Any) -> Doc:
    player = _player(window)
    scene = getattr(window.scene_controller, "current_scene_path", None)
    at = [round(float(player.center_x), 1), round(float(player.center_y), 1)] if player is not None else None
    return {"scene": str(scene) if scene else None, "player": at}


class PlayDriver:
    """The AI's hands in a play-test: one bounded action at a time, as key presses, a frame at a time."""

    def __init__(self, studio: Any) -> None:
        self.studio = studio
        self.running: Doc | None = None  # {"id", "request", "steps", "step", "frames", "held", "before", ...}
        self.results: dict[str, Doc] = {}
        self._count = 0
        self.held_until: float | None = None  # (time.monotonic()) the game stands still for the AI until then
        self._unread = ""  # the action whose hold waits for somebody to read how it went
        self.persons = True  # the person has the game: no hold (Studio says so at the start: who started the play-test)
        self._pressing = False  # a key going down now is the AI's

    @property
    def window(self) -> Any:
        return self.studio.window

    # ------------------------------------------------------------------ starting one
    def start(self, request: Doc) -> Doc:
        """Check the request against what's on screen and start it; or say why not (nothing is pressed then)."""
        if self.studio.mode != "play":
            return _refused("not_playing", "Mesh Studio isn't play-testing, so there's no game to play. "
                                           "debug_start_playtest starts one (if the person allowed it).")
        if self.running is not None:
            return _refused("action_running", "Another action is still running; wait for it (its result says when "
                                              "it's done).", action_id=self.running["id"])
        waits, until, hold = request.get("action") == "wait", request.get("until") or [], request.get("hold", False)
        if not isinstance(until, list) or any(u not in UNTIL for u in until) or not isinstance(hold, bool) or (
                until and request.get("action") not in ("move", "wait")):
            return _refused("invalid_action", f"until is a list of {', '.join(UNTIL)}, for move and wait; hold is true or "
                                              "false.")
        if hold and self.persons:
            return _refused("person_playing", "The person has this game (they started it, pressed a key in it, or used the gamepad: "
                                              "a stick that isn't at rest counts), so it isn't held still and nothing was done. "
                                              "They can click \"Let the AI go on\" on the play bar. Actions without hold work as "
                                              "always.")
        problem = self._game_problem(waits) or (None if waits else self._panel_problem())
        if problem:
            return problem
        planned = self._plan(request)
        if "reason" in planned:
            return planned
        held = self._keys_down()
        clash = sorted({key for kind, key, _ in planned["steps"] if kind == "press"} & held)
        if clash:
            return _refused("person_using_controls", "The person is holding a key this action needs; nothing was "
                                                     "pressed.")
        planned["request"].update({"until": until} if until else {}, **({"hold": True} if hold else {}))
        self.held_until = None
        self._count += 1
        action_id = f"a{self._count}"
        self.running = {"id": action_id, "request": planned["request"], "steps": planned["steps"], "step": 0,
                        "left": None, "held": None, "frames": 0, "before": _where(self.window),
                        "target": planned.get("target"), "target_text": planned.get("target_text"),
                        "started_at": round(time.time(), 3), "hold": hold, "until": until, "stopped_by": "time", "event": None,
                        "talking": bool(dialogue_view(self.window).get("open")), "emitted": self.window.event_bus.emitted,
                        # (a fade already running is a door gone through: its end is the other room)
                        "room": None if room_is_changing(self.window) else _where(self.window)["scene"]}
        if "hit" in until:  # (the one event of every hit, by Health or a game's own)
            self.running["unsubscribe"] = self.window.event_bus.subscribe("damage_applied", self._hit)
        return {"ok": True, "mode": "live_studio", "action_id": action_id, "status": "running",
                "action": planned["request"]}

    def _plan(self, request: Doc) -> Doc:
        """The request as key steps (``("press", key, frames)`` / ``("wait", None, frames)`` /
        ``("check", None, 0)``), or the refusal."""
        action = request.get("action")
        if action not in ACTIONS:
            return _refused("invalid_action", f"action must be one of {', '.join(ACTIONS)}, not {action!r}.")
        if action == "wait":
            frames = request.get("frames", 30)
            if isinstance(frames, bool) or not isinstance(frames, int) or not 1 <= frames <= WAIT_FRAMES_MAX:
                return _refused("invalid_action", f"frames must be a whole number from 1 to {WAIT_FRAMES_MAX}, not {frames!r}.")
            return {"request": {"action": "wait", "frames": frames}, "steps": [("wait", None, frames)]}
        dialogue = dialogue_view(self.window)
        talking = bool(dialogue.get("open"))
        choices = dialogue.get("choices") or []
        if action == "move":
            direction, frames = request.get("direction"), request.get("frames", 30)
            if direction not in DIRECTIONS:
                return _refused("invalid_action", f"direction must be one of {', '.join(DIRECTIONS)}, "
                                                  f"not {direction!r}.")
            if isinstance(frames, bool) or not isinstance(frames, int) or not 1 <= frames <= MOVE_FRAMES_MAX:
                return _refused("invalid_action", f"frames must be a whole number from 1 to {MOVE_FRAMES_MAX}, "
                                                  f"not {frames!r}.")
            if talking:
                return _refused("dialogue_open", "A conversation is on screen, so the player can't move: advance "
                                                 "or choose first.", dialogue=dialogue)
            key = self._key(DIRECTIONS[direction])
            if key is None:
                return _refused("no_key", f"The game binds no key to {DIRECTIONS[direction]}.")
            return {"request": {"action": "move", "direction": direction, "frames": frames},
                    "steps": [("press", key, frames), ("wait", None, SETTLE_FRAMES)]}
        if action == "attack":
            if talking:
                return _refused("dialogue_open", "A conversation is on screen, so the player can't attack: advance "
                                                 "or choose first.", dialogue=dialogue)
            attack = self._key("attack")
            if attack is None:
                return _refused("no_key", "The game binds no key to attack.")
            return {"request": {"action": "attack"},
                    "steps": [("press", attack, TAP_FRAMES), ("wait", None, SETTLE_FRAMES)]}
        interact = self._key("interact")
        if interact is None:
            return _refused("no_key", "The game binds no key to interact.")
        tap = [("press", interact, TAP_FRAMES), ("wait", None, SETTLE_FRAMES)]
        if action == "interact":
            if talking:
                return _refused("dialogue_open", "A conversation is on screen: advance or choose instead.",
                                dialogue=dialogue)
            return {"request": {"action": "interact"}, "steps": tap}
        if action == "advance":
            if not talking:
                return _refused("no_dialogue", "There's no conversation on screen to advance.")
            if choices:
                return _refused("choice_needed", "This line waits for a choice: choose one.", dialogue=dialogue)
            return {"request": {"action": "advance"}, "steps": tap}
        # choose
        if not talking or not choices:
            return _refused("no_choices", "There's no choice on screen to make.", dialogue=dialogue)
        wanted = request.get("choice")
        matches = [c for c in choices if c["index"] == wanted or (isinstance(wanted, str) and c["text"] == wanted)] \
            if not isinstance(wanted, bool) else []
        can = [c for c in matches if c["available"]]
        if len(can) > 1:  # (the same words twice, and either can be chosen: not for this to guess)
            return _refused("choice_ambiguous", f"{wanted!r} is the words of choices {', '.join(str(c['index']) for c in can)}"
                                                ": choose by its number.", dialogue=dialogue)
        target = can[0] if can else (matches[0] if matches else None)  # (of the same words, the one that can be chosen)
        if target is None or not target["available"]:
            return _refused("choice_not_available", f"{wanted!r} isn't one of the choices that can be made now.",
                            dialogue=dialogue)
        selected = dialogue.get("selected")
        routes = [(n, action) for action, step in (("move_down", 1), ("move_up", -1))
                  if (n := _presses(choices, selected, target["index"], step)) is not None]
        presses, action_name = min(routes, default=(None, ""))  # (the shorter way round; down when equal)
        if presses is None:
            return _refused("choice_not_available", f"{wanted!r} can't be reached with the choice cursor.",
                            dialogue=dialogue)
        key = self._key(action_name) if presses else None
        if presses and key is None:
            return _refused("no_key", "The game binds no key to move the choice cursor.")
        steps: list[tuple[str, Any, int]] = []
        for _ in range(presses):
            steps += [("press", key, TAP_FRAMES), ("wait", None, TAP_FRAMES)]
        steps += [("check", None, 0)] + tap
        return {"request": {"action": "choose", "choice": target["index"], "text": target["text"]},
                "steps": steps, "target": target["index"], "target_text": target["text"]}

    # ------------------------------------------------------------------ running it, a frame at a time
    def frame(self, dt: float) -> bool:
        """One frame of the play-test (Studio's on_update): the running action's keys. True when the window mustn't give the
        game this frame too: it is held, or an action with ``hold`` runs, whose frames are all ``HOLD_FRAME`` long."""
        if not self.persons and self.window.input_controller.gamepad_in_use():
            self.person_plays()
        self.tick()
        if self.held_until is not None and time.monotonic() < self.held_until:
            self.window.audio.update(dt)  # (a song's fade goes on, as in the pause menu)
            return True
        self.held_until = None
        if self.running is None or not self.running["hold"]:
            return False
        self.window.on_update(HOLD_FRAME)
        return True

    def person_plays(self) -> None:
        """The person pressed a key, clicked in the game or used the pad: it runs on, and is theirs until they give it back
        (``Studio.let_ai_go_on``) or the next play-test. An action without ``hold`` goes on beside them, as always."""
        if self._pressing:
            return
        if self.held_until is not None or (self.running is not None and self.running["hold"]):
            self.cancel("the person plays on themselves")
        if not self.persons:
            self.persons = True
            self.studio.person_has_the_game()

    def _hit(self, _event: Any) -> None:
        """Somebody is hit while an action runs until then: the first hit's event, read at once (the log keeps the last 50)."""
        from engine.runtime_debug import _events  # noqa: PLC0415

        run = self.running
        if run is not None and run["event"] is None:
            made = _events(self.window, run["emitted"], 50)["items"]
            run["event"], run["stopped_by"] = next(e for e in made if e["type"] == "damage_applied"), "hit"

    def _happened(self, run: Doc) -> bool:
        """Whether the last update brought something of the action's ``until``, and what (``stopped_by``, ``event``)."""
        window, until = self.window, run["until"]
        if run["event"]:
            return True
        talked, run["talking"] = run["talking"], "talk" in until and bool(dialogue_view(window).get("open"))
        if run["talking"] and not talked:
            run["stopped_by"] = "talk"
        elif "room" in until and _where(window)["scene"] != run["room"] and not room_is_changing(window):
            run["stopped_by"] = "room"
        return bool(run["stopped_by"] != "time")

    def tick(self) -> None:
        """One frame: Studio's on_update, before the game updates."""
        run = self.running
        if run is None:
            return
        if self.studio.mode != "play":
            self.cancel("the play-test stopped")
            return
        if run["until"] and self._happened(run):
            self._finish("done")
            return
        waits = run["request"]["action"] == "wait"
        problem = self._game_problem(waits)
        if problem:
            self._finish("cancelled", problem["message"])
            return
        run["frames"] += 1
        steps = run["steps"]
        while True:
            if run["left"] is not None:  # (in a step: a key held, or frames waited, for its frames)
                run["left"] -= 1
                if run["left"] > 0:
                    return
                if steps[run["step"]][0] == "press":
                    self._release()
                run["step"], run["left"] = run["step"] + 1, None
            if run["step"] >= len(steps):
                run["frames"] -= waits or run["hold"]  # (the updates it had: this frame's isn't one)
                self._finish("done")
                return
            kind, key, frames = steps[run["step"]]
            if kind == "check":  # (confirm only the choice that was asked for, still there and still available)
                wrong = _not_the_choice(dialogue_view(self.window), run["target"], run["target_text"])
                if wrong:
                    self.cancel(f"{wrong}: nothing was chosen")
                    return
                run["step"] += 1
                continue
            if kind == "press":
                self._press(key)  # (down for this frame's update and the next frames - 1)
            run["left"] = frames
            return

    def cancel(self, why: str) -> None:
        """Stop the running action, if any, and let go of its key; a game held still runs on."""
        if self.running is not None:
            self._finish("cancelled", why, hold=False)
        self.held_until = None

    def focus_lost(self) -> None:
        """Studio's window lost focus, and with it every key held in the game: a move still under way ends here. (The
        other actions only tap: what the key did, it did as it went down.)"""
        run = self.running
        if run is not None and run["held"] is not None and run["request"]["action"] == "move":
            self._finish("cancelled", "Mesh Studio's window lost focus, which lets go of every key, so the player moved for "
                        f"{run['frames']} of its {run['request']['frames']} frames")

    def status(self, action_id: str) -> Doc:
        if self.held_until is not None and action_id == self._unread:
            self.held_until, self._unread = time.monotonic() + HOLD_SECONDS, ""
        if self.running is not None and self.running["id"] == action_id:
            return {"ok": True, "mode": "live_studio", "action_id": action_id, "status": "running",
                    "frames": self.running["frames"]}
        result = self.results.get(action_id)
        if result is None:
            return _refused("action_not_found", f"No action {action_id!r} (Studio keeps the last {RESULTS_KEPT}).")
        return result

    def _finish(self, status: str, why: str = "", *, hold: bool = True) -> None:
        run = self.running
        assert run is not None
        self._release()
        if "unsubscribe" in run:
            run["unsubscribe"]()
        self.running = None
        result: Doc = {"ok": status == "done", "mode": "live_studio", "action_id": run["id"], "status": status,
                       "action": run["request"], "frames": run["frames"], "before": run["before"],
                       "after": _where(self.window), "dialogue": dialogue_view(self.window)}
        if run["until"] and status == "done":
            result.update({"stopped_by": run["stopped_by"]}, **({"event": run["event"]} if run["stopped_by"] == "hit" else {}))
        if run["hold"]:  # (a game paused or over stands still by itself, and its menu has to answer)
            if hold and not self.window.paused and not self.window.game_over:
                self.held_until, self._unread = time.monotonic() + UNREAD_SECONDS, run["id"]
            result["held"] = self.held_until is not None
        if why:
            result.update(reason="cancelled", message=f"Cancelled: {why}.")
        self.results[run["id"]] = result
        for old in list(self.results)[:-RESULTS_KEPT]:
            del self.results[old]

    # ------------------------------------------------------------------ the game's own controls
    def _manager(self) -> Any:
        return getattr(self.window.input_controller, "manager", None)

    def _key(self, action: str) -> int | None:
        """The first key the game binds to ``action``."""
        manager = self._manager()
        bindings = manager.get_bindings() if manager is not None and hasattr(manager, "get_bindings") else {}
        keys = bindings.get(action) or []
        return int(keys[0]) if keys else None

    def games_own_key(self, key: int) -> bool:
        """Whether the game uses ``key``: for an action, or for a skill of the player's AutoAttack (those are no actions)."""
        skills = {getattr(behaviour, name, None) for behaviour in getattr(_player(self.window), "mesh_behaviours_runtime", None) or ()
                  for name in ("heavy_key", "guard_key")}
        return key in skills or any(key in keys for keys in self._manager().get_bindings().values())

    def _keys_down(self) -> set[int]:
        manager = self._manager()
        getter = getattr(manager, "get_keys_down", None)
        return set(getter()) if callable(getter) else set()

    def _press(self, key: int) -> None:
        run = self.running
        if run is not None:
            run["held"], self._pressing = key, True
            try:
                self.window.dispatch_event("on_key_press", key, 0)
            finally:
                self._pressing = False

    def _release(self) -> None:
        run = self.running
        if run is not None and run.get("held") is not None:
            key, run["held"] = run["held"], None
            self.window.dispatch_event("on_key_release", key, 0)

    def _panel_problem(self) -> Doc | None:
        """Why no action may start: a panel has the keys, so what the action presses would go to it (interact would
        equip an item in the bag), not to the world. Checked when an action starts, not while one runs: an interact
        that opens a shop has done what it was for."""
        if room_is_changing(self.window):
            return _refused("room_changing", "The room is changing (a door's fade is running): wait a moment, then try "
                                             "again. Nothing was pressed.")
        panels = open_panels(self.window)
        if not panels:
            return None
        names = ", ".join(p["panel"] for p in panels)
        return _refused("panel_open", f"{names[0].upper() + names[1:]} is open and takes the player's keys: what this "
                                      "action presses would go to it, not to the game world. Nothing was pressed. "
                                      "The person closes it (its own key, or Escape) first.", panels=panels)

    def _game_problem(self, waits: bool = False) -> Doc | None:
        window = self.window
        if window.paused:
            return _refused("game_paused", "The game is paused (its menu is open): it takes no play until it's "
                                           "resumed.")
        if window.game_over:
            return _refused("game_over", "The game is over: stop and start a new play-test.")
        controller = window.input_controller
        locked = getattr(controller, "is_input_locked", None)
        if not waits and callable(locked) and locked():
            return _refused("input_locked", "The game has taken the player's controls (a cutscene): wait for it.")
        return None


# --------------------------------------------------------------------- from outside (the MCP tool)

def _look(root: str | Path) -> Doc:
    """``{"look", "picture"}`` of the game now: its words alone, with ``no_picture`` (why), where there can't be one."""
    from engine.runtime_debug import request_look  # noqa: PLC0415

    until = time.monotonic() + LOOK_WAITS
    while (seen := request_look(root)).get("reason") == "too_soon" and time.monotonic() + float(seen["wait_s"]) < until:
        time.sleep(float(seen["wait_s"]))  # (four a second at most: here Mesh does the waiting)
    if seen.get("ok") is not True:
        seen = {**request_look(root, picture=False), "no_picture": str(seen.get("message"))}
    picture = seen.pop("picture", None)
    return {"look": seen, **({"picture": picture} if picture else {})}


def request_action(root: str | Path = ".", request: Doc | None = None, *, wait: float = WAIT_SECONDS,
                   poll: float = 0.05, request_id: str = "", look: bool = False) -> Doc:
    """Start ``request`` in the Mesh Studio that has the project open, wait for it, and add a snapshot of the game
    afterwards (``runtime_debug``), or with ``look`` what ``debug_look`` shows instead:
    ``{"ok", "action": <its result>, "snapshot": ...}``, or the refusal."""
    from engine import authoring_session  # noqa: PLC0415

    info, failure = authoring_session._studio(root)
    if failure:
        return failure
    started = authoring_session._call(info, "POST", "/live/debug/act", dict(request or {}), request_id=request_id)
    if started.get("ok") is not True:
        return started
    action_id = str(started["action_id"])
    deadline = time.monotonic() + wait
    result = started
    while result.get("status") == "running":
        if time.monotonic() > deadline:
            authoring_session._call(info, "POST", "/live/debug/act/cancel", {"action_id": action_id})
            result = authoring_session._call(info, "GET", f"/live/debug/act?id={action_id}")
            return {**result, "ok": False, "reason": "action_timeout",
                    "message": f"The action didn't finish within {wait:g} s, so it was cancelled."}
        time.sleep(poll)
        result = authoring_session._call(info, "GET", f"/live/debug/act?id={action_id}")
        if result.get("ok") is False and result.get("status") is None:  # (Studio didn't answer, or forgot it)
            return result
    after = _look(root) if look else {"snapshot": authoring_session._call(info, "GET", "/live/debug/snapshot?events=10")}
    return {"ok": result.get("ok") is True, "mode": "live_studio", "action": result, **after}
