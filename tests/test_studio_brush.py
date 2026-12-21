"""TD3-T3d U2: Mesh Studio's ground brush (``engine.studio_brush.TerrainBrush``) on a real project, with a fake Studio
and view (no window, no GL): the renderer's ground is a real ``engine.hd2d.terrain.Terrain``, its drawing calls do
nothing, and the brush's clock is pinned, so every dab is known. One stroke is one checked catalogue edit and one undo
step, what was shown is what is saved, a stroke that changes nothing saves nothing, and a refused one is cancelled
with the ground shown as it was. The real window is tests/test_terrain_gpu.py and tests/test_scatter_gpu.py."""

from __future__ import annotations

import ast
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import project_ops as ops
from engine import studio_brush
from engine.hd2d.settings import parse_hd2d
from engine.hd2d.terrain import Terrain
from engine.project_scaffold import create_project
from engine.studio_project import Project

pytestmark = pytest.mark.fast

PX = 32.0  # px a metre
MODULE = Path(studio_brush.__file__)


class Rows(list):  # a panel's rows (and a row's widgets), as Studio's panels hold them
    def add(self, widget: Any) -> Any:
        self.append(widget)
        return widget


class _Layer:  # the renderer's scatter layer, without its drawing
    def __init__(self) -> None:
        self.instances: dict[str, set[tuple[int, int, int, int]]] = {}

    def apply(self, changes: Any) -> None:
        for name, row, added in changes:
            rows = self.instances.setdefault(name, set())
            rows.add(row) if added else rows.discard(row)
        self.instances = {k: v for k, v in self.instances.items() if v}

    def count(self) -> int:
        return sum(len(v) for v in self.instances.values())


class _Renderer:  # the HD-2D renderer as the brush uses it: the ground's heights and paint are real, drawing is not
    def __init__(self, scene: dict[str, Any]) -> None:
        self.settings = parse_hd2d(scene["settings"]["hd2d"])
        ground = self.settings.ground
        self.terrain = Terrain.from_ground(ground) if ground.terrain is not None else None
        self.models: dict[str, Any] = {}
        self.scatter: _Layer | None = None
        self.uploads: list[Any] = []

    def ensure_terrain(self) -> Terrain:
        if self.terrain is None:
            self.terrain = Terrain.from_ground(self.settings.ground)
        return self.terrain

    def update_terrain(self, terrain: Terrain, chunks: Any) -> None:
        self.terrain = terrain
        self.uploads.append(("ground", sorted(chunks)))

    def update_paint(self, terrain: Terrain, corners: Any) -> None:
        self.terrain = terrain
        self.uploads.append(("paint", corners))

    def ensure_scatter(self) -> _Layer:
        if self.scatter is None:
            self.scatter = _Layer()
        return self.scatter


