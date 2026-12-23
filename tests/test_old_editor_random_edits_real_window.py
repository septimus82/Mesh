"""Random runs of the legacy editor's tools and the console's commands: what the editor shows is in the saved room, or named.

After each run the room is saved and loaded again in a new game, and compared with what was shown before. Nothing here knows
how a save finds the edits. ``MESH_EDIT_RUNS`` runs more than the few of a test run."""

from __future__ import annotations

import copy
import json
import os
import random
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest

from tests._game_window_live import dispose_game_window
from tests.test_live_saves_only_edits_real_window import Editor, _console, pytestmark  # noqa: F401  # (the gpu lane)
from tests.test_room_save_only_edits_real_window import ROOM, project  # noqa: F401  # (a fixture)

LAMP = {"id": "lamp", "name": "Lamp", "sprite": "assets/placeholder.png", "x": 40, "y": 140, "behaviours": ["LightSource"],
        "behaviour_config": {"LightSource": {"radius_px": 90.0}}}
THINGS = [LAMP, {"name": "Loot", "sprite": "assets/placeholder.png", "x": 72, "y": 40, "scale": 1.0},
          {"id": "twin", "name": "A", "sprite": "assets/placeholder.png", "x": 104, "y": 40},
          {"id": "twin", "name": "B", "sprite": "assets/placeholder.png", "x": 136, "y": 40}]
LOOKS = ("shadow_enabled", "shadow_contact_enabled", "shadow_ao_enabled", "depth_tint_enabled", "depth_tint_strength",
         "outline_enabled", "outline_strength", "outline_radius_px")
BY_THE_INSPECTOR = ("scene LightSource.", "scene layer", "scene sprite")  # (only to tell what was edited there)


@pytest.fixture()
def editor(project: Path) -> Iterator[Editor]:  # noqa: F811
    from engine.editor.live_bridge_lifecycle import stop_live_bridge
    from engine.json_io import write_json_atomic

    room = project / ROOM
    scene = json.loads(room.read_text(encoding="utf-8"))
    scene["entities"] += THINGS
    write_json_atomic(room, scene)
    opened = Editor(project)
    try:
        yield opened
    finally:
        stop_live_bridge(opened.editor)
        dispose_game_window(opened.window)


# --------------------------------------------------------------------------------------------------- what is shown


def _shown(editor: Editor) -> dict[str, list[dict[str, Any]]]:
    """Every object by its id or name, as the game and the editor's panels have it."""
    out: dict[str, list[dict[str, Any]]] = {}
    in_scene: dict[str, list[dict[str, Any]]] = {}
    for entry in editor.sc.loaded_scene_data["entities"]:
        in_scene.setdefault(str(entry.get("id") or entry.get("name")), []).append(entry)
    for sprite in editor.sc.all_sprites:
        data = sprite.mesh_entity_data
        label = str(data.get("id") or sprite.mesh_name)
        look = {"x": round(sprite.center_x, 3), "y": round(sprite.center_y, 3), "scale": sprite.scale, "angle": sprite.angle % 360,
                "name": sprite.mesh_name, "alpha": data.get("alpha"), "tag": data.get("tag") or None, "sprite": data.get("sprite"),
                "tags": data.get("tags") or None,
                "layer": next((name for name, layer in editor.sc.layers.items() if sprite in layer), None)}
        for key in ("collision_poly", "occluder_poly"):
            look[key] = [[float(x), float(y)] for x, y in data.get(key) or []]
        for behaviour in sprite.mesh_behaviours_runtime:
            for key, value in behaviour.config.items():
                if value not in (None, "", [], {}):
                    look[f"{behaviour.mesh_behaviour_type}.{key}"] = value
        number = len(out.setdefault(label, []))
        entries = in_scene.get(label, [])
        entry = entries[number] if number < len(entries) else data
        for key in (*LOOKS, "layer", "sprite", "render_layer", "depth_z", "dialogue", "solid"):
            look[f"scene {key}"] = entry.get(key) or None
        for key, value in ((entry.get("behaviour_config") or {}).get("LightSource") or {}).items():
            look[f"scene LightSource.{key}"] = value
        look["interact_label"] = data.get("interact_label") or entry.get("interact_label") or None
        look["scene parts"] = {k: v for k, v in (entry.get("components") or {}).items() if k != "transform"}
        out[label].append(json.loads(json.dumps(look)))
    return out


