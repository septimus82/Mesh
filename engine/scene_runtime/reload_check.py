"""F7: a hot reload checks the replacement scene before it takes the running one down.

Both reload routes (``transitions.reload_scene``, immediate, and ``scene_lifecycle_controller.handle_pending_scene_load``
for a queued reload) first load the scene the way a reload would, through the scene loader itself (an open Studio
document before the file, migration, the schema, ``validate_scene``), but strictly: a scene the loader would replace
with an empty one is refused rather than loaded empty. Only a scene that passes is then built, from that very load
(handed over here, not read again). A refused reload changes nothing: sprites, layers, subscriptions, queued events,
player, camera, game state, room memory and asset caches are as they were, and the scene keeps running.

Every attempt leaves one result on the scene controller (``last_reload_result``), the same for the person (the
hot-reload error the game and editor show) and for an AI (the editor's live read, ``last_reload``):
``{ok, reason, stage, route, scene_path, message, previous_scene_preserved, can_retry, errors, errors_total}``.

A scene that passes the check can still fail while it is built (a behaviour, a texture, the GPU): that is stage
``construction``, after the running scene was cleared, so ``previous_scene_preserved`` is false then. Reload again
once it is fixed.

D3 (TD2-S1): every room entry reads its room this same way before anything is taken down (``read``). A room that
can't be read or isn't valid is refused, the room that was running untouched; one that fails while it is built is
undone (``engine.scene_lifecycle_controller``). Either way the load raises ``RoomEntryError``, and the routes that
run in a game (doors, New Game, Continue, Retry, respawn) ``report`` it instead of letting it end the game.
"""

from __future__ import annotations

import json
from pathlib import PurePath
from typing import Any

from engine.diagnostics import error as diag_error
from engine.scene_loader import SavedRoomMissing, SceneValidationFailed
from engine.schema_validation import SchemaValidationError
from engine.swallowed_exceptions import _log_swallow

MAX_ERRORS = 10
_HANDED_OVER = "_reload_checked_scene"


def result(*, ok: bool, scene_path: str, route: str, reason: str | None = None, stage: str | None = None,
           message: str = "", preserved: bool = False, errors: list[str] | None = None) -> dict[str, Any]:
    """The outcome of one reload attempt. ``previous_scene_preserved``: the scene running before it still is."""
    errors = [str(e) for e in errors or []]
    return {"ok": ok, "reason": reason, "stage": stage, "route": route, "scene_path": scene_path, "message": message,
            "previous_scene_preserved": preserved, "can_retry": True, "errors": errors[:MAX_ERRORS],
            "errors_total": len(errors)}


def read(controller: Any, scene_path: str, *, strict: bool = True,
         ) -> tuple[dict[str, Any] | None, tuple[str, str, list[str]] | None]:
    """Load ``scene_path`` the way the scene loader does, before anything is torn down: ``(scene, None)``, or
    ``(None, (reason, detail, errors))`` when it can't be (``detail`` names the file). ``strict``: a scene that fails
    validation is refused, not replaced by the loader's empty fallback. ``(None, None)``: no scene loader to read with
    (a stand-in window)."""
    load = getattr(getattr(getattr(controller, "window", None), "scene_loader", None), "load_scene", None)
    if not callable(load):
        return None, None
    name = PurePath(scene_path).name or scene_path
    errors: list[str] = []
    try:
        scene = load(scene_path, strict=strict)
    except SavedRoomMissing as err:  # (the save is there; its room isn't: #891 P3)
        reason, detail = "scene_missing", f"{name} can't be loaded ({err})"
    except FileNotFoundError as err:
        reason, detail = "scene_missing", f"{name} doesn't exist ({err})"  # (the loader's own words: its path)
    except SceneValidationFailed as err:
        reason, detail, errors = "scene_invalid", f"{name} isn't a valid scene: {err.errors[0]}", err.errors
    except SchemaValidationError as err:
        name = PurePath(err.file_path).name  # (the room's file, or a prefabs file it needs)
        reason, detail = "schema_invalid", f"{name} doesn't match the scene format at '{err.json_pointer or '/'}': {err.message}"
        errors = [f"{err.json_pointer or '/'}: {err.message}"]
    except json.JSONDecodeError as err:
        name = PurePath(getattr(err, "file_path", name)).name
        reason, detail = "invalid_json", f"{name} isn't valid JSON (line {err.lineno}, column {err.colno}: {err.msg})"
    except UnicodeDecodeError as err:
        reason, detail = "scene_unreadable", f"{name} isn't UTF-8 text ({err.reason})"
    except OSError as err:
        reason, detail = "scene_unreadable", f"{name} can't be read ({err.strerror or err})"
    except Exception as err:  # noqa: BLE001  # REASON: the loader's other errors (a migration, a root that isn't an object) refuse the load too
        _log_swallow("RELOAD-001", f"scene refused: {scene_path} can't be loaded")
        reason, detail = "scene_invalid", f"{name} can't be loaded ({type(err).__name__}: {err})"
    else:
        return (scene if isinstance(scene, dict) else None), None
    return None, (reason, detail, errors or [detail])


