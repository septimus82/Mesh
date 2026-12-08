"""Contract tests for the Scene Render Pipeline.

Verifies that the pipeline:
1. Sorts sprites correctly (y-sort, z-explicit, etc).
2. Generates correct draw commands (shadows, outlines).
3. Respects render context settings (batching, culling).
4. Is deterministic given the same input.
"""
# Mock these instead of strict typing for tests, or just pass dicts/objects if allowed
# But for now, let's just use Any or mocks where needed.
# We need the classes just for typing? No python is dynamic.
# But build_render_context expects them.
from dataclasses import dataclass
from unittest.mock import MagicMock

import pytest

import engine.optional_arcade as optional_arcade
from engine.render_queue import DrawSpriteCmd
from engine.scene_render_pipeline import (
    DrawPlan,
    SpriteDrawOp,
    build_render_context,
    compute_draw_plan,
    execute_scene_plan,
)

pytestmark = [pytest.mark.fast]

@dataclass
class MockShadowSettings:
    enabled: bool = False
    ao_enabled: bool = False
    contact_enabled: bool = False

@dataclass
class MockDepthTintSettings:
    enabled: bool = False

@dataclass
class MockOutlineSettings:
    enabled: bool = False


class MockSprite:
    def __init__(self, x=0, y=0, z=0, texture=None):
        self.center_x = x
        self.center_y = y
        self.width = 32
        self.height = 32
        self.scale = 1.0
        self.angle = 0.0
        self.alpha = 255
        self.color = (255, 255, 255, 255)
        self.texture = texture or MagicMock()
        self.mesh_entity_data = {"render_layer": 0, "depth_z": z}
        self.mesh_texture_key = ("texture", "mock")

class MockRenderQueue:
    def __init__(self):
        self.commands = []

    def submit(self, cmd):
        self.commands.append(cmd)

    def flush(self):
        pass

    def is_enabled(self):
        return True


class MockRenderOnlySprite:
    def __init__(self):
        self.center_x = 0
        self.center_y = 0
        self.width = 16
        self.height = 16
        self.scale = 1.0
        self.angle = 0.0
        self.alpha = 255
        self.color = (255, 255, 255, 255)
        self.texture = MagicMock()
        self.mesh_entity_data = {"render_layer": 0, "depth_z": 0}
        self.mesh_texture_key = ("texture", "render_only")
        self.render_called = False

    def render(self):
        self.render_called = True

def test_build_context_defaults():
    """Verify build_render_context creates a valid context with default settings."""
    ctx = build_render_context(
        sprites=[],
        background_planes=[],
        camera_pos=(0, 0),
        viewport_size=(800, 600),
        zoom=1.0,
        sort_mode="y_sort",
        shadows_enabled=False,
        shadows_ao_enabled=False,
        shadows_contact_enabled=False,
        depth_tint_settings=MockDepthTintSettings(),
        outline_settings=MockOutlineSettings(),
        use_culling=False
    )
    assert ctx.sort_mode == "y_sort"
    assert isinstance(ctx.shadows_enabled, bool)
    assert not ctx.use_culling

def test_compute_draw_plan_sorting():
    """Verify sprites are sorted correctly (y-sort)."""
    s1 = MockSprite(y=100)
    s2 = MockSprite(y=0)
    s3 = MockSprite(y=200)

    ctx = build_render_context(
        sprites=[s1, s2, s3],
        background_planes=[],
        camera_pos=(0, 0),
        viewport_size=(800, 600),
        zoom=1.0,
        sort_mode="y_sort",
        shadows_enabled=False,
        shadows_ao_enabled=False,
        shadows_contact_enabled=False,
        depth_tint_settings=MockDepthTintSettings(),
        outline_settings=MockOutlineSettings(),
        use_culling=False
    )

    plan = compute_draw_plan(ctx)

# Sort uses render_sort_model.
    # World y points up (arcade), so the highest sprite stands furthest back:
    # High Y (top of the screen) -> first -> back; Low Y (bottom) -> last -> front.

    assert len(plan.sprite_ops) == 3
    # Expect order: s3 (200), s1 (100), s2 (0)
    assert plan.sprite_ops[0].sprite == s3
    assert plan.sprite_ops[1].sprite == s1
    assert plan.sprite_ops[2].sprite == s2