@pytest.fixture(scope="module")
def _made(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("brush") / "game"
    create_project(root, "Game", template_id="blank")
    scene_path = root / json.loads((root / "config.json").read_text(encoding="utf-8"))["start_scene"]
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    scene.setdefault("settings", {})["hd2d"] = {"ground": {"from": [0, 0], "to": [640, 640]}}  # flat, 20 m x 20 m
    scene_path.write_text(json.dumps(scene), encoding="utf-8")
    return root


@pytest.fixture
def brush(_made: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> studio_brush.TerrainBrush:
    root = tmp_path / "game"
    shutil.copytree(_made, root)
    project = Project(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    said: list[tuple[str, bool]] = []
    world = SimpleNamespace(update_terrain=lambda terrain: None, set_scatter=lambda instances: None)
    studio = SimpleNamespace(
        project=project, window=SimpleNamespace(hd2d_world=world), keys=set(), panning=False, said=said, reloads=[],
        _in_map=lambda x, y: True, _rebuild=lambda: None, _refresh_top_bar=lambda: None,
        _say=lambda text, ok=True: said.append((text, ok)),
        _label=lambda text, **kw: SimpleNamespace(text=text), _field=lambda text, commit, **kw: SimpleNamespace(text=text, commit=commit, **kw))
    studio._reload = lambda recenter=True: studio.reloads.append(recenter)
    studio._edit = lambda change, said_text: (project.edit_scene(change), studio._say(said_text))[0] is not None
    renderer = _Renderer(project.scene())
    view = SimpleNamespace(
        studio=studio, renderer=renderer, river=SimpleNamespace(on=False, toggle=lambda: None), timings={"sculpt_ms": [], "edit_ms": []},
        changed=set(), buried=[],
        ground_hit=lambda x, y: (x / PX, y / PX, (renderer.terrain.height(x, y) if renderer.terrain else 0.0) / PX),
        _button=lambda text, action, tip, *, width, **kw: SimpleNamespace(text=text, action=action),
        _new_world=lambda r: world)
    view.ground_changed = view.changed.update
    view.refresh_buried = lambda: view.buried.append(True)
    now = [100.0]  # the pinned clock: a dab's amount depends only on the time the test lets pass
    monkeypatch.setattr(studio_brush, "time", SimpleNamespace(perf_counter=lambda: now[0]))
    monkeypatch.setattr(studio_brush, "_row", Rows)
    out = studio_brush.TerrainBrush(view)  # type: ignore[arg-type]
    out.clock = now  # type: ignore[attr-defined]
    return out


def _steps(brush: Any) -> int:
    return len(brush.studio.project._undo)


def _ran(monkeypatch: pytest.MonkeyPatch, *names: str) -> list[tuple[str, tuple[Any, ...]]]:
    ran: list[tuple[str, tuple[Any, ...]]] = []
    for name in names:
        real = getattr(ops, name)
        monkeypatch.setattr(ops, name, lambda *a, _n=name, _r=real, **k: (ran.append((_n, a[1:])), _r(*a, **k))[1])
    return ran


def _saved_heights(brush: Any) -> list[float]:
    return Terrain.from_ground(ops._parsed_ground(brush.studio.project.scene())).heights


def test_the_brush_s_tools_start_with_their_own_settings_and_a_second_click_turns_one_off(brush: Any) -> None:
    brush.toggle_sculpt("sculpt")
    assert brush.sculpt == {"tool": "raise", "radius": 64.0, "rate": 32.0, "target": None}
    brush.set_sculpt(tool="smooth")
    assert (brush.sculpt["tool"], brush.sculpt["rate"]) == ("smooth", 2.0), "smooth: a share a second"
    brush.toggle_sculpt("paint")
    assert brush.sculpt == {"tool": "paint", "material": "earth", "radius": 32.0, "rate": 6.0, "target": None}
    brush.toggle_sculpt("scatter")
    assert (brush.sculpt["tool"], brush.sculpt["radius"], brush.sculpt["collection"]) == ("scatter", 64.0, "Meadow")
    brush.toggle_sculpt("scatter")
    assert brush.sculpt is None and brush.studio.said[-1] == ("Scattering off.", True)


def test_the_radius_and_strength_fields_take_metres_and_keep_to_their_limits(brush: Any) -> None:
    brush.toggle_sculpt("sculpt")
    box = Rows()
    brush._sculpt_section(box, 240)
    fields = {w.key: w for row in box if isinstance(row, list) for w in row if hasattr(w, "key")}
    fields["sculpt_radius"].commit("3")
    fields["sculpt_rate"].commit("100")
    assert (brush.sculpt["radius"], brush.sculpt["rate"]) == (96.0, 8.0 * PX), "3 m; strength kept to 8 m a second"
    fields["sculpt_radius"].commit("nan")
    assert brush.sculpt["radius"] == 96.0 and brush.studio.said[-1] == ("Type a number.", False)


def test_a_sculpt_stroke_is_one_undo_step_and_one_checked_edit_and_what_was_shown_is_saved(
        brush: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _ran(monkeypatch, "sculpt_terrain_stroke")
    brush.toggle_sculpt("sculpt")
    undo = _steps(brush)
    brush.begin_stroke(320.0, 320.0)  # (a tap: a 60th of a second's worth, 32 px a second)
    brush.clock[0] += 0.1
    brush.stroke_to(384.0, 320.0)  # 2 m east: 4 dabs a quarter of the radius apart, sharing the 0.1 s
    brush.clock[0] += 0.05
    brush.tick(1 / 60)  # (it moved this frame: no dab where it stands)
    shown = list(brush.view.renderer.terrain.heights)
    brush.end_stroke()
    want = [[320.0, 320.0, 0.533333]] + [[320.0 + 16.0 * i, 320.0, 0.8] for i in range(1, 5)]
    assert ran == [("sculpt_terrain_stroke", ("raise", want, 64.0, None))], ran
    assert _steps(brush) == undo + 1 and brush.stroke is None
    assert _saved_heights(brush) == shown and max(shown) > 0, "the saved stroke is the shown one"
    assert brush.studio.reloads == [], "no reload: the view already shows it"
    assert brush.studio.said[-1] == ("Raised the ground (5 dabs, one undo step).", True)
    assert brush.view.changed and brush.view.buried == [True], "the view's grid and buried list follow"


def test_a_stroke_that_changes_nothing_saves_nothing(brush: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _ran(monkeypatch, "sculpt_terrain_stroke")
    brush.toggle_sculpt("sculpt")
    brush.set_sculpt(tool="smooth")
    undo = _steps(brush)
    brush.begin_stroke(320.0, 320.0)  # (smoothing flat ground)
    brush.end_stroke()
    assert (ran, _steps(brush)) == ([], undo)
    assert brush.studio.said[-1] == ("The stroke changed nothing.", True)
    assert brush.studio.reloads == [False], "a flat room's plain ground again, as saved"


def test_a_refused_stroke_is_cancelled_and_the_ground_shown_as_it_was(brush: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    brush.toggle_sculpt("sculpt")
    brush.begin_stroke(320.0, 320.0)
    brush.end_stroke()  # (now the room has sculpted ground)
    before, undo = list(brush.view.renderer.terrain.heights), _steps(brush)

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise ops.OpError("The brush is off the room's ground.")

    monkeypatch.setattr(ops, "sculpt_terrain_stroke", refuse)
    brush.view.changed.clear()
    brush.begin_stroke(200.0, 200.0)
    assert brush.view.renderer.terrain.heights != before, "shown live"
    brush.end_stroke()
    assert brush.view.renderer.terrain.heights == before and _steps(brush) == undo and brush.stroke is None
    assert brush.studio.said[-1] == ("The brush is off the room's ground.", False)
    assert brush.view.changed and brush.view.renderer.uploads[-1][0] == "ground", "its chunks drawn again"


def test_esc_mid_stroke_puts_the_ground_back_and_saves_nothing(brush: Any) -> None:
    brush.toggle_sculpt("sculpt")
    brush.begin_stroke(320.0, 320.0)
    brush.end_stroke()
    before, undo = list(brush.view.renderer.terrain.heights), _steps(brush)
    brush.begin_stroke(320.0, 320.0)
    assert brush.cancel_stroke() is True and brush.cancel_stroke() is False
    assert brush.view.renderer.terrain.heights == before and _steps(brush) == undo
    assert brush.studio.said[-1] == ("Stroke cancelled: the ground is as it was.", False)


def test_a_paint_stroke_is_one_set_terrain_paint_of_what_was_shown(brush: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _ran(monkeypatch, "set_terrain_paint")
    brush.toggle_sculpt("paint")
    undo = _steps(brush)
    brush.begin_stroke(320.0, 320.0)
    brush.clock[0] += 0.2
    brush.stroke_to(352.0, 320.0)
    for _ in range(8):  # (held still: it keeps painting where it is, by the time passed)
        brush.clock[0] += 0.25
        brush.tick(0.25)
    terrain = brush.view.renderer.terrain
    brush.end_stroke()
    assert [name for name, _a in ran] == ["set_terrain_paint"] and _steps(brush) == undo + 1
    saved = ops._parsed_ground(brush.studio.project.scene()).terrain["materials"]
    assert saved and all(saved[key] == terrain.paint_text(*map(int, key.split(","))) for key in saved)
    assert terrain.material_at(352.0, 320.0) == "earth" and brush.studio.reloads == []
    assert brush.studio.said[-1][0].startswith("Painted earth (")


def test_a_scatter_stroke_is_one_set_scatter_of_what_was_drawn(brush: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from engine.hd2d.scatter import stored

    ran = _ran(monkeypatch, "set_scatter")
    brush.toggle_sculpt("scatter")
    undo = _steps(brush)
    brush.begin_stroke(320.0, 320.0)
    brush.clock[0] += 0.1
    brush.stroke_to(400.0, 320.0)
    brush.end_stroke()
    layer = brush.view.renderer.scatter
    assert layer.count() > 0 and [name for name, _a in ran] == ["set_scatter"] and _steps(brush) == undo + 1
    assert ran[0][1] == (stored(layer.instances),), "what was drawn is what is saved"
    saved = (brush.studio.project.scene()["settings"]["hd2d"]).get("scatter")
    assert saved == stored(layer.instances) and brush.studio.reloads == []


# ------------------------------------------------------------------ the unit reaches its editors only one way
def _findings(tree: ast.Module) -> list[str]:
    """A ``.studio`` / ``.view`` reached from anything but the brush's own ``self`` (``self.studio``, ``self.view``,
    ``self.view.studio``, or ``view.studio`` in ``__init__``), anywhere in the module: a module-level helper, a
    class-level attribute or a helper nested in a method given the brush would reach Studio's or the view's members
    unseen by tests/test_studio_units.py (REVIEW_979 P3-2, REVIEW_978 P3-1)."""
    out: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if not isinstance(item, ast.FunctionDef) or any(
                        not (isinstance(d, ast.Name) and d.id == "staticmethod") for d in item.decorator_list):
                    out.append(f"{node.name}:{item.lineno}: only plain methods in the class body")
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.Lambda)):
            continue
        params = {a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}
        method = isinstance(fn, ast.FunctionDef) and any(fn in c.body for c in tree.body if isinstance(c, ast.ClassDef))
        if "self" in params and not method:
            out.append(f"{getattr(fn, 'name', 'lambda')}:{fn.lineno}: a parameter named self outside the brush's methods")
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Attribute) and node.attr in ("studio", "view")):
            continue
        base = node.value
        mine = (isinstance(base, ast.Name) and base.id in ("self", "view")) or (
            node.attr == "studio" and isinstance(base, ast.Attribute) and base.attr == "view"
            and isinstance(base.value, ast.Name) and base.value.id == "self")
        if not mine:
            out.append(f"{node.lineno}: {ast.unparse(node)}")
    init_views = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "view"]
    inits = [m for c in tree.body if isinstance(c, ast.ClassDef) for m in c.body
             if isinstance(m, ast.FunctionDef) and m.name == "__init__"]
    allowed = {id(n) for m in inits for n in ast.walk(m)}
    out += [f"{n.lineno}: the name view outside __init__" for n in init_views if id(n) not in allowed]
    return out


def test_nothing_but_the_brush_s_own_methods_reaches_the_view_or_studio() -> None:
    assert _findings(ast.parse(MODULE.read_text(encoding="utf-8"))) == []


@pytest.mark.parametrize("planted", [
    "def _zoom_of(brush):\n    return brush.studio.zoom\n",  # a module-level helper given the brush
    "def _zoom_of(self):\n    return self.studio.zoom\n",
])
def test_the_reach_check_sees_a_helper_outside_the_methods(planted: str) -> None:
    assert _findings(ast.parse(MODULE.read_text(encoding="utf-8") + "\n\n" + planted))


def test_the_reach_check_sees_a_class_attribute_and_a_nested_helper() -> None:
    source = MODULE.read_text(encoding="utf-8")
    prop = source.replace("    def toggle_sculpt(", "    zoom = property(lambda self: self.studio.zoom)\n\n    def toggle_sculpt(", 1)
    nested = source.replace('        """Sculpt, Paint (Milestone 20C)',
                            "        def _of(editor: Any) -> Any:\n            return editor.studio.zoom\n\n"
                            '        """Sculpt, Paint (Milestone 20C)', 1)
    assert prop != source and nested != source
    assert _findings(ast.parse(prop)) and _findings(ast.parse(nested))
