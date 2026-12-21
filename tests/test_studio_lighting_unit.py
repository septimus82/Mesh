"""TD3-T3d PR-4 (U3): the lighting editor as its own unit (``engine.studio_lighting.LightingEditor``).

A real ``LightingEditor`` on a fake Studio that has only the members the editor is pinned to (tests/test_studio_units.py)
plus what Studio's own mouse handlers read before they hand a click on a light to it. The map's camera is the identity
here (a screen pixel is a world pixel). The panel's rows are built with a stand-in for the GUI toolkit's boxes (no
window), so each row's text and the action behind each button can be read and run.

- Studio's handlers (``on_mouse_press`` / ``on_mouse_drag`` / ``on_mouse_release``), run for real, reach the lights
  through ``Studio.lighting``: a click on a light's middle selects it and picks it up (no edit), a drag shows it moved
  without saving (``preview``), letting go saves it (one ``set_light`` edit); the selected light's size handle sits on
  its ring; a click on nothing lets go of the selection; with "+ Add light" armed, a click places one.
- The panel says what the room does with each light: in an HD-2D room the shadow maps in use, who gets none, and the
  lamp's own note; its Brighter / Dimmer steps and its height (metres) are one edit each. In a 2D room, switching the
  lighting on gives a room with no room light of its own the "Night" one; a flicker preset is one edit.
- The editor's state and methods have one owner; nothing in its module but its own methods reaches Studio.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import optional_arcade, studio_lighting
from engine import project_ops as ops
from engine.hd2d import settings as hd2d_settings
from engine.studio_lighting import LightingEditor

pytestmark = pytest.mark.fast

ROOT = Path(__file__).resolve().parents[1]
MODULE = Path(studio_lighting.__file__)
LEFT = optional_arcade.arcade.MOUSE_BUTTON_LEFT


class Rows(list):  # a panel's rows, and a row's widgets (the GUI toolkit's boxes, without a window)
    def __init__(self, **_layout: Any) -> None:
        super().__init__()

    def add(self, widget: Any) -> Any:
        self.append(widget)
        return widget


class _Camera:
    def project(self, point: tuple[float, float]) -> tuple[float, float]:
        return point[0], point[1]


class _Lighting:  # the window's 2D lighting: on or off, and the lights it was last given
    def __init__(self) -> None:
        self.enabled = False
        self.shown: list[Any] = []

    def configure_scene_lights(self, items: list[Any]) -> None:
        self.shown.append(items)


def _room(*at: tuple[float, float]) -> dict[str, Any]:
    scene: dict[str, Any] = {"name": "R", "schema_version": 1, "version": 1, "entities": []}
    for x, y in at:
        scene = ops.add_light(scene, x, y, radius=100)[0]
    return scene


def _studio(scene: dict[str, Any], *, hd2d: bool = False) -> SimpleNamespace:
    """A fake Studio with the Lighting panel open; ``edits`` lists each edit's message, ``said`` what it said."""
    def widget(text: str, action: Any = None, **kw: Any) -> SimpleNamespace:
        return SimpleNamespace(text=text, action=action, **kw)

    fake = SimpleNamespace(scene=scene, edits=[], said=[], panel="lighting", tool="select", place_prefab=None,
                           selected="hero", expanded=None, handle_drag=None,
                           window=SimpleNamespace(camera=_Camera(), lighting=_Lighting()),
                           hd2d=SimpleNamespace(active=hd2d, dragging=False, brush=SimpleNamespace(stroke=None)),
                           # what Studio's mouse handlers read before a click or drag reaches a light
                           mode="edit", modal=None, menu=None, panning=False, sheet_drag=None, stroke=None,
                           _fields=[], routes=SimpleNamespace(route=None, route_drag=None))
    fake.project = SimpleNamespace(scene=lambda: fake.scene)
    fake._apply_camera = fake._flush_fields = fake._rebuild = lambda: None
    fake._to_world = lambda x, y: (float(x), float(y))
    fake._sheet_cell = lambda x, y, clamp=False: None
    fake._in_map = fake._settle_fields = lambda *a: True
    fake._say = lambda text, ok=True: fake.said.append((text, ok))
    fake._toggle_expand = lambda name: setattr(fake, "expanded", None if fake.expanded == name else name)
    fake._label = lambda text, *, color=None, size=11, width=None, bold=False: widget(text, color=color)
    fake._button = lambda text, action, *, width=100, style=None, disabled=False: widget(text, action, disabled=disabled)
    fake._field = lambda text, commit, *, width, key=None: widget(text, commit, key=key)
    fake._toggle = lambda text, on, action, width: widget(text, action, on=on)
    fake._labeled = lambda rows, label, field, width: rows.add(widget(label, field=field))

    def edit(change: Any, ok: str = "") -> bool:
        fake.scene = change(fake.scene)
        fake.edits.append(ok)
        return True

    fake._edit = edit
    fake.lighting = LightingEditor(fake)  # type: ignore[arg-type]
    return fake


