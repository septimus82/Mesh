"""HD-2D models shared between rooms (engine.hd2d.glb.shared_glb): decoded once per content, never served for a file
that changed, bounded; every load still resolves and contains each path."""

from __future__ import annotations

import gc
import json
import os
import random
import shutil
import struct
import sys
import tracemalloc
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

from engine import paths
from engine.hd2d import glb
from engine.hd2d.glb import GlbError, Model, load_glb, shared_glb

pytestmark = pytest.mark.integration

REPO = Path(__file__).resolve().parents[1]
OUTPOST = REPO / "tooling" / "hd2d_lab" / "assets" / "stone_outpost.glb"
KIT = sorted((REPO / "assets").rglob("*.glb"))


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    glb._shared.clear()
    yield
    glb._shared.clear()
    paths.reset_path_caches()


def facts(model: Model) -> Any:
    def image(i: Any) -> Any:
        return None if i is None else (i.mode, i.size, i.tobytes())

    return ([(p.node, p.vertices.tobytes(), p.indices.tobytes(), p.material.name, image(p.material.image), p.material.nearest,
              p.material.repeat, p.material.emissive, image(p.material.emissive_image), p.material.emissive_nearest,
              p.material.emissive_wrap) for p in model.parts],
            [(c.node, c.kind, c.triangles, c.lo, c.hi) for c in model.colliders])


def _count_decodes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    decoded: list[str] = []
    original = glb._load_glb

    def counted(path: Any, data: Any = None) -> Model:
        decoded.append(Path(path).name)
        return original(path, data)

    monkeypatch.setattr(glb, "_load_glb", counted)
    return decoded


def test_a_model_is_decoded_once_and_is_what_load_glb_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "m.glb"
    shutil.copyfile(OUTPOST, path)
    decoded = _count_decodes(monkeypatch)
    first = shared_glb(path)
    assert shared_glb(str(path)) is first and decoded == ["m.glb"]
    assert facts(first) == facts(load_glb(path))


def _moved(data: bytes) -> bytes:
    """The file with its first vertex a metre to the east: the same length."""
    out = bytearray(data)
    at = out.index(b"BIN\0") + 4
    struct.pack_into("<f", out, at, struct.unpack_from("<f", out, at)[0] + 1.0)
    return bytes(out)


def test_a_changed_file_is_seen_though_its_size_and_times_are_the_same(tmp_path: Path) -> None:
    path = tmp_path / "m.glb"
    shutil.copyfile(OUTPOST, path)
    first = shared_glb(path)
    stat, data = path.stat(), _moved(path.read_bytes())
    path.write_bytes(data)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    second = shared_glb(path)
    assert second is not first and facts(second) == facts(load_glb(path))
    path.unlink()
    with pytest.raises(GlbError, match="can't be read"):
        shared_glb(path)
    path.write_bytes(data[:40])
    with pytest.raises(GlbError):  # (as load_glb; not kept)
        shared_glb(path)
    path.write_bytes(data)
    assert shared_glb(path) is second  # (the same content again)


def test_the_same_path_in_another_project_is_another_model(tmp_path: Path) -> None:
    for project, data in (("a", OUTPOST.read_bytes()), ("b", _moved(OUTPOST.read_bytes()))):
        (tmp_path / project).mkdir()
        (tmp_path / project / "m.glb").write_bytes(data)
    paths.set_content_roots([tmp_path / "a"])
    first = shared_glb(paths.resolve_path("m.glb"))
    paths.set_content_roots([tmp_path / "b"])
    second = shared_glb(paths.resolve_path("m.glb"))
    assert first is not second and facts(second) == facts(load_glb(tmp_path / "b" / "m.glb"))
    shutil.copyfile(tmp_path / "a" / "m.glb", tmp_path / "b" / "m.glb")
    third = shared_glb(tmp_path / "b" / "m.glb")  # (the same content in another project: named as its own file)
    assert third.path == tmp_path / "b" / "m.glb" != first.path and facts(third) == facts(first)


def test_it_is_bounded_and_a_huge_model_is_not_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = []
    for i in range(6):
        files.append(tmp_path / f"{i}.glb")
        shutil.copyfile(OUTPOST, files[-1])
    size = glb.model_bytes(load_glb(OUTPOST))
    assert size > sum(4 * (len(p.vertices) + len(p.indices)) for p in load_glb(OUTPOST).parts)
    monkeypatch.setattr(glb, "SHARED_MODEL_BYTES", 4 * size)
    kept = [shared_glb(f) for f in files[:4]]
    assert len(glb._shared) == 4 and shared_glb(files[0]) is kept[0]  # (used: now the last to go)
    shared_glb(files[4])
    assert len(glb._shared) == 4 and shared_glb(files[0]) is kept[0] and shared_glb(files[1]) is not kept[1]
    monkeypatch.setattr(glb, "SHARED_MODEL_BYTES", 4 * size - 4)
    before = list(glb._shared)
    shared_glb(files[5])  # (over a quarter: not kept, and nothing put out for it)
    assert list(glb._shared) == before