def _told(thing: dict[str, Any]) -> str:
    return json.dumps({k: v for k, v in thing.items() if not k.startswith(BY_THE_INSPECTOR)}, sort_keys=True)


def _with_what_only_the_inspector_shows(now: dict[str, Any], opened: dict[str, Any]) -> dict[str, Any]:
    """Some of its fields change what the panels show and not the object: that is what was edited."""
    return {**now, **{key: now.get(f"scene {key}") for key in now
                      if f"scene {key}" in now and now[f"scene {key}"] != opened.get(f"scene {key}") and now[key] == opened.get(key)},
            **{key[6:]: value for key, value in now.items() if key.startswith("scene LightSource.") and value != opened.get(key)}}


def _rest(editor: Editor) -> dict[str, Any]:
    scene = editor.sc.loaded_scene_data
    tiles = getattr(editor.sc.tilemap_instance, "layer_data", None) or {}
    return json.loads(json.dumps({"lights": scene.get("lights") or [], "occluders": scene.get("occluders") or [],
                                  "background_planes": scene.get("background_planes") or [],
                                  "settings": scene.get("settings") or {}, "tiles": {k: list(v) for k, v in tiles.items()}}))


# ---------------------------------------------------------------------------------------------------- what is done


def _tools(editor: Editor, rng: random.Random) -> dict[str, Callable[[], Any]]:
    from engine.editor.editor_actions import run_editor_action
    from engine.editor.editor_actions_parts import hd2d_actions
    from engine.editor.inspector_components_model import (
        INTERACTION_FIELDS,
        LIGHT_SOURCE_FIELDS,
        RENDER_FIELDS,
        TRANSFORM_FIELDS,
        _set_nested_value,
    )
    from engine.editor_runtime import ops

    FIELDS = [*TRANSFORM_FIELDS, *RENDER_FIELDS, *INTERACTION_FIELDS, *LIGHT_SOURCE_FIELDS]

    ed, sc, key = editor.editor, editor.sc, editor.key

    def pick() -> Any:
        sprite = rng.choice([s for s in sc.all_sprites if s.mesh_name != "Player"] or list(sc.all_sprites))
        label = sprite.mesh_entity_data.get("id") or sprite.mesh_name
        ed.selected_entity, ed._primary_entity_id, ed._primary_selected_id = sprite, label, label
        ed._selected_entity_ids = [label]
        return sprite

    def on(tool: Callable[[Any], Any]) -> Callable[[], Any]:
        return lambda: tool(pick())

    def number(sprite: Any) -> str:
        return str(list(sc.all_sprites).index(sprite))

    def setting(sprite: Any) -> tuple[str, str, Any] | None:
        for behaviour in sprite.mesh_behaviours_runtime:
            for name, value in behaviour.config.items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    return behaviour.mesh_behaviour_type, name, value
        return None

    def change(sprite: Any) -> None:
        if (found := setting(sprite)) is not None:
            ed.inspector.update_param(found[0], found[1], found[2] + rng.randint(1, 3))

    def beh_set(sprite: Any) -> None:
        from engine.console_runtime.handlers_behaviour import handle_beh

        if (found := setting(sprite)) is not None:
            handle_beh(editor.window.console_controller, ["set", number(sprite), found[0], found[1], str(found[2] + 1)])

    def shape(sprite: Any) -> None:
        field = rng.choice(("collision_poly", "occluder_poly"))
        before = sprite.mesh_entity_data.get(field)
        after = rng.choice([[], [[0.0, 0.0], [8.0, 0.0], [8.0, float(rng.randint(4, 12))]]])
        ed.shape.apply_shape_payload(sprite, field, after)
        ed._push_command({"type": "EditShape", "entity_name": sprite.mesh_name, "field": field, "before": before, "after": after})

    def inspector(sprite: Any) -> None:
        ed.panels.right_tab = "Inspector"
        ed._component_inspector_index = rng.randint(0, 24)
        for symbol in rng.choice(([key.RIGHT], [key.LEFT], [key.ENTER, key.ENTER], [key.R], [key.DELETE])):
            ed.inspector.handle_component_inspector_v1_input(symbol, 0)
        ed.inspector.inspector_cancel_text_edit()
        ed._add_component_picker_active = False

    def other_inspector(_sprite: Any) -> None:
        name, kind = rng.choice([(name, kind) for name, _label, kind, _default in FIELDS])
        data = copy.deepcopy(ed.inspector.get_selected_entity_json_for_inspector())
        if data is None or ("LightSource" in name and "LightSource" not in data.get("behaviour_config", {})):
            return
        value = {"float": rng.randint(1, 9) * 1.0, "int": rng.randint(1, 9), "bool": rng.random() < 0.5,
                 "string": "foreground" if name == "layer" else "assets/placeholder.png"}[kind]
        ed.inspector.apply_inspector_entity_update(_set_nested_value(data, name, value), name)

    def opacity(sprite: Any) -> None:
        now = sprite.mesh_entity_data.get("alpha")
        was = {"present": False, "effective": 1.0} if now is None else {"present": True, "value": now, "effective": now}
        ed.live_ops.apply_live_op({"type": "set_entity_alpha", "entity_id": sprite.mesh_entity_data.get("id"),
                                   "alpha": rng.choice((0.25, 0.5)), "expected_current_alpha": was})

    def rename(sprite: Any) -> None:
        ed.hierarchy_active = True
        if ed.hierarchy.begin_hierarchy_rename():
            ed.hierarchy_rename_buffer = f"Name {rng.randint(1, 99)}"
            ed.hierarchy.commit_hierarchy_rename()

    def by_ai(**op: Any) -> Callable[[Any], Any]:
        return lambda sprite: ed.live_ops.apply_live_op({**{k: v() for k, v in op.items()}, "entity_id": sprite.mesh_entity_data.get("id")})

    def paint() -> None:
        layer = next(iter(sc.tilemap_instance.layer_data), None) if sc.tilemap_instance else None
        if layer:
            sc.set_tile(layer, rng.randint(0, 5), rng.randint(0, 4), rng.randint(0, 3))

    def light() -> None:
        ed._toggle_lights_mode(True)
        ed.lights.add_light(float(rng.randint(10, 200)), float(rng.randint(10, 150)))
        if rng.random() < 0.3:
            ed.lights.delete_selected_light()
        ed._toggle_lights_mode(False)

    def copy_drag(_sprite: Any) -> None:
        ed.duplicate.begin(10.0, 10.0)
        ed.duplicate.update(26.0, 26.0)
        (ed.duplicate.end if rng.random() < 0.7 else ed.duplicate.cancel)()

    def paste(_sprite: Any) -> None:
        ed.clipboard.copy_selected_entity()
        ed.clipboard.paste_entity((float(rng.randint(20, 200)), 60.0))

    def panel(sprite: Any) -> None:
        field, value = rng.choice((("tags_add", ["new"]), ("interact_label", "Press"), ("x", 12), ("rotation", 45)))
        ed.entity_panels_controller.entity_panels_apply_field_update(field, value)

    def look(_sprite: Any) -> None:
        name = rng.choice(("shadow_enabled", "shadow_contact_enabled", "depth_tint_enabled", "outline_enabled"))
        hd2d_actions._toggle_entity_hd2d_override(editor.window, name)

    def preview() -> None:
        ed.hd2d.preview_preset(rng.choice(("soft", "crisp")))
        if rng.random() < 0.5:
            ed.hd2d.cancel_preview()

    def play_test() -> None:
        ed._mark_clean()
        ed.play_from_here()
        editor.window.on_update(1 / 60)
        editor.press(key.F4)
        assert ed.active

    def close_and_open() -> None:
        ed._mark_clean()
        editor.press(key.F4)
        editor.open()

    return {
        "nudge": on(lambda s: ops.nudge_selected(ed, rng.choice((-16, 16)), 8)), "delete": on(lambda s: ops.delete_selected(ed)),
        "duplicate": on(lambda s: ops.duplicate_selected(ed)), "copy drag": on(copy_drag), "paste": on(paste),
        "setting": on(change), "beh set": on(beh_set), "shape": on(shape), "inspector": on(inspector), "rename": on(rename),
        "opacity": on(opacity), "other inspector": on(other_inspector),
        "label": on(by_ai(type=lambda: "set_entity_display_label", label=lambda: f"Label {rng.randint(1, 99)}")),
        "ai move": on(by_ai(type=lambda: "move_entity", x=lambda: float(rng.randint(10, 200)), y=lambda: 50.0)),
        "ai add": lambda: ed.live_ops.apply_live_op({"type": "add_entity_from_prefab", "prefab_id": "crab", "x": 60.0, "y": 70.0}),
        "panel": on(panel), "look": on(look), "paint": paint, "light": light, "preview": preview,
        "plane": lambda: run_editor_action("editor.background_planes.add", ed, editor.window),
        "preset": lambda: ed.hd2d.commit_preset(rng.choice(("soft", "crisp"))),
        "entity set": on(lambda s: _console(editor, "entity", "set", number(s), rng.choice(("scale", "x")), str(rng.randint(1, 3)))),
        "tag": on(lambda s: _console(editor, "entity", "set", number(s), "tag", rng.choice(("friend", "none")))),
        "spawn": lambda: _console(editor, "spawn", "assets/placeholder.png", str(rng.randint(10, 200)), "90"),
        "spawn like": on(lambda s: _console(editor, "spawn_like", number(s), str(rng.randint(10, 200)), "30")),
        "undo": lambda: ops.undo_last(ed), "undo again": lambda: ops.undo_last(ed), "redo": lambda: ed.undo.redo(),
        "save": lambda: editor.press(key.S, key.MOD_CTRL), "play-test": play_test, "close and open": close_and_open,
    }