def test_compute_draw_plan_culling_accepts_tuple_sprite_scale():
    """Arcade may expose non-uniform sprite scale as a tuple."""
    sprite = MockSprite(x=0, y=0)
    sprite.width = None
    sprite.height = None
    sprite.texture.width = 32
    sprite.texture.height = 64
    sprite.scale = (2.0, 0.5)

    ctx = build_render_context(
        sprites=[sprite],
        background_planes=[],
        camera_pos=(0, 0),
        viewport_size=(800, 600),
        zoom=1.0,
        sort_mode="y_sort",
        shadows_enabled=False,
        shadows_ao_enabled=False,
        shadows_contact_enabled=False,
        depth_tint_settings=MockDepthTintSettings(),
        outline_settings=MockOutlineSettings(),
        use_culling=True,
        camera_rect=(-100, -100, 100, 100),
    )

    plan = compute_draw_plan(ctx)

    assert [op.sprite for op in plan.sprite_ops] == [sprite]


def test_execution_emits_commands():
    """Verify execute_scene_plan submits DrawSpriteCmds to the queue."""
    sprite = MockSprite(x=10, y=20)
    ctx = build_render_context(
        sprites=[sprite],
        background_planes=[],
        camera_pos=(0, 0),
        viewport_size=(800, 600),
        zoom=1.0,
        sort_mode="y_sort",
        shadows_enabled=False,
        shadows_ao_enabled=False,
        shadows_contact_enabled=False,
        depth_tint_settings=MockDepthTintSettings(),
        outline_settings=MockOutlineSettings(),
        use_culling=False
    )
    plan = compute_draw_plan(ctx)

    queue = MockRenderQueue()
    execute_scene_plan(plan, render_queue=queue, use_batching=True)

    assert len(queue.commands) == 1
    cmd = queue.commands[0]
    assert isinstance(cmd, DrawSpriteCmd)
    assert cmd.x == 10
    assert cmd.y == 20

def test_shadow_generation():
    """Verify shadow operations are generated if enabled."""
    sprite = MockSprite()

    # Enable shadows
    ctx = build_render_context(
        sprites=[sprite],
        background_planes=[],
        camera_pos=(0, 0),
        viewport_size=(800, 600),
        zoom=1.0,
        sort_mode="y_sort",
        shadows_enabled=True,
        shadows_ao_enabled=True,
        shadows_contact_enabled=False,
        depth_tint_settings=MockDepthTintSettings(),
        outline_settings=MockOutlineSettings(),
        use_culling=False
    )

    plan = compute_draw_plan(ctx)

    # Shadows are put into shadow_ops
    assert len(plan.shadow_ops) > 0

def test_determinism():
    """Verify the pipeline produces identical plans for identical inputs."""
    sprites = [MockSprite(y=i) for i in range(10)]
    args = dict(
        sprites=sprites,
        background_planes=[],
        camera_pos=(0,0),
        viewport_size=(800,600),
        zoom=1.0,
        sort_mode="y_sort",
        shadows_enabled=False,
        shadows_ao_enabled=False,
        shadows_contact_enabled=False,
        depth_tint_settings=MockDepthTintSettings(),
        outline_settings=MockOutlineSettings(),
        use_culling=False
    )

    ctx1 = build_render_context(**args)
    ctx2 = build_render_context(**args)

    plan1 = compute_draw_plan(ctx1)
    plan2 = compute_draw_plan(ctx2)

    # Compare op lists
    assert len(plan1.sprite_ops) == len(plan2.sprite_ops)
    for op1, op2 in zip(plan1.sprite_ops, plan2.sprite_ops):
        assert op1.sprite == op2.sprite


def test_execute_scene_plan_uses_render_when_draw_missing(monkeypatch):
    sprite = MockRenderOnlySprite()
    plan = DrawPlan(background_ops=[], shadow_ops=[], sprite_ops=[SpriteDrawOp(sprite=sprite)])

    monkeypatch.setattr(optional_arcade, "arcade", object())

    execute_scene_plan(plan, render_queue=None, use_batching=False)

    assert sprite.render_called is True



