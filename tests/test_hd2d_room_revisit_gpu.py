"""Going back to an HD-2D room (its models, static batches and ground chunks kept: engine.hd2d.glb.shared_glb, engine.hd2d
.renderer) in the real game window: the same picture, pixel for pixel, as a first visit; nothing decoded or baked again;
every GPU object made and freed as before; what is kept never changed by playing, drawing or dragging; a model file
changed on disk seen on the next visit. Hidden window only. GL-gated: set MESH_GL_SMOKE=1."""

from __future__ import annotations

import hashlib
import json
import os
import random
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import optional_arcade

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                       reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)"),
    # the game's own interaction prompt (not HD-2D) draws with arcade.draw_text, which warns about its speed
    pytest.mark.filterwarnings("ignore:draw_text is an extremely slow function"),
]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tooling"))


def _rooms(root: Path) -> tuple[str, str]:
    """The HD-2D RPG template's room, and a copy of it with a sculpted ground and its structures turned."""
    from engine.hd2d.settings import parse_hd2d
    from engine.hd2d.terrain import Terrain
    from engine.project_scaffold import create_project

    create_project(root, "Revisit", "hd2d_rpg")
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config.update(width=480, height=270, vsync=False, master_volume=0.0, tour_completed=True)
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    first = str(config["start_scene"])
    scene = json.loads((root / first).read_text(encoding="utf-8"))
    settings = scene["settings"]
    hd2d = settings["hd2d"]
    world = (float(settings["world_width"]), float(settings["world_height"]))
    terrain = Terrain.from_ground(parse_hd2d(hd2d, map_size_px=world, lenient=True).ground)
    terrain.sculpt("raise", world[0] / 3, world[1] / 2, 96.0, 70.0)
    terrain.sculpt("lower", world[0] / 1.5, world[1] / 2, 64.0, 30.0)
    hd2d["ground"]["terrain"] = terrain.settings()
    for i, structure in enumerate(hd2d["structures"]):
        structure["rotation"] = float(structure.get("rotation", 0.0)) + 15.0 * i
    second = first.replace(".json", "_hills.json")
    (root / second).write_text(json.dumps(scene), encoding="utf-8")
    return first, second


class Run:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.rooms = _rooms(root)
        import hd2d_demo

        self.game = hd2d_demo.HiddenGame(root, (480, 270))
        self.window = self.game.window
        for room in self.rooms:  # (the opening's hints come and go once)
            self.visit(room)
        self.game.step(600)

    def visit(self, room: str) -> bytes:
        """The room as it stands a few frames in, from the same clock and dice every time."""
        random.seed(7)
        self.window.load_scene(room)
        assert self.window.hd2d_error is None and self.window.hd2d_renderer is not None
        self.window.motion_time = 0.0
        self.game.step(3)
        return bytes(self.game.draw().convert("RGB").tobytes())


def forget() -> None:
    from engine.hd2d import glb, renderer

    glb._shared.clear()
    renderer._baked_rooms.clear()
    renderer._kept_grounds.clear()


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Run]:
    with pytest.MonkeyPatch.context() as patch:
        base = tmp_path_factory.mktemp("revisit")
        patch.setenv("MESH_SAVE_DIR", str(base / "saves"))
        patch.setenv("MESH_USER_DIR", str(base / "user"))
        patch.delenv("MESH_REPO_ROOT", raising=False)
        it = Run(base / "game")
        try:
            yield it
        finally:
            it.game.close()
            forget()


def alive() -> dict[str, int]:
    """The GL objects the driver holds (by name)."""
    from pyglet import gl

    return {kind: sum(1 for i in range(1, 6000) if is_one(i)) for kind, is_one in (
        ("texture", gl.glIsTexture), ("buffer", gl.glIsBuffer), ("program", gl.glIsProgram),
        ("framebuffer", gl.glIsFramebuffer), ("vertex array", gl.glIsVertexArray))}


def kept() -> Any:
    """What is kept, to the byte."""
    from engine.hd2d import glb, renderer

    def picture(image: Any) -> Any:
        return None if image is None else (image.mode, image.size, hashlib.sha256(image.tobytes()).hexdigest())

    models = {key: ([(p.node, hashlib.sha256(p.vertices.tobytes() + p.indices.tobytes()).hexdigest(), repr(p.material),
                      picture(p.material.image), picture(p.material.emissive_image)) for p in model.parts],
                    repr(model.colliders), model.bounds()) for key, (model, _size) in glb._shared.items()}
    rooms = {key: hashlib.sha256(repr(baked).encode()).hexdigest() for key, (_m, baked, _s) in renderer._baked_rooms.items()}
    grounds = {key: hashlib.sha256(repr(made).encode()).hexdigest() for key, (made, _s) in renderer._kept_grounds.items()}
    return models, rooms, grounds