def _handlers(fake: SimpleNamespace) -> tuple[Any, Any, Any]:
    """Studio's own mouse handlers, and the handle methods they call, run on the fake."""
    from engine.studio import Studio

    for name in ("_handle_at", "_handles", "_drag_handle", "_commit_handle"):
        setattr(fake, name, getattr(Studio, name).__get__(fake))
    return tuple(getattr(Studio, n).__get__(fake) for n in ("on_mouse_press", "on_mouse_drag", "on_mouse_release"))


def _panel(fake: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The Lighting panel's widgets, in order (rows flattened)."""
    monkeypatch.setattr(studio_lighting, "gui", SimpleNamespace(UIBoxLayout=Rows, UISpace=lambda height: Rows()))
    rows = Rows()
    fake.lighting.section(rows, 330)

    def flat(items: list[Any]) -> list[Any]:
        return [w for item in items for w in (flat(item) if isinstance(item, Rows) else [item])]
    return flat(rows)


def _press(fake: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    """Click the panel's (first) button whose text starts with ``text``."""
    (button, *_rest) = [w for w in _panel(fake, monkeypatch) if w.text.startswith(text) and w.action is not None]
    button.action()


def test_studio_s_handlers_pick_up_drag_and_drop_a_light_through_the_editor() -> None:
    fake = _studio(_room((100.0, 100.0), (300.0, 100.0)))
    press, drag, release = _handlers(fake)
    assert press(300, 100, LEFT, 0) is True
    assert fake.lighting.light == 1 and fake.handle_drag["name"] == "light_move" and fake.edits == []
    assert drag(340, 121, 0, 0, LEFT, 0) is True
    assert fake.window.lighting.shown[-1][1]["x"] == 340.0 and fake.window.lighting.shown[-1][1]["y"] == 121.0
    assert (fake.edits, ops.lights(fake.scene)[1]["x"]) == ([], 300.0), "shown where it is dragged, not saved yet"
    assert release(340, 121, LEFT, 0) is True
    assert fake.edits == ["Light moved."] and fake.handle_drag is None
    assert (ops.lights(fake.scene)[1]["x"], ops.lights(fake.scene)[1]["y"]) == (340.0, 121.0)


def test_the_selected_light_s_size_handle_is_on_its_ring() -> None:
    fake = _studio(_room((100.0, 100.0), (300.0, 100.0)))
    press, drag, release = _handlers(fake)
    fake.lighting.light = 0
    assert [h["name"] for h in fake.lighting.handles()] == ["light_size", "light_move", "light_move"]
    assert press(200, 100, LEFT, 0) is True and fake.handle_drag["name"] == "light_size"
    drag(250, 100, 0, 0, LEFT, 0)
    release(250, 100, LEFT, 0)
    assert fake.edits == ["Light size 150."] and ops.lights(fake.scene)[0]["radius"] == 150.0


def test_a_click_on_nothing_lets_go_of_the_light_and_an_armed_click_places_one(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _studio(_room((100.0, 100.0)))
    press, _drag, _release = _handlers(fake)
    fake.lighting.light = 0
    assert press(600, 600, LEFT, 0) is True
    assert (fake.lighting.light, fake.edits) == (None, [])
    _press(fake, monkeypatch, "+ Add light")
    assert (fake.tool, fake.said[-1]) == ("light", ("Click the map to place a light. Esc cancels.", True))
    assert press(600.4, 599.6, LEFT, 0) is True
    assert (fake.tool, fake.lighting.light, len(fake.edits)) == ("select", 1, 1)
    assert (ops.lights(fake.scene)[1]["x"], ops.lights(fake.scene)[1]["y"]) == (600.0, 600.0)
    assert fake.scene["settings"]["lighting_enabled"] is True, "a dark 2D room's lighting is turned on with it"


def test_an_hd2d_room_s_panel_says_who_gets_a_shadow_map(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _studio(_room((100.0, 100.0), (200.0, 100.0), (300.0, 100.0)), hd2d=True)
    texts = [w.text for w in _panel(fake, monkeypatch)]
    summary = ("Shadow maps: 2 of 2 in use. 1 more light set to cast shadows gets none and shines through walls.")
    assert summary in texts
    lights = [t for t in texts if t.startswith("Light ")]
    assert [t.rsplit(" - ", 1)[1] for t in lights] == ["shadows", "shadows", "no shadow map"]
    _press(fake, monkeypatch, "Light 3:")
    assert (fake.lighting.light, fake.edits) == (2, []), "choosing a light is no edit"
    widgets = _panel(fake, monkeypatch)
    note = hd2d_settings.OVER_SHADOW_LIMIT
    assert [w.color for w in widgets if w.text == studio_lighting.HD2D_SHADOW_NOTES[note]] == [studio_lighting.C_WARN]


def test_an_hd2d_lamp_s_brightness_and_height_are_one_edit_each(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _studio(_room((100.0, 100.0)), hd2d=True)
    fake.lighting.light = 0
    _press(fake, monkeypatch, "Brighter")
    assert (fake.edits, ops.lights(fake.scene)[0]["intensity"]) == (["Brightness 1.25x."], 1.25)
    _press(fake, monkeypatch, "Dimmer")
    assert (fake.edits[1:], ops.lights(fake.scene)[0]["intensity"]) == (["Brightness 1x."], 1.0)
    _press(fake, monkeypatch, "> More settings")
    assert fake.expanded == "light_more"
    (height,) = [w.field for w in _panel(fake, monkeypatch) if w.text == "Height (m)"]
    assert height.text == "1.5", "a lamp hangs 1.5 m up unless set"
    height.action("2.5")
    assert (fake.edits[2:], ops.lights(fake.scene)[0]["elevation"]) == (["The lamp now hangs 2.5 m up."], 80.0)
    height.action("high")
    assert len(fake.edits) == 3 and fake.said[-1] == ("The height is a number of metres, like 2.5.", False)


def test_a_2d_room_s_lighting_and_a_flicker_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _studio(_room((100.0, 100.0)))
    _press(fake, monkeypatch, "On")
    assert fake.edits == ["Lighting on in this room."]
    assert fake.scene["settings"]["lighting_enabled"] is True
    assert fake.scene["settings"]["lighting_ambient_color"] == ops.AMBIENT_PRESETS["Night"], \
        "switched on with no room light of its own: Night, not the project's dark default"
    fake.lighting.light = 0
    _press(fake, monkeypatch, "Torch")
    assert (fake.edits[1:], ops.flicker_name(ops.lights(fake.scene)[0])) == (["Flicker: torch."], "torch")
    assert studio_lighting._FLICKER_HELP["torch"] in [w.text for w in _panel(fake, monkeypatch)]
    _press(fake, monkeypatch, "Done")
    assert (fake.panel, fake.lighting.light, fake.selected, fake.tool) == ("inspect", None, None, "select")


def test_deleting_a_light_lets_go_of_it_when_others_follow_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """The editor itself lets go (Studio's _after_change only drops an index past the end: here light 1 moves up to 0)."""
    fake = _studio(_room((100.0, 100.0), (300.0, 100.0)))
    fake.lighting.light = 0
    _press(fake, monkeypatch, "Delete")
    assert (fake.edits, fake.lighting.light) == (["Light deleted."], None)
    assert [light["x"] for light in ops.lights(fake.scene)] == [300.0]


def test_engine_studio_keeps_the_lighting_helpers_as_the_same_objects() -> None:
    import engine.studio as studio

    for name in ("_brighter", "_dimmer", "HD2D_SHADOW_NOTES", "HD2D_SHADOW_TAGS", "hd2d_shadow_summary"):
        assert getattr(studio, name) is getattr(studio_lighting, name), name


MOVED = {"light", "open_lighting", "_room_settings", "_lit", "set_room_lighting", "_shift_ambient", "arm_light",
         "place_light", "set_light", "duplicate_light", "delete_light", "_light_handles", "_preview_lights",
         "_draw_lights", "_lighting_panel", "_room_lighting", "_hd2d_room_lighting", "_set_hd2d_shadows",
         "_shadow_fine_tune", "_set_light_field", "_set_light_height", "_flicker_rows", "_select_light",
         "_hd2d_shadow_allocation", "_light_inspector", "_hd2d_lamp_rows", "_hd2d_room_light_inspector"}


def test_the_lighting_state_and_methods_have_one_owner() -> None:
    """No other Studio module keeps or calls the lighting editor's members on itself (a caller left on the old name)."""
    found = []
    for path in sorted((ROOT / "engine").glob("studio*.py")):
        if path == MODULE:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Attribute) and node.attr in MOVED and isinstance(node.value, ast.Name)
                    and node.value.id in ("self", "studio")) or (isinstance(node, ast.FunctionDef) and node.name in MOVED):
                found.append(f"{path.name}:{node.lineno} {getattr(node, 'attr', None) or getattr(node, 'name', '')}")
    assert found == [], f"the lighting editor's members outside engine.studio_lighting (use Studio.lighting): {found}"


def _findings(tree: ast.Module) -> list[str]:
    """A ``.studio`` reached from anything but the editor's own ``self``, anywhere in the module, or anything in the
    class body but a plain method: a module-level helper, a class-level attribute or a helper nested in a method given
    the editor would reach Studio's members unseen by tests/test_studio_units.py (REVIEW_979 P3-2, REVIEW_978 P3-1)."""
    out: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            out += [f"{node.name}:{item.lineno}: only plain methods in the class body" for item in node.body
                    if not isinstance(item, ast.FunctionDef) or item.decorator_list]
    methods = {id(m) for c in tree.body if isinstance(c, ast.ClassDef) for m in c.body}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.Lambda)) and id(fn) not in methods and "self" in {
                a.arg for a in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs}:
            out.append(f"{getattr(fn, 'name', 'lambda')}:{fn.lineno}: a parameter named self outside the editor's methods")
    out += [f"{n.lineno}: {ast.unparse(n)}" for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == "studio"
            and not (isinstance(n.value, ast.Name) and n.value.id == "self")]
    return out


def test_nothing_but_the_editor_s_own_methods_reaches_studio() -> None:
    assert _findings(ast.parse(MODULE.read_text(encoding="utf-8"))) == []


@pytest.mark.parametrize("planted", [
    "def _zoom_of(editor):\n    return editor.studio.zoom\n",  # a module-level helper given the editor
    "def _zoom_of(self):\n    return self.studio.zoom\n",
])
def test_the_reach_check_sees_a_helper_outside_the_methods(planted: str) -> None:
    assert _findings(ast.parse(MODULE.read_text(encoding="utf-8") + "\n\n" + planted))


def test_the_reach_check_sees_a_class_attribute_and_a_nested_helper() -> None:
    source = MODULE.read_text(encoding="utf-8")
    prop = source.replace("    def open_lighting(", "    zoom = property(lambda self: self.studio.zoom)\n\n    def open_lighting(", 1)
    nested = source.replace("        third, fifth = (width - 8) // 3, (width - 16) // 5",
                            "        def _of(editor: Any) -> Any:\n            return editor.studio.zoom\n\n"
                            "        third, fifth = (width - 8) // 3, (width - 16) // 5", 1)
    assert prop != source and nested != source
    assert _findings(ast.parse(prop)) and _findings(ast.parse(nested))