def _edge_shadow_plan(camera_rect, *, ao: bool = True, contact: bool = True, **entity):
    sprite = MockSprite(x=0, y=0)
    sprite.mesh_ground_shadow = (40.0, 14.0)
    sprite.mesh_entity_data.update(entity)
    ctx = build_render_context(
        sprites=[sprite], background_planes=[], camera_pos=(0, 0), viewport_size=(800, 600), zoom=1.0,
        sort_mode="y_sort", shadows_enabled=True, shadows_ao_enabled=ao, shadows_contact_enabled=contact,
        depth_tint_settings=MockDepthTintSettings(), outline_settings=MockOutlineSettings(),
        use_culling=camera_rect is not None, camera_rect=camera_rect,
    )
    return compute_draw_plan(ctx).shadow_ops


def _box(op):
    return (op.cx - op.width / 2, op.cy - op.height / 2, op.cx + op.width / 2, op.cy + op.height / 2)


@pytest.mark.parametrize("ao, entity", [
    (True, {}),  # AO (1.25x the base) reaches past it
    (False, {"shadow_contact_scale": 2.0}),  # no AO; a contact shadow bigger than the base reaches past it
    (True, {"shadow_contact_scale": 2.0}),  # a contact shadow bigger than the AO reaches past both
], ids=["ao", "contact_no_ao", "contact_past_ao"])
def test_shadow_cull_keeps_shadows_reaching_past_the_base_at_each_camera_edge(ao, entity):
    """R-P2 / F5: an entity is culled on the union of all its shadow ellipses, so an AO or contact ellipse that still
    reaches into the view past the others is drawn, with them, instead of popping in a frame late. At each of the four
    camera edges the view's border sits halfway between the farthest-reaching ellipse and the next one in."""
    full = _edge_shadow_plan(None, ao=ao, **entity)
    boxes = [_box(op) for op in full]
    for index, side in enumerate(("left", "bottom", "right", "top")):
        outward = -1 if index < 2 else 1
        reach = sorted((box[index] * outward for box in boxes), reverse=True)
        gap = reach[0] - reach[1]
        assert gap > 0, f"the scene must have one shadow ellipse reaching past the others on the {side}: {boxes}"
        edge = (reach[0] - gap / 2) * outward  # inside the farthest ellipse, past every other one
        view = [-500.0, -500.0, 500.0, 500.0]
        view[index ^ 2] = edge  # the view lies on the far side of `edge`: its near border is `edge`
        view[index] = edge + outward * 1000.0
        view = (min(view[0], view[2]), min(view[1], view[3]), max(view[0], view[2]), max(view[1], view[3]))
        assert _edge_shadow_plan(view, ao=ao, **entity) == full, side


def test_shadow_cull_still_drops_an_entity_whose_shadows_all_lie_outside_the_view():
    full = _edge_shadow_plan(None)
    right = max(_box(op)[2] for op in full)
    assert _edge_shadow_plan((right + 2.0, -500.0, right + 1000.0, 500.0)) == []
    assert _edge_shadow_plan((right + 0.5, -500.0, right + 1000.0, 500.0)) == full  # within the 1-unit margin


@pytest.mark.parametrize("ao, contact", [(True, True), (True, False), (False, True), (False, False)])
def test_shadow_ops_are_ao_base_contact_as_the_shadow_model_says(ao, contact):
    """R-P2: the plan keeps each entity's AO (under), base and contact (over) ellipses, their sizes, offsets and alphas."""
    from engine.sprite_shadow_model import compute_sprite_multi_shadow

    sprite = MockSprite(x=0, y=0)
    model = compute_sprite_multi_shadow(sprite, contact_enabled=contact, ao_enabled=ao, base_width=40.0, base_height=14.0)
    expected = [(e.cx, e.cy, e.width, e.height, (20, 20, 20, int(a * 255)))
                for e, a in ((model.ao_ellipse, model.ao_alpha), (model.base_ellipse, model.base_alpha),
                             (model.contact_ellipse, model.contact_alpha)) if e is not None]
    assert len(expected) == 1 + ao + contact
    ops = _edge_shadow_plan(None, ao=ao, contact=contact)
    assert [(op.cx, op.cy, op.width, op.height, op.color) for op in ops] == expected