def _run(editor: Editor, seed: int, start: dict[str, Any]) -> None:
    from engine.json_io import write_json_atomic

    rng = random.Random(seed)
    write_json_atomic(editor.room, start)
    editor.editor._mark_clean()
    editor.editor.undo.clear()
    editor.enter()
    from_file, rest_from_file = _shown(editor), _rest(editor)
    kind = seed % 3
    if kind:  # (played before it was opened, and with 2 a save of that loaded)
        editor.press(editor.key.F4)
        for sprite in editor.sc.all_sprites:
            if sprite.mesh_entity_data.get("id") in ("own", "lamp"):
                editor.sc.apply_entity_mutation(sprite, x=200.0, y=20.0)
        if kind == 2:
            editor.slot("slot_1")
            assert editor.window.save_manager.load_game("slot_1") is True
            editor.window.on_update(1 / 60)
        editor.open()
    opened, rest_opened, tools, done = _shown(editor), _rest(editor), _tools(editor, rng), []
    played: set[tuple[str, str]] = set()  # (what a play-test changed is nobody's edit)
    for _ in range(rng.randint(4, 14)):
        name = rng.choice(list(tools))
        done.append(name)
        before_it = _shown(editor)
        tools[name]()
        if editor.sc.current_scene_path != ROOM:
            return  # (the play-test's player stood on a door)
        if name == "play-test":
            played |= {(label, k) for label, things in _shown(editor).items() for was, is_ in zip(before_it.get(label, []), things)
                       for k in was.keys() | is_.keys() if was.get(k) != is_.get(k)}
    editor.editor.hd2d.cancel_preview()  # (a look that is only tried on is nobody's edit)
    now, rest = _shown(editor), _rest(editor)
    editor.editor.feedback.clear()
    editor.editor._mark_dirty()
    editor.press(editor.key.S, editor.key.MOD_CTRL)
    said = " ".join(entry.message for entry in editor.editor.feedback.pending())
    saved = editor.editor.scene_dirty is False
    editor.editor._mark_clean()
    told = f"seed {seed}: {done}\nsaid: {said}"
    assert "not saved:" not in said and "Error" not in said, told
    unfit = "won't open in the game" in said
    if unfit:  # (its lights or planes: looked at in the file)
        rest_now = json.loads(editor.room.read_text(encoding="utf-8"))
        for part in ("lights", "background_planes"):
            assert len(rest_now.get(part) or []) == len(rest[part]), f"{part}\n{told}"
            rest_now.pop(part, None)
        write_json_atomic(editor.room, rest_now)
    editor.enter()
    got, rest_got = _shown(editor), _rest(editor)
    # (undone after the editor had closed on it: where play had left it, which is what is shown)
    reopened = {"play-test", "close and open"} & set(done) and {"undo", "undo again"} & set(done)
    wrong = []
    for label in sorted(now.keys() | got.keys()):
        wanted = copy.deepcopy(now.get(label, []))
        before, file = opened.get(label, []), from_file.get(label, [])
        for thing in wanted if not before else []:  # (new: its Inspector fields that the object itself doesn't follow)
            for field in ("sprite", "layer"):
                thing[field] = thing.get(f"scene {field}") or thing[field]
        if len(before) == len(file) <= len(wanted):  # (what nobody edited is as the room has it, wherever play left it)
            wanted[:len(file)] = [_with_what_only_the_inspector_shows(n, b) for n, b in zip(wanted, before)]
            wanted[:len(file)] = [{k: f.get(k) if n.get(k) == b.get(k) else n.get(k) for k in n.keys() | f.keys()}
                                  for n, b, f in zip(wanted, before, file)]
        found = got.get(label, [])
        if sorted(map(_told, wanted)) == sorted(map(_told, found)):
            continue  # (some with one id: which is first says nothing)
        for number in range(max(len(wanted), len(found))):
            w, g = (side[number] if number < len(side) else {} for side in (wanted, found))
            differs = {k: (w.get(k), g.get(k)) for k in w.keys() | g.keys()
                       if w.get(k) != g.get(k) and not (reopened and k in ("x", "y") and g.get(k) in [n.get(k) for n in now.get(label, [])])
                       and (label, k) not in played
                       and not k.startswith(BY_THE_INSPECTOR)}
            if differs:
                wrong.append((label, {k: differs[k] for k in sorted(differs)[:6]}))
    rest["settings"] = {k: rest_from_file["settings"].get(k) if v == rest_opened["settings"].get(k) else v
                        for k, v in {**rest_from_file["settings"], **rest["settings"]}.items()}
    for part in ("occluders", "tiles") + (() if unfit else ("lights", "background_planes", "settings")):
        w, g = ({k: v for k, v in side[part].items() if v is not None} if isinstance(side[part], dict) else side[part]
                for side in (rest, rest_got))
        if w != g:
            wrong.append((part, {k: (w.get(k), g.get(k)) for k in w.keys() | g.keys() if w.get(k) != g.get(k)}
                          if isinstance(w, dict) else {"shown": w, "file": g}))
    unnamed = [item for item in wrong if item[0] not in said]
    assert not unnamed, f"not in the file and not named: {unnamed}\n{told}"
    # (what is named because it can't be told whose it is, or what only the Inspector shows, isn't seen in the objects above)
    assert saved or wrong or "rename" in done or any(
        why in said for why in ("once", "another value", "more than one object")), f"named, but all of it is in the file\n{told}"


def test_what_the_editor_shows_is_in_the_file_or_named(editor: Editor) -> None:
    start = editor.read()
    runs = int(os.environ.get("MESH_EDIT_RUNS", "12"))
    first = int(os.environ.get("MESH_EDIT_FIRST", "0"))
    failed = []
    for seed in range(first, first + runs):
        try:
            _run(editor, seed, start)
        except AssertionError as exc:
            failed.append(str(exc)[:900])
    assert not failed, f"{len(failed)} of {runs} runs:\n" + "\n\n".join(failed[:4])