def test_a_models_collision_counts_for_no_less_than_it_takes(tmp_path: Path) -> None:
    """A floor of collision triangles sharing no point (the most a triangle takes), as load_glb reads it (tracemalloc)."""
    rng, count = random.Random(1), 4000
    points = b"".join(struct.pack("<9f", x, 0.0, y, x, rng.random() / 99, y + 1, x + 1, rng.random() / 99, y)
                      for x, y in ((rng.uniform(-90, 90), rng.uniform(-90, 90)) for _ in range(count)))
    doc = {"scenes": [{"nodes": [0, 1]}], "nodes": [{"mesh": 0}, {"mesh": 1, "extras": {"mesh_collision": "floor"}}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": i}}]} for i in (0, 1)],
           "buffers": [{"byteLength": len(points)}], "bufferViews": [{"buffer": 0, "byteLength": len(points)}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": n, "type": "VEC3"} for n in (3, 3 * count)]}
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    chunks = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(points), b"BIN\0") + points
    path = tmp_path / "floor.glb"
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + len(chunks)) + chunks)
    load_glb(path)  # (what the first reading of any file leaves behind isn't the model's)
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        model = load_glb(path)
        gc.collect()
        taken = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    assert [len(c.triangles) for c in model.colliders] == [count]
    assert 400 * count < taken <= glb.model_bytes(model)
    assert glb.model_bytes(model) == 3 * 32 + 3 * 4 + 512 * (2 + count + 1 + 1)  # (itself, its part, its collider)


def test_the_kits_models_count_for_no_less_than_they_take() -> None:
    for path in KIT:
        load_glb(path)
    gc.collect()
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        models = [load_glb(path) for path in KIT]
        gc.collect()
        taken = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    pictures = sum(len(i.tobytes()) for m in models for i in {id(p.material.image): p.material.image for p in m.parts}.values()
                   if i is not None)  # (Pillow's pixels, outside what tracemalloc sees)
    assert taken <= sum(map(glb.model_bytes, models)) - pictures


def _link(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi  # noqa: PLC0415

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_folder_swapped_for_a_link_out_of_the_project_is_refused_on_the_next_load(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The production load (engine.hd2d.runtime.configure_scene), its renderer stood in for (no window here)."""
    from engine.hd2d import renderer, runtime  # noqa: PLC0415

    def stand_in(_window: Any, _settings: Any, _resolve: Any, *, models: dict[str, Model], **_more: Any) -> Any:
        return SimpleNamespace(models=models, hidden=frozenset(), terrain=None, release=lambda: None, dof_status=lambda: ("off", ""))

    monkeypatch.setattr(renderer, "Hd2dRenderer", stand_in)
    project, outside = tmp_path / "project", tmp_path / "outside"
    (project / "models").mkdir(parents=True)
    outside.mkdir()
    shutil.copyfile(OUTPOST, project / "models" / "m.glb")
    shutil.copyfile(OUTPOST, outside / "m.glb")  # (the same bytes: the kept model would fit)
    paths.set_content_roots([project])
    window = SimpleNamespace(hd2d_renderer=None)
    settings = {"hd2d": {"structures": [{"model": "models/m.glb", "x": 10, "y": 10}]}}
    decoded = _count_decodes(monkeypatch)
    for _ in range(2):
        runtime.configure_scene(window, settings, {"entities": []})
        assert window.hd2d_error is None and set(window.hd2d_renderer.models) == {"models/m.glb"}
    assert decoded == ["m.glb"], "the second load decoded nothing"
    (project / "models" / "m.glb").unlink()
    (project / "models").rmdir()
    _link(project / "models", outside)
    runtime.configure_scene(window, settings, {"entities": []})
    assert window.hd2d_renderer is None and "outside the project" in str(window.hd2d_error)


def test_a_room_gets_only_its_own_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A room with no colliding model gets no World, whatever rooms before it read."""
    from engine.hd2d import renderer, runtime  # noqa: PLC0415

    given: list[dict[str, Model]] = []

    def stand_in(_window: Any, _settings: Any, _resolve: Any, *, models: dict[str, Model], **_more: Any) -> Any:
        given.append(models)
        return SimpleNamespace(hidden=frozenset(), terrain=None, release=lambda: None, dof_status=lambda: ("off", ""))

    monkeypatch.setattr(renderer, "Hd2dRenderer", stand_in)
    plain = next(p for p in [OUTPOST, *KIT] if not load_glb(p).colliders)
    solid = next(p for p in [OUTPOST, *KIT] if load_glb(p).colliders)
    for source in (plain, solid):
        shutil.copyfile(source, tmp_path / source.name)
    paths.set_content_roots([tmp_path])
    window = SimpleNamespace(hd2d_renderer=None)
    for source, world in ((solid, True), (plain, False)):
        runtime.configure_scene(window, {"hd2d": {"structures": [{"model": source.name, "x": 0, "y": 0}]}}, {"entities": []})
        assert window.hd2d_error is None and (window.hd2d_world is not None) is world
    assert [set(m) for m in given] == [{solid.name}, {plain.name}] and given[0] is not given[1]