def check(controller: Any, scene_path: str, route: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """``(scene, None)``: the scene as a reload would load it; ``(None, refusal)``: why it can't be, nothing changed.
    ``(None, None)``: no scene loader to check with (a stand-in window), the reload goes ahead as before."""
    scene, problem = read(controller, scene_path)
    if problem is None:
        return scene, None
    reason, detail, errors = problem
    message = (f"Scene not reloaded: {detail}. The scene that was running is still running, unchanged; fix it and "
               "reload again.")
    return None, result(ok=False, scene_path=scene_path, route=route, reason=reason, stage="preflight",
                        message=message, preserved=True, errors=errors)


def hand_over(controller: Any, scene_path: str, scene: dict[str, Any] | None) -> None:
    """Give the checked scene to the load that follows (``take``), so it is built from what was checked."""
    setattr(controller, _HANDED_OVER, (scene_path, scene) if scene is not None else None)


def take(controller: Any, scene_path: str) -> dict[str, Any] | None:
    """The scene handed over for ``scene_path`` (once), else None: the load reads it itself."""
    handed = getattr(controller, _HANDED_OVER, None)
    setattr(controller, _HANDED_OVER, None)
    return handed[1] if handed and handed[0] == scene_path else None


def publish(controller: Any, outcome: dict[str, Any]) -> None:
    """Record ``outcome`` as the last reload's, and show or clear the hot-reload error the person sees."""
    controller.last_reload_result = outcome
    window = getattr(controller, "window", None)
    if outcome["ok"]:
        controller._last_hot_reload_error_message = ""
        controller._last_hot_reload_error_scene = ""
        clear = getattr(window, "clear_hot_reload_error", None)
        if callable(clear):
            clear()
        return
    controller._last_hot_reload_error_message = outcome["message"]
    controller._last_hot_reload_error_scene = outcome["scene_path"]
    show = getattr(window, "set_hot_reload_error", None)
    if callable(show):
        show(outcome["message"], outcome["scene_path"])


class RoomEntryError(RuntimeError):
    """A room that wasn't entered (D3). ``stage``: "preflight" (it couldn't be read or isn't valid: nothing was torn
    down) or "construction" (it failed while it was built: undone). ``recovered``: the room that was running before is
    running again (untouched after a preflight refusal, entered again after a construction failure); False: the game
    is in the safe state, an empty room with nothing queued (no room before it, or that room failed too)."""

    def __init__(self, scene_path: str, message: str, *, stage: str, reason: str, recovered: bool,
                 errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.scene_path, self.stage, self.reason, self.recovered = scene_path, stage, reason, recovered
        self.errors = list(errors or [message])


def report(controller: Any, err: RoomEntryError) -> None:
    """A game's room entry failed (a door, New Game, Continue, Retry, a respawn): say so on screen, in the log and in
    the diagnostics an AI reads, naming the room. Left in the safe state with no player (nothing to play), the main
    menu opens, unless the game-over screen is about to (a respawn or Retry finishes there) or this is a Studio
    play-test (Stop goes back to editing)."""
    window = getattr(controller, "window", None)
    print(f"[Mesh][Scene] {err}")
    diag_error("scene.room_entry_refused" if err.stage == "preflight" else "scene.room_entry_failed", str(err),
               "engine.scene_runtime.reload_check", location=err.scene_path,
               context={"reason": err.reason, "stage": err.stage, "recovered": err.recovered,
                        "errors": err.errors[:MAX_ERRORS]})
    hud = getattr(window, "player_hud", None)
    if hud is not None:
        hud.enqueue_toast(str(err), seconds=8.0)
    from engine.game_runtime import defeat  # noqa: PLC0415  # (it imports this package: not at module level)

    menu = getattr(window, "main_menu_overlay", None)
    finishing = any(getattr(window, attr, None) is not None for attr in (defeat.PENDING, defeat.RETRY))
    if (menu is not None and controller._find_player_sprite() is None and not getattr(window, "game_over", False)
            and not finishing and getattr(window, "studio", None) is None):
        menu.open()
