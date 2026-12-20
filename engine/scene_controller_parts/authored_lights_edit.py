"""The legacy editor's light and occluder edits, brought to the authored copy a save writes (#947, after #945).

The editor edits the runtime scene as it always did; each committed edit (and its undo and redo) is then replayed on
the authored copy through ``SceneController.apply_authored_edit(..., only="authored")``, so the authored value is the
authored one plus the edit, never copied from the runtime scene.

Injected lights. ``_apply_theme_runtime`` (scene_controller_parts/encounter_resolution.py) sets
``scene_data["lights"]`` for a themed room **only when the scene has no ``lights`` key**; the runtime list is then
exactly the injected entries and the authored copy has no key. So with ``n = len(runtime lights) - len(authored
lights)`` (authored length 0 when the key is absent) runtime index ``i`` is authored index ``i - n``, and an edit of an
injected entry (``i < n``) is not an authored edit: it never writes the file.

Recorded, not changed: once a light is added in a themed room the authored scene has a ``lights`` key, so on the next
load the theme's ambient light is no longer injected and the room looks different.
"""

from __future__ import annotations

import copy
from typing import Any, Callable

from engine.logging_tools import get_logger

logger = get_logger(__name__)


def has_authored_edit(sc: Any) -> bool:
    # (a scene-controller stub in an older test has no authored copy: nothing to bring along)
    return sc is not None and callable(getattr(sc, "apply_authored_edit", None)) and isinstance(
        getattr(sc, "_loaded_scene_source_data", None), dict)


def _skip(what: str) -> None:
    logger.debug("authored copy not edited (%s): the scene controller has no authored copy (a stub)", what)


def authored_light_at(sc: Any, index: Any, n: int) -> dict[str, Any] | None:
    """The authored light for runtime index ``index`` (None for an injected entry or when there is none)."""
    if not has_authored_edit(sc) or not isinstance(index, int) or index < n:
        return None
    lights = sc._loaded_scene_source_data.get("lights")
    i = index - n
    if isinstance(lights, list) and 0 <= i < len(lights):
        light: Any = lights[i]
        if isinstance(light, dict):
            return dict(light)
    return None


def injected_light_count(sc: Any) -> int:
    """How many entries at the front of the runtime lights the authored copy does not have (see the module doc)."""
    if not has_authored_edit(sc):
        return 0
    runtime = sc.loaded_scene_data.get("lights") if isinstance(sc.loaded_scene_data, dict) else None
    authored = sc._loaded_scene_source_data.get("lights")
    return max(0, (len(runtime) if isinstance(runtime, list) else 0) - (len(authored) if isinstance(authored, list) else 0))


def authored_lights_absent(sc: Any) -> bool:
    """Whether the authored copy has no ``lights`` key (recorded in an add command so its undo can restore that)."""
    return has_authored_edit(sc) and "lights" not in sc._loaded_scene_source_data


def _edit_list(sc: Any, key: str, mutate: Callable[[list[Any]], None]) -> None:
    def edit(work: Any) -> list[Any]:
        items: list[Any] = work if isinstance(work, list) else []
        mutate(items)
        return items

    sc.apply_authored_edit(key, edit, default=[], only="authored")


def route_light_command(sc: Any, cmd: dict[str, Any], *, undo: bool, n: int) -> None:
    """Replay a light command (AddLight, DeleteLight, EditLight, MoveLight) or its inverse (``undo``) on the authored
    lights. ``n`` is ``injected_light_count`` taken before the runtime edit."""
    if not has_authored_edit(sc):
        _skip("light command")
        return
    recorded = cmd.get("authored_light_offset")  # (n when the command was made: the history is a stack, so it still holds)
    if isinstance(recorded, int):
        n = recorded
    ctype = cmd.get("type")
    index = cmd.get("index")
    if not isinstance(index, int) or index < n:
        return  # an injected entry (or no index): not an authored edit
    # runtime index -> authored index (see the module doc). NOTE, recorded and not changed: once a light is added in a
    # themed room the authored scene has a ``lights`` key, so a reload no longer injects the theme light.
    i = index - n

    def add(work: list[Any]) -> None:
        # an undo of a delete restores the AUTHORED entry recorded at delete time, never the runtime copy (which may
        # carry runtime-only changes such as ``enabled``)
        light = cmd.get("authored_light") if undo and "authored_light" in cmd else cmd.get("light")
        if isinstance(light, dict):
            work.insert(min(i, len(work)), copy.deepcopy(light))

    def remove(work: list[Any]) -> None:
        if 0 <= i < len(work):
            work.pop(i)

    def put(field: str, value: Any, drop: bool = False) -> Callable[[list[Any]], None]:
        def mutate(work: list[Any]) -> None:
            if 0 <= i < len(work) and isinstance(work[i], dict):
                if drop:
                    work[i].pop(field, None)  # the authored light never had this field: undo takes it away again
                else:
                    work[i][field] = copy.deepcopy(value)
        return mutate

    def move(pos: Any) -> Callable[[list[Any]], None]:
        def mutate(work: list[Any]) -> None:
            if 0 <= i < len(work) and isinstance(work[i], dict) and pos:
                work[i]["x"], work[i]["y"] = pos
        return mutate

    if ctype == "AddLight":
        _edit_list(sc, "lights", remove if undo else add)
        authored = sc._loaded_scene_source_data
        if undo and cmd.get("authored_lights_absent") and authored.get("lights") == []:
            del authored["lights"]  # the room had no lights key before the add: leave the file as it was
    elif ctype == "DeleteLight":
        _edit_list(sc, "lights", add if undo else remove)
    elif ctype == "EditLight" and isinstance(cmd.get("field"), str):
        _edit_list(sc, "lights", put(cmd["field"], cmd.get("before" if undo else "after"),
                                     drop=undo and bool(cmd.get("before_absent"))))
    elif ctype == "MoveLight":
        _edit_list(sc, "lights", move(cmd.get("from" if undo else "to")))


def route_occluder_command(sc: Any, cmd: dict[str, Any], *, apply: Callable[[dict[str, Any], dict[str, Any]], None],
                           drop_if_empty: bool = False) -> None:
    """Replay an occluder edit ``{"kind", "payload"}`` (already inverted by the caller for an undo) on the authored
    occluders with the editor's ``apply_occluder_command`` (``apply``: the runtime scene core does not import the editor
    modules). There is no injection for occluders: indexes are the same in both copies. ``drop_if_empty``: an undo of
    the first polygon in a room that had no ``occluders`` key removes the key again."""
    if not has_authored_edit(sc):
        _skip("occluder command")
        return
    _edit_list(sc, "occluders", lambda work: apply({"occluders": work}, cmd))
    authored = sc._loaded_scene_source_data
    if drop_if_empty and authored.get("occluders") == []:
        del authored["occluders"]