def test_a_revisited_room_is_the_same_picture_and_nothing_is_made_again(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.hd2d import glb, renderer

    forget()
    first = [run.visit(room) for room in run.rooms]
    assert first[0] != first[1] and len(set(first[1])) > 20, "two different rooms, drawn"
    made: list[str] = []
    for module, name in ((glb, "_load_glb"), (renderer, "_bake"), (renderer, "_baked_chunk")):
        original = getattr(module, name)
        monkeypatch.setattr(module, name, lambda *a, _o=original, _n=name, **k: (made.append(_n), _o(*a, **k))[1])
    for _ in range(2):
        assert [run.visit(room) for room in run.rooms] == first
    scatter = {"_load_glb"} if run.window.hd2d_renderer.settings.scatter else set()  # (scatter's models are read each time)
    assert set(made) <= scatter
    forget()  # (the control: a first visit again)
    assert [run.visit(room) for room in run.rooms] == first
    assert {"_load_glb", "_bake", "_baked_chunk"} <= set(made)


def test_every_gpu_object_is_freed_as_before_and_none_is_kept(run: Run) -> None:
    forget()
    counts = []
    for _ in range(4):
        run.visit(run.rooms[1])
        hills = run.window.hd2d_renderer
        objects = hills.gl_objects()
        assert all(getattr(o, "glo", None) is not None for o in objects if hasattr(o, "glo"))
        run.visit(run.rooms[0])
        assert run.window.hd2d_renderer is not hills
        assert not any(getattr(getattr(o, "glo", None), "value", 0) for o in objects), "the room left freed its own"
        counts.append(alive())
    assert counts[1] == counts[2] == counts[3], counts


def test_playing_drawing_and_dragging_never_change_what_is_kept(run: Run) -> None:
    forget()
    first = [run.visit(room) for room in run.rooms]
    before = kept()
    sheets = {key: [(id(t), t.size, t.image.tobytes(), t.hit_box_points) for t in frames]
              for key, frames in run.window.assets._sheets.items()}
    assert len(before[0]) >= 3 and len(before[1]) == 2 and len(before[2]) == 1 and sheets
    hills = run.window.hd2d_renderer
    chosen = hills.settings.structures[0]
    hills.set_live_ids([chosen.id])  # (Mesh Studio: a drag)
    hills.set_live(chosen.id, chosen.x + 40, chosen.y, chosen.elevation, 45.0, chosen.scale)
    dragged = run.game.draw().convert("RGB").tobytes()
    terrain = hills.terrain
    hills.update_terrain(terrain, terrain.sculpt("raise", 100.0, 100.0, 64.0, 50.0))
    assert run.game.draw().convert("RGB").tobytes() != first[1] != dragged
    run.game.hold(run.game.arcade.key.RIGHT, 30)
    run.game.draw()
    assert kept() == before
    assert [run.visit(room) for room in run.rooms] == first and kept() == before
    assert {key: [(id(t), t.size, t.image.tobytes(), t.hit_box_points) for t in frames]
            for key, frames in run.window.assets._sheets.items()} == sheets


def test_a_model_changed_on_disk_is_seen_on_the_next_visit(run: Run) -> None:
    import struct

    run.visit(run.rooms[0])
    first = run.visit(run.rooms[1])
    model = run.window.hd2d_renderer.settings.structures[0].model
    path = run.root / model
    original, stat = path.read_bytes(), path.stat()
    size, = struct.unpack_from("<I", original, 12)  # (the glTF description's bytes: the whole model made taller)
    doc = json.loads(original[20:20 + size])
    for i in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        doc["nodes"][i]["scale"] = [2.0, 2.0, 2.0]
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    rest = original[20 + size:]
    changed = b"glTF" + struct.pack("<II", 2, 20 + len(js) + len(rest)) + struct.pack("<I4s", len(js), b"JSON") + js + rest
    try:
        path.write_bytes(changed)
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert run.visit(run.rooms[1]) != first
        path.write_bytes(original)
        assert run.visit(run.rooms[1]) == first
    finally:
        path.write_bytes(original)
