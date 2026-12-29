"""Equipment layers: an equipped item's ``layers`` ({body sheet: layer sheet}) drawn over the player's Animator frame.

The Animator composites the layer frames onto the body frame (engine/behaviours/animator.py ``_composite``), so the
renderers draw one ordinary Texture. Tiny sheets are generated here; arcade Textures are CPU-side (no GL)."""

from __future__ import annotations

import sys
import time
import tracemalloc
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from arcade import Sprite, Texture
from PIL import Image

from engine.assets import AssetManager
from engine.behaviours import animator as A
from engine.config import EngineConfig
from engine.game_state_controller import GameStateController
from engine.hd2d.renderer import Camera, Hd2dRenderer
from engine.inventory import ItemDatabase, ItemDefinition, get_or_create_inventory
from engine.ui_overlays.hit_flash import _Flashed

# (it imports arcade, which the fast tier blocks; and it writes sheets to disk)
pytestmark = pytest.mark.integration

GREEN, RED, BLUE, GOLD = (0, 200, 0, 255), (255, 0, 0, 255), (0, 0, 255, 255), (250, 200, 0, 255)


def _sheet(path: Path, frames: int, size: int, pixels: dict[tuple[int, int], tuple[int, ...]], core: bool = False) -> str:
    """A row of ``frames`` square frames: ``pixels`` set in each (and the frame index as a grey pixel's red), plus an
    opaque body ``core`` (the middle of the frame) when asked."""
    image = Image.new("RGBA", (frames * size, size), (0, 0, 0, 0))
    for f in range(frames):
        if core:
            for x in range(size // 4, size - size // 4):
                for y in range(size // 4, size):
                    image.putpixel((f * size + x, y), GREEN)
            image.putpixel((f * size + size // 2, size // 2), (f * 40, 90, 90, 255))
        for (x, y), colour in pixels.items():
            image.putpixel((f * size + x, y), colour)
    image.save(path)
    return str(path)


def _item(item_id: str, slot: str, layers: dict[str, str]) -> ItemDefinition:
    return ItemDefinition(id=item_id, name=item_id, description="", icon=None, stackable=False, max_stack=1,
                          tags=["equipment"], effects={}, slot=slot, layers=layers)


class _World:
    """A window with real assets and a real game state controller, the player's sprite and its Animator."""

    def __init__(self, tmp: Path, slots: list[str]) -> None:
        self.body = _sheet(tmp / "hero.png", 4, 8, {}, core=True)
        self.body2 = _sheet(tmp / "hero_tunic.png", 4, 8, {(0, 7): GOLD}, core=True)
        self.combat = _sheet(tmp / "hero_combat.png", 2, 16, {}, core=True)
        self.sword = _sheet(tmp / "sword.png", 4, 8, {(7, 0): RED, (4, 4): RED})  # reaches out of the body
        self.sword_combat = _sheet(tmp / "sword_combat.png", 2, 16, {(15, 0): RED})
        self.mail = _sheet(tmp / "mail.png", 4, 8, {(4, 4): BLUE})
        items = [_item("sword", "weapon", {self.body: self.sword, self.combat: self.sword_combat}),
                 _item("mail", "armor", {self.body: self.mail}),
                 _item("plain", "accessory", {}),
                 _item("ghost", "accessory", {self.body: str(tmp / "missing.png")})]
        config = EngineConfig()
        config.equipment_slots = slots
        self.window = SimpleNamespace(assets=AssetManager(), engine_config=config)
        self.window.game_state_controller = self.gs = GameStateController(self.window)  # type: ignore[arg-type]
        import engine.inventory

        engine.inventory._ITEM_DB_CACHE = ItemDatabase({i.id: i for i in items})  # (the fixture restores it)
        inv = get_or_create_inventory(self.gs.state.values)
        for item in items:
            inv.add_item(item.id)
        self.sprite, self.anim = self.spawn()

    def clips(self) -> dict[str, Any]:
        walk = {"sheet": self.body, "frame_width": 8, "frame_height": 8, "frames": 4, "fps": 8}
        return {"walk_right": walk, "walk_left": {**walk, "flip_x": True},
                "attack": {"sheet": self.combat, "frame_width": 16, "frame_height": 16, "frames": 2, "fps": 8}}

    def spawn(self) -> tuple[Sprite, A.SpriteAnimatorBehaviour]:
        """The player as a room load builds it: tag first, then its behaviours."""
        sprite = Sprite()
        sprite.mesh_tag = "player"  # type: ignore[attr-defined]
        sprite.mesh_entity_data = {}  # type: ignore[attr-defined]
        anim = A.SpriteAnimatorBehaviour(sprite, self.window, animations=self.clips(), animation_state="walk_right")
        return sprite, anim

    def body_frame(self, clip: str = "walk_right") -> Texture:
        return self.anim.animations[clip][self.anim.frame_index]

    def shown(self) -> Texture:
        self.anim.late_update(0.0)
        return self.sprite.texture


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import engine.inventory

    monkeypatch.setattr(engine.inventory, "_ITEM_DB_CACHE", None)
    A._composites.clear()
    yield _World(tmp_path, ["weapon", "armor", "accessory"])
    A._composites.clear()


def _px(texture: Texture, xy: tuple[int, int]) -> tuple[int, ...]:
    return tuple(texture.image.convert("RGBA").getpixel(xy))


def test_a_clip_of_another_frame_size_keeps_its_feet_line_with_layers_on(world: _World) -> None:
    """``feet_up`` (engine.physics_model.feet_line): the line is the clip's, worn sword or not."""
    from engine.physics_model import feet_line

    clips = world.clips()
    clips = {"attack": {**clips.pop("attack"), "feet_up": 6}, **clips}  # (the blow first: it rests in its idle clip all the same)
    world.sprite.mesh_entity_data = {"feet_up": 0}  # type: ignore[attr-defined]
    world.sprite.center_y = 100.0
    world.anim = A.SpriteAnimatorBehaviour(world.sprite, world.window, animations=clips, animation_state="attack",
                                           idle_clip="walk_right")
    assert feet_line(world.sprite).rest == (8.0, 8.0)  # type: ignore[union-attr]
    lines = []
    for item in (None, "sword"):
        if item:
            assert world.gs.equip_item(item)["ok"]
        for clip in ("walk_right", "attack"):
            world.anim.play(clip, force=True)
            texture, line = world.shown(), feet_line(world.sprite)
            assert line is not None and (texture is world.body_frame(clip)) is (item is None)
            lines.append((line.stands, line.below, texture.height))
    assert lines == [(96.0, 0.0, 8), (96.0, 6.0, 16)] * 2


def test_equipping_shows_the_layer_at_once_and_unequipping_gives_the_body_frame_back(world: _World) -> None:
    assert world.shown() is world.body_frame()  # nothing equipped: the body Texture itself
    assert world.gs.equip_item("sword")["ok"]
    shown = world.shown()
    assert shown is not world.body_frame() and _px(shown, (7, 0)) == RED and _px(shown, (2, 6)) == GREEN
    assert shown.image.size == (8, 8)
    world.gs.unequip("weapon")
    assert world.shown() is world.body_frame()


def test_layers_stack_in_slot_order_over_the_body(world: _World, tmp_path: Path) -> None:
    world.gs.equip_item("sword")
    world.gs.equip_item("mail")
    assert _px(world.shown(), (4, 4)) == BLUE  # armor (the later slot) over weapon
    world.window.engine_config.equipment_slots = ["armor", "weapon", "accessory"]
    world.gs.unequip("armor")
    world.shown()
    world.gs.equip_item("mail")  # (the order is looked up again on an equipment change)
    assert _px(world.shown(), (4, 4)) == RED


def test_a_clip_from_a_larger_sheet_takes_its_own_layer_or_none(world: _World) -> None:
    world.gs.equip_item("sword")
    world.gs.equip_item("mail")  # (mail has no combat art)
    world.anim.play("attack")
    shown = world.shown()
    assert shown.image.size == (16, 16) and _px(shown, (15, 0)) == RED and _px(shown, (8, 12)) == GREEN
    world.gs.unequip("weapon")
    assert world.shown() is world.body_frame("attack")  # no item maps the combat sheet: the body frame


def test_the_composite_keeps_the_body_frame_s_hit_box(world: _World) -> None:
    world.gs.equip_item("sword")
    shown = world.shown()
    body = world.body_frame()
    assert shown.hit_box_points == body.hit_box_points
    assert Texture(shown.image).hit_box_points != body.hit_box_points  # (the sword alone would have moved it)
    assert world.sprite.hit_box.points == body.hit_box_points  # (so the shadow anchor and depth sort too)


def test_a_flipped_clip_mirrors_the_composite_and_keeps_its_flipped_hit_box(world: _World) -> None:
    world.gs.equip_item("sword")
    world.anim.play("walk_left")
    shown = world.shown()
    assert _px(shown, (0, 0)) == RED  # the sword at the top right, mirrored to the top left
    assert shown.hit_box_points == world.body_frame("walk_left").hit_box_points


def test_layers_show_after_a_save_load_and_a_room_change(world: _World) -> None:
    world.gs.equip_item("sword")
    saved = world.gs.export_state()
    world.gs.unequip("weapon")
    assert world.shown() is world.body_frame()
    world.gs.replace_state(saved)
    assert _px(world.shown(), (7, 0)) == RED
    world.sprite, world.anim = world.spawn()  # the next room's player, a new Animator
    assert _px(world.sprite.texture, (7, 0)) == RED and _px(world.shown(), (7, 0)) == RED


def test_an_item_in_a_slot_the_config_does_not_list_never_shows(world: _World) -> None:
    world.gs.state.equipment["cloak"] = "sword"  # an old save's slot: kept, inert
    assert world.shown() is world.body_frame()


def test_an_appearance_swap_of_the_clip_s_frames_keeps_the_layer(world: _World) -> None:
    world.gs.equip_item("sword")
    assert _px(world.shown(), (0, 7)) != GOLD
    world.anim.animations["walk_right"] = world.window.assets.load_sprite_sheet(world.body2, 8, 8, 4, 0)
    shown = world.shown()
    assert _px(shown, (0, 7)) == GOLD and _px(shown, (7, 0)) == RED


def test_a_missing_layer_sheet_warns_once_and_shows_no_layer(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(A, "_missing_layer_sheets", set())
    warning = MagicMock()
    monkeypatch.setattr(A.logger, "warning", warning)
    world.gs.equip_item("ghost")
    assert world.shown() is world.body_frame()
    world.sprite, world.anim = world.spawn()  # (a room change)
    assert world.shown() is world.body_frame()
    assert [c.args[1] for c in warning.call_args_list] == [str(Path(world.body).parent / "missing.png")]


@contextmanager
def _controller_polling_held() -> Iterator[None]:
    """pyglet's gamepad thread (Windows, ~60 times a second) held still: tracemalloc counts every thread's memory, so
    what it allocated in between read as the Animator's. It takes this lock each round."""
    xinput = sys.modules.get("pyglet.input.win32.xinput")
    if xinput is None:
        yield
        return
    with xinput._device_manager._dev_lock:
        time.sleep(0.05)  # (three of its rounds: it is waiting for the lock by now)
        yield


def test_nothing_with_layers_equipped_allocates_nothing_per_frame(world: _World,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """The fast path: equipment unchanged and nothing layered. No byte counts (a 3.11 frame allocates and frees a
    few bytes of its own that 3.13 doesn't): what it keeps is checked, and that it does no layer work."""
    world.gs.equip_item("plain")
    world.shown()
    seen = world.anim._equipment_seen
    for name in ("_equipped_layers", "_frames_of_layer"):
        monkeypatch.setattr(world.anim, name, MagicMock(side_effect=AssertionError(f"{name} on the fast path")))
    monkeypatch.setattr(A, "_composite", MagicMock(side_effect=AssertionError("_composite on the fast path")))

    def run(frames: list[None]) -> tuple[int, int]:
        """(memory kept, peak above the start) over ``frames`` frames."""
        loop = iter(frames)  # (made before measuring; no ints counted either)
        base = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        for _ in loop:
            world.anim._apply_frame()
        current, peak = tracemalloc.get_traced_memory()
        return current - base, peak - base

    short, long_ = [None] * 20, [None] * 2000
    with _controller_polling_held():
        tracemalloc.start()
        try:
            run(short)  # (warm)
            kept_short, peak_short = run(short)
            kept_long, peak_long = run(long_)
        finally:
            tracemalloc.stop()
    assert world.anim._equipment_seen is seen  # the last equipment isn't copied again while it is unchanged
    assert kept_short == 0 and kept_long == 0  # nothing retained
    assert peak_long <= peak_short  # whatever a frame borrows doesn't grow with the number of frames
    assert world.sprite.texture is world.body_frame()



def test_with_nothing_layered_worn_the_animator_never_asks_who_the_player_is(world: _World,
                                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """TD2-S5b item 0: every animated sprite runs this every frame. With no layered item worn it stops at the worn
    layers: the player check (which lowered the tag, a new string each frame: the allocation test's window grew 3x
    under tracemalloc and pyglet's XInput thread landed in it far more often) isn't reached."""
    world.gs.equip_item("plain")
    world.shown()
    for name in ("could_be_player", "is_player"):
        monkeypatch.setattr(A, name, MagicMock(side_effect=AssertionError(f"{name} with nothing layered worn")),
                            raising=False)
    for _ in range(3):
        world.anim.update(0.2)
        world.anim.late_update(0.0)
    assert world.sprite.texture is world.body_frame()


def test_the_2d_hit_flash_tints_the_layered_player(world: _World) -> None:
    world.gs.equip_item("sword")
    composite = world.shown()
    flashed = _Flashed(world.sprite)
    flashed.apply((255, 255, 255), 0.5)
    world.anim.frame_index = 1
    assert world.shown() is not composite and world.shown() is not world.body_frame()  # (this PR: a composite)
    # The colour lines below hold without this PR too (a texture change never touched ``color``): they only guard
    # against a later change that resets the tint when a layered frame is applied.
    assert tuple(world.sprite.color)[:3] == (255, 255, 255)  # (white base: tint toward white stays white)
    world.sprite.color = (100, 100, 100, 255)
    flashed = _Flashed(world.sprite)
    flashed.apply((255, 0, 0), 1.0)
    world.anim.frame_index = 2
    world.shown()
    assert tuple(world.sprite.color)[:3] == (255, 0, 0)  # a new layered frame keeps the flash's tint


def test_the_hd2d_billboard_is_the_composite(world: _World) -> None:
    world.gs.equip_item("sword")
    composite = world.shown()
    world.sprite.position = (320.0, 96.0)
    stub = SimpleNamespace(camera=Camera(30.0, 12.0, 53.5, False), _sprite_texture=lambda texture: texture,
                           elevation_of=Hd2dRenderer.elevation_of, _quad=Hd2dRenderer._quad)
    _, _, ranges = Hd2dRenderer._sprite_quads(stub, [world.sprite], False, stretch=1.0)  # type: ignore[arg-type]
    assert [r[0] for r in ranges] == [composite]

    class _Ctx:
        NEAREST = 0

        def texture(self, size: Any, components: int, data: bytes, filter: Any) -> bytes:  # noqa: A002
            return bytes(data)

    uploaded = Hd2dRenderer._sprite_texture(SimpleNamespace(ctx=_Ctx(), _sprite_textures={}), composite)  # type: ignore[arg-type]
    picture = Image.frombytes("RGBA", (8, 8), uploaded)
    assert picture.getpixel((7, 0)) == RED and picture.getpixel((2, 6)) == GREEN  # the sword over the body


def test_items_json_layers_load_survive_an_item_editor_save_and_are_validated(tmp_path: Path,
                                                                               monkeypatch: pytest.MonkeyPatch) -> None:
    import engine.inventory
    from engine.editor.item_editor_model import save_items, validate_item

    monkeypatch.setattr(engine.inventory, "_ITEM_DB_CACHE", None)
    target = tmp_path / "assets" / "data" / "items.json"
    sword = {"id": "sword", "name": "Sword", "tags": ["weapon"], "layers": {"hero.png": "sword.png"}}
    save_items([sword, {"id": "potion", "name": "Potion"}], target)
    loaded = engine.inventory.ItemDatabase.load(tmp_path)
    assert loaded.items["sword"].layers == {"hero.png": "sword.png"} and loaded.items["potion"].layers == {}
    assert "layers" not in target.read_text(encoding="utf-8").split('"potion"')[1]
    assert validate_item({"id": "x", "layers": {"hero.png": 3}}, []) == [
        "layers must map body sheet paths to layer sheet paths"]
    assert validate_item({"id": "x", "layers": ["sword.png"]}, []) != []
    target.write_text('{"items": [{"id": "odd", "layers": {"hero.png": "ok.png", "": "x.png", "b.png": 1}}]}',
                      encoding="utf-8")
    assert engine.inventory.ItemDatabase.load(tmp_path).items["odd"].layers == {"hero.png": "ok.png"}


def test_another_entity_on_the_same_clips_keeps_its_own_frame(world: _World) -> None:
    world.gs.equip_item("sword")
    assert _px(world.shown(), (7, 0)) == RED
    npc = Sprite()
    npc.mesh_entity_data = {}  # type: ignore[attr-defined]  # (no tag: not the player)
    anim = A.SpriteAnimatorBehaviour(npc, world.window, animations=world.clips(), animation_state="walk_right")
    anim.late_update(0.0)
    assert npc.texture is anim.animations["walk_right"][0]



def test_of_two_tagged_players_both_wearing_layers_only_the_primary_shows_them(world: _World) -> None:
    """TD2-S5b item 4 (TD2-S5's condition 3, by behaviour): the equipment is the player's, and of two tagged players
    in the room only the one the game finds (the first) wears it; the other shows its own body frame."""
    from engine.player_identity import REMOTE_AVATAR

    second, second_anim = world.spawn()
    world.window.scene_controller = SimpleNamespace(all_sprites=[world.sprite, second], entities=None)
    world.gs.equip_item("sword")
    world.gs.equip_item("mail")
    assert _px(world.shown(), (7, 0)) == RED and _px(world.sprite.texture, (4, 4)) == BLUE
    second_anim.late_update(0.0)
    assert second.texture is second_anim.animations["walk_right"][second_anim.frame_index]
    setattr(world.sprite, REMOTE_AVATAR, True)  # (the first is a peer's avatar: the second is this window's player)
    second_anim.late_update(0.0)
    assert _px(second.texture, (7, 0)) == RED
    world.anim.late_update(0.0)
    assert world.sprite.texture is world.anim.animations["walk_right"][world.anim.frame_index]


def _broken_items(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """items.json that the real loader fails on with a TypeError (``"tags": null``); returns the spied load."""
    import engine.inventory

    (tmp_path / "assets" / "data").mkdir(parents=True)
    (tmp_path / "assets" / "data" / "items.json").write_text(
        '{"items": [{"id": "sword", "tags": null}]}', encoding="utf-8")
    real = engine.inventory.ItemDatabase.load.__func__  # type: ignore[attr-defined]
    load = MagicMock(side_effect=lambda root=None: real(engine.inventory.ItemDatabase, tmp_path))
    monkeypatch.setattr(engine.inventory.ItemDatabase, "load", load)
    monkeypatch.setattr(engine.inventory, "_ITEM_DB_CACHE", None)
    with pytest.raises(TypeError):
        engine.inventory.load_item_database()
    load.reset_mock()
    return load


def _registry_animator(world: _World) -> tuple[Sprite, Any]:
    """The player's Animator as a room load makes it (the registry: a constructor TypeError there rebuilds it with
    no config, i.e. no clips)."""
    from engine.behaviours.registry import create_behaviour

    sprite = Sprite()
    sprite.mesh_tag = "player"  # type: ignore[attr-defined]
    sprite.mesh_entity_data = {}  # type: ignore[attr-defined]
    anim = create_behaviour("Animator", sprite, world.window, config={"animations": world.clips(),
                                                                      "animation_state": "walk_right"})
    return sprite, anim


def test_a_broken_items_json_with_nothing_equipped_is_never_read_by_the_animator(
        tmp_path: Path, world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    load = _broken_items(tmp_path / "broken", monkeypatch)
    sprite, anim = _registry_animator(world)
    assert anim is not None and not anim._disabled and set(anim.animations) == {"walk_right", "walk_left", "attack"}
    anim.update(0.2)
    anim.late_update(0.0)
    assert anim.frame_index == 1 and sprite.texture is anim.animations["walk_right"][1]  # (it animates)
    assert load.call_count == 0


def test_a_broken_items_json_with_an_item_equipped_shows_the_body_frame(
        tmp_path: Path, world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    load = _broken_items(tmp_path / "broken", monkeypatch)
    world.gs.state.values["inventory"] = {"items": {"sword": 1}}  # (as a save holds it: no database involved)
    world.gs.state.equipment["weapon"] = "sword"
    sprite, anim = _registry_animator(world)
    assert anim is not None and not anim._disabled and set(anim.animations) == {"walk_right", "walk_left", "attack"}
    anim.late_update(0.0)
    assert sprite.texture is anim.animations["walk_right"][0]
    assert load.call_count >= 1  # (it was read, and failed)
