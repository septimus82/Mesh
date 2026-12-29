"""Random rooms and game states to save, with the odd values a game or a creator may leave in them: used by
tests/test_save_same_bytes_gpu.py. Seeded; a real hidden window, real files, the production SaveManager."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any, Iterator

from engine.save_manager import SaveManager
from engine.scene_lifecycle_controller import handle_pending_scene_load

PIC = "assets/placeholder.png"
ODD: tuple[Any, ...] = (None, True, 0, -0.0, 1e-9, 12345678901234567890, math.nan, math.inf, -math.inf, "", " spaced ", "naïve   \U0001f409",
                        "quote\" back\\slash \n", [], {}, [[]], (1, (2, 3)), {1: "one", 2.5: "two", False: "no", None: "none"},
                        {"z": 1, "a": {"y": [1, {"x": None}]}})


def _values(rng: random.Random, depth: int = 0) -> Any:
    roll = rng.random()
    if depth > 3 or roll < 0.5:
        return rng.choice(ODD)
    if roll < 0.75:
        return [_values(rng, depth + 1) for _ in range(rng.randrange(4))]
    return {f"k{rng.randrange(30)}": _values(rng, depth + 1) for _ in range(rng.randrange(5))}


def _object(rng: random.Random, number: int) -> dict[str, Any]:
    out: dict[str, Any] = {"name": rng.choice(("Goblin", "Chest", "Bärbel", f"Thing {number}")), "x": rng.uniform(0, 300), "y": rng.randrange(200),
                           "sprite": PIC, "layer": "entities"}
    if rng.random() < 0.8:
        out["id"] = f"obj_{number}"
    if rng.random() < 0.7:
        out["behaviours"] = ["Health"] if rng.random() < 0.7 else [{"type": "Health", "params": {"max_hp": 7}}]
        out["behaviour_config"] = {"Health": {"max_hp": 20, "hp": rng.randrange(1, 20)}}
    for key, value in (("facing", "left"), ("tint", [255, 10, 10]), ("tags", ["a", "b"]), ("elevation", 32.0),
                       ("dialogue_lines", ["Hello", "…"]), ("scale", 1.5), ("rotation", 30), ("require_flags", ["f0"]), ("solid", True)):
        if rng.random() < 0.2:
            out[key] = value
    return out


def _plain(rng: random.Random) -> Any:
    """Odd, but what a room's file can hold."""
    return json.loads(json.dumps(rng.choice([v for v in ODD if v == v and v not in (math.inf, -math.inf) and not isinstance(v, tuple)][:-2])))


def room_2d(rng: random.Random) -> dict[str, Any]:
    w, h = rng.randrange(4, 12), rng.randrange(4, 9)
    scene: dict[str, Any] = {
        "name": "Röom", "schema_version": 1, "version": 1, "layers": [],
        "entities": [{"id": "hero", "name": "Hero", "tag": "player", "x": 50, "y": 50, "sprite": PIC, "facing": "up"},
                     *(_object(rng, i) for i in range(rng.randrange(12)))],
        "settings": {"camera": {"zoom": {"initial": 1.25}}, "background_color": "gray", "world_width": 640, "world_height": 480},
        "lights": [{"id": "lamp", "x": 10, "y": 20, "radius": 90, "color": "#ffcc88", "mode": "soft"}],
        "occluders": [{"id": "wall", "type": "rect", "x": 60, "y": 10, "width": 8, "height": 40}]}
    if rng.random() < 0.6:
        scene["tilemap"] = {"width": w, "height": h, "tilewidth": 16, "tileheight": 16,
                            "tile_layers": [{"id": "ground", "z": 0, "tiles": [0] * (w * h)}]}
    if rng.random() < 0.2:
        del scene["settings"]
    if rng.random() < 0.2:
        del scene["layers"]
    return scene


def room_hd2d(rng: random.Random, base: dict[str, Any]) -> dict[str, Any]:
    scene: dict[str, Any] = json.loads(json.dumps(base))
    scene["entities"] += [_object(rng, i) for i in range(rng.randrange(10))]
    scene["settings"]["hd2d"]["scatter"] = {"grass_tuft": sorted([rng.randrange(20, 900), rng.randrange(20, 500), 0, 100] for _ in range(60))}
    return scene


def fill_state(rng: random.Random, controller: Any) -> None:
    state = controller.state
    for i in range(rng.randrange(20)):
        state.flags[f"f{rng.randrange(40)}"] = rng.random() < 0.5
        state.counters[f"c{rng.randrange(40)}"] = rng.choice((0.0, 1.5, 1e300, -3.0))
        state.values[rng.choice((f"v{rng.randrange(40)}", "last_zone_id"))] = _values(rng)
    root = controller.quests._state_root()
    for i in range(rng.randrange(5)):
        root[f"quest_{rng.randrange(9)}"] = {"status": rng.choice(("active", "completed")), "current_stage": "s1", "awaiting_stage": None,
                                             "completed_stages": ["s0"], "x_note": _values(rng)}


def moments(window: Any, root: Path, seed: int, base: dict[str, Any] | None) -> Iterator[tuple[str, bool]]:
    """Leaves the game in one moment after another worth saving: (what it is, whether to save compact)."""
    rng = random.Random(seed)
    controller = window.scene_controller
    room = root / f"room_{seed}.json"
    room.write_text(json.dumps(room_hd2d(rng, base) if base is not None else room_2d(rng)), encoding="utf-8")
    manager = window.save_manager = SaveManager(window, save_dir=root / f"saves_{seed}")
    manager._get_timestamp = lambda: "2026-12-29T00:00:00"  # type: ignore[method-assign]
    controller.load_scene(str(room))
    yield "entered", False
    for step in range(3):
        fill_state(rng, window.game_state_controller)
        for sprite in list(controller.all_sprites):
            if rng.random() < 0.3:
                sprite.center_x, sprite.center_y = rng.uniform(0, 300), rng.uniform(0, 200)
            if rng.random() < 0.15 and getattr(sprite, "mesh_tag", None) != "player":
                sprite.remove_from_sprite_lists()  # (defeated, picked up)
        if rng.random() < 0.7:
            made = controller._create_sprite({**_object(rng, 90 + step), **({"id": "obj_1"} if rng.random() < 0.3 else {})})
            controller.add_sprite_to_layer(made, "entities")
        yield f"played {step}", rng.random() < 0.4
    assert manager.save_game("back", quiet=True) and manager.load_game("back") and handle_pending_scene_load(controller)
    yield "loaded", False
    fill_state(rng, window.game_state_controller)
    made = controller._create_sprite({**_object(rng, 99), "x_mod": _plain(rng)})  # (a mod's own field: saved)
    controller.add_sprite_to_layer(made, "entities")
    yield "played after loading", rng.random() < 0.5
    window.scene_loader.documents[str(room)] = json.loads(room.read_text(encoding="utf-8"))  # (Studio has it open)
    yield "open in Studio", False
    window.scene_loader.documents.clear()
    kept = room.read_text(encoding="utf-8")
    room.write_text("{ broken", encoding="utf-8")
    yield "its file broken", False
    room.unlink()
    yield "its file gone", rng.random() < 0.5
    window.scene_loader.documents[str(room)] = json.loads(kept)
    yield "only open in Studio", False
    window.scene_loader.documents.clear()
    room.write_text(kept, encoding="utf-8")
    yield "its file back", False
