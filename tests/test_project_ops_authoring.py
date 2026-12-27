"""Milestone 5 authoring operations: pictures, animation, collision, conversations,
conditions and trigger zones, each mapped onto the runtime's existing data."""

from __future__ import annotations

import pytest

from engine import project_ops as ops
from engine.behaviours.dialogue import Dialogue

pytestmark = pytest.mark.fast

PLAYER = {
    "id": "start_player", "name": "Player", "tag": "player", "x": 128.0, "y": 128.0,
    "sprite": "assets/sprites/animated_player.png", "behaviours": ["PlayerController"],
    "sprite_sheet": {"columns": 4, "rows": 2, "frame_width": 64, "frame_height": 64},
    "animations": {"idle": {"fps": 4, "frames": [0, 1, 2, 3], "loop": True}},
}


def _scene() -> dict:
    return {"name": "Start", "schema_version": 1, "version": 1, "entities": [dict(PLAYER)]}


def _with_grave() -> tuple[dict, str]:
    return ops.place_blank(_scene(), "start", "Grave", 320, 200)


def test_blank_objects_get_unique_names_and_a_picture_later() -> None:
    scene, first = _with_grave()
    scene, second = ops.place_blank(scene, "start", "Grave", 400, 200)
    assert first != second and ops.find_entity(scene, second)["name"] == "Grave 2"
    scene = ops.set_picture(scene, first, "assets/sprites/grave.png")
    scene = ops.set_look(scene, first, scale=2, flip_x=True)
    grave = ops.find_entity(scene, first)
    assert (grave["sprite"], grave["scale"], grave["flip_x"]) == ("assets/sprites/grave.png", 2.0, True)
    assert "flip_x" not in ops.find_entity(ops.set_look(scene, first, flip_x=False), first)
    with pytest.raises(ops.OpError, match="size"):
        ops.set_look(scene, first, scale=0)


def test_changing_or_removing_the_picture_never_loses_the_animation() -> None:
    # The My Game1 case: picture taken away, then chosen again: the animation is back.
    scene = ops.set_picture(_scene(), "start_player", None)
    scene = ops.set_picture(scene, "start_player", "assets/sprites/animated_player.png")
    player = ops.find_entity(scene, "start_player")
    assert player["animations"] == PLAYER["animations"] and player["sprite_sheet"] == PLAYER["sprite_sheet"]
    assert ops.animation_fit(player, (256, 128)) is None
    # A picture with a different layout: kept, but reported, and resettable.
    scene = ops.set_picture(scene, "start_player", "assets/sprites/small.png")
    player = ops.find_entity(scene, "start_player")
    assert "256x128" in ops.animation_fit(player, (32, 32))
    player = ops.find_entity(ops.reset_animation(scene, "start_player"), "start_player")
    assert "animations" not in player and "sprite_sheet" not in player


def test_animator_clips_follow_a_new_picture_only_when_asked() -> None:
    clips = ops.character_clips("assets/sprites/hero.png", 32, 48, 3, {"down": 0, "right": 2, "up": 3})
    scene = ops.set_picture(_scene(), "start_player", "assets/sprites/hero.png")
    scene = ops.set_animation(scene, "start_player", clips)
    kept = ops.set_picture(scene, "start_player", "assets/sprites/hero_red.png")
    assert "hero.png" in ops.animation_fit(ops.find_entity(kept, "start_player"), (96, 192))
    followed = ops.set_picture(scene, "start_player", "assets/sprites/hero_red.png", follow=True)
    assert ops.animation_fit(ops.find_entity(followed, "start_player"), (96, 192)) is None
    assert ops.animation_fit(ops.find_entity(ops.animation_use_picture(kept, "start_player"), "start_player"), (96, 192)) is None


def test_colliders_box_circle_or_the_whole_picture() -> None:
    scene, grave = _with_grave()
    scene = ops.set_collider(scene, grave, "box", w=40, h=12, offset_y=-20)
    assert ops.collider_of(ops.find_entity(scene, grave)) == {"kind": "box", "offset_x": 0.0, "offset_y": -20.0, "w": 40.0, "h": 12.0}
    scene = ops.set_collider(scene, grave, "circle", r=10)
    assert ops.collider_of(ops.find_entity(scene, grave))["r"] == 10.0
    scene = ops.set_collider(scene, grave, "picture")
    assert "components" not in ops.find_entity(scene, grave)
    with pytest.raises(ops.OpError, match="width"):
        ops.set_collider(scene, grave, "box", w=0)
    assert ops.find_entity(ops.set_solid(scene, grave, True), grave)["solid"] is True


def test_four_way_character_clips_mirror_right_for_left_and_replace_the_old_animation() -> None:
    clips = ops.character_clips("assets/sprites/hero.png", 32, 48, 3, {"down": 0, "right": 2, "up": 3},
                                walk_first=0, walk_count=3, idle_first=1, idle_count=1)
    assert clips["walk_right"]["start"] == 6 and clips["idle_down"]["start"] == 1
    assert clips["walk_left"]["flip_x"] is True and clips["walk_left"]["start"] == clips["walk_right"]["start"]
    assert ops.clip_position(clips["walk_up"], 3) == (3, 0)
    scene = ops.set_animation(_scene(), "start_player", clips)
    player = ops.find_entity(scene, "start_player")
    animator = player["behaviour_config"]["Animator"]
    assert "animations" not in player  # the frame-list animation would fight the Animator
    assert animator["directional_mode"] == "4-way" and animator["enable_auto_state"] is True
    assert animator["animation_state"] == "idle_down"
    scene = ops.set_clip(scene, "start_player", "walk_up", None)
    assert ops.find_entity(scene, "start_player")["behaviour_config"]["Animator"]["directional_mode"] == "none"
    assert "Animator" not in ops.entity_behaviours(ops.find_entity(ops.set_animation(scene, "start_player", {}), "start_player"))
    with pytest.raises(ops.OpError, match="don't fit"):
        ops.clip_spec("hero.png", 32, 32, 3, 0, 2, 3, 8)


def test_editing_a_clip_of_an_eight_way_character_keeps_it_eight_way() -> None:
    clips = ops.character_clips("assets/sprites/hero.png", 32, 48, 3, {"down": 0, "left": 1, "right": 2, "up": 3})
    scene = ops.set_animation(_scene(), "start_player", clips)
    clips |= {f"{kind}_{side}": dict(clips[f"{kind}_{side.split('_')[1]}"]) for kind in ("idle", "walk")
              for side in ("up_left", "up_right", "down_left", "down_right")}
    animator = ops.find_entity(scene, "start_player")["behaviour_config"]["Animator"]
    animator.update(directional_mode="8-way", animations=clips, facing_default="down_left",
                    animation_state="idle_down_left", speed_threshold=2.0)
    before = {k: v for k, v in animator.items() if k != "animations"}
    faster = {**clips["walk_up"], "fps": 12.0}
    for name, spec in (("walk_up", faster), ("walk_up_left", None), ("walk_up", None)):  # change, delete, delete
        scene = ops.set_clip(scene, "start_player", name, spec)
        now = ops.find_entity(scene, "start_player")["behaviour_config"]["Animator"]
        assert {k: v for k, v in now.items() if k != "animations"} == before, "only the clip changed"
        assert now["animations"].get(name) == spec
    walking = {k: v for k, v in clips.items() if k.split("_", 1)[1] in ops.DIRECTIONS}  # ("Set up walking")
    now = ops.find_entity(ops.set_animation(scene, "start_player", walking), "start_player")["behaviour_config"]["Animator"]
    assert (now["directional_mode"], now["animation_state"]) == ("4-way", "idle_down"), "four directions: four ways"


def test_a_conversation_built_line_by_line_with_choices_runs_in_the_dialogue_behaviour() -> None:
    scene, grave = _with_grave()
    scene, bare = ops.add_line(scene, grave, text="I cannot dig with my bare hands.")
    scene, dig = ops.add_line(scene, grave, text="Start digging?")
    scene, done = ops.add_line(scene, grave, text="The earth gives way.")
    assert ops.conversation(ops.find_entity(scene, grave))["nodes"][bare]["next"] == dig  # appended in order
    scene = ops.set_line(scene, grave, bare, next_line="")
    scene = ops.add_choice(scene, grave, dig, "Dig")
    scene = ops.add_choice(scene, grave, dig, "Leave it")
    scene = ops.set_choice(scene, grave, dig, 0, next_line=done, require_flags="has_shovel",
                           set_flags="grave_open", add_counters="graves_dug")
    scene = ops.set_start_rules(scene, grave, [{"node": done, "require_flags": ["grave_open"]},
                                               {"node": dig, "require_flags": ["has_shovel"]}])
    talk = ops.conversation(ops.find_entity(scene, grave))
    choice = talk["nodes"][dig]["choices"][0]
    assert choice == {"text": "Dig", "next": done, "require_flags": ["has_shovel"],
                      "set_flags": {"grave_open": True}, "inc_counters": {"graves_dug": 1.0}}
    assert talk["once"] is False and talk["start"] == bare

    entity = type("E", (), {"mesh_name": "Grave", "mesh_entity_data": {}})()
    behaviour = Dialogue(entity, None, **ops.find_entity(scene, grave)["behaviour_config"]["Dialogue"])
    assert behaviour._graph_nodes[dig]["choices"][0]["set_flags"] == {"grave_open": True}
    assert [rule["node"] for rule in behaviour._graph_starts] == [done, dig]



def test_set_choice_sets_and_clears_items_and_required_counters_with_the_games_rules() -> None:
    """E22/E43 choice keys through the room edit (the game wrote require_counters into the room file by hand)."""
    scene, grave = _with_grave()
    scene, line = ops.add_line(scene, grave, text="A toll, traveller.")
    scene = ops.add_choice(scene, grave, line, "Pay")
    scene = ops.set_choice(scene, grave, line, 0, require_counters={"gold": 50}, give_item="pass",
                           take_item={"id": "coin", "count": 2}, require_items=[" lamp ", {"id": "rope", "count": 1}])
    choice = ops.conversation(ops.find_entity(scene, grave))["nodes"][line]["choices"][0]
    assert choice == {"text": "Pay", "require_counters": {"gold": 50.0}, "give_item": ["pass"],
                      "take_item": [{"id": "coin", "count": 2}], "require_items": ["lamp", "rope"]}
    entity = type("E", (), {"mesh_name": "Grave", "mesh_entity_data": {}})()
    ran = Dialogue(entity, None, **ops.find_entity(scene, grave)["behaviour_config"]["Dialogue"])
    game = ran._graph_nodes[line]["choices"][0]  # the game reads what the edit wrote
    assert (game["require_counters"], game["give_item"], game["take_item"], game["require_items"]) == (
        {"gold": 50.0}, [("pass", 1)], [("coin", 2)], [("lamp", 1), ("rope", 1)])

    for key, bad, reason in (("require_counters", {"gold": "lots"}, "the amount must be a number"),
                             ("require_counters", 50, "needs an object of counter amounts"),
                             ("give_item", {"id": "rope", "count": 0}, "count must be a whole number"),
                             ("take_item", [""], "an item needs an id"),
                             ("require_items", 7, "an item needs an id")):
        with pytest.raises(ops.OpError, match=f"^{key}: .*{reason}"):
            ops.set_choice(scene, grave, line, 0, **{key: bad})

    cleared = scene
    for key, empty in (("require_counters", {}), ("give_item", None), ("take_item", ""), ("require_items", [])):
        cleared = ops.set_choice(cleared, grave, line, 0, **{key: empty})
        assert key not in ops.conversation(ops.find_entity(cleared, grave))["nodes"][line]["choices"][0]
    assert ops.conversation(ops.find_entity(cleared, grave))["nodes"][line]["choices"][0] == {"text": "Pay"}
    kept = ops.set_choice(scene, grave, line, 0, text="Pay up")  # unnamed keys are left alone
    assert ops.conversation(ops.find_entity(kept, grave))["nodes"][line]["choices"][0]["take_item"] == [
        {"id": "coin", "count": 2}]

def test_a_separate_line_follows_nothing() -> None:
    """Hollowmere: + Line silently ran the last line on into a new one meant for later (Milestone 11)."""
    scene, grave = _with_grave()
    scene, a = ops.add_line(scene, grave, text="The gate is open.")
    scene, later = ops.add_line(scene, grave, text="Thank you!", link=False)
    talk = ops.conversation(ops.find_entity(scene, grave))
    assert "next" not in talk["nodes"][a] and later in talk["nodes"]
    scene, b = ops.add_line(scene, grave, text="And another thing.")  # a next line still follows on
    assert ops.conversation(ops.find_entity(scene, grave))["nodes"][later]["next"] == b


def test_removing_a_line_splices_its_flow_and_forgets_rules_that_used_it() -> None:
    scene, grave = _with_grave()
    scene, a = ops.add_line(scene, grave, text="A")
    scene, b = ops.add_line(scene, grave, text="B")
    scene, c = ops.add_line(scene, grave, text="C")
    scene = ops.set_start_rules(scene, grave, [{"node": b, "require_flags": ["x"]}])
    scene = ops.remove_line(scene, grave, b)
    talk = ops.conversation(ops.find_entity(scene, grave))
    assert talk["nodes"][a]["next"] == c and talk["starts"] == []
    with pytest.raises(ops.OpError, match="no line"):
        ops.set_line(scene, grave, a, next_line="nowhere")
    with pytest.raises(ops.OpError, match="flag name"):
        ops.set_conversation(scene, grave, require_flags="has shovel")


def test_old_one_list_dialogue_becomes_a_chain_of_lines() -> None:
    scene, grave = _with_grave()
    scene = ops.add_behaviour(scene, grave, "Dialogue")
    entity = ops.find_entity(scene, grave)
    entity["behaviour_config"]["Dialogue"] = {"dialogue_lines": ["Hello.", "Goodbye."]}
    scene, extra = ops.add_line(scene, grave, text="One more thing.")
    talk = ops.conversation(ops.find_entity(scene, grave))
    texts = [node["text"] for node in talk["nodes"].values()]
    assert texts == ["Hello.", "Goodbye.", "One more thing."]


def test_show_when_and_picture_rules_map_onto_existing_behaviours_and_clear_away() -> None:
    scene, grave = _with_grave()
    scene = ops.set_show_when(scene, grave, "", "grave_open")
    assert ops.show_when(ops.find_entity(scene, grave)) == ([], ["grave_open"])
    scene = ops.set_picture_rules(scene, grave, [{"sprite": "assets/sprites/open.png", "require_flags": "grave_open"}])
    assert ops.picture_rules(ops.find_entity(scene, grave))[0]["require_flags"] == ["grave_open"]
    scene = ops.set_show_when(scene, grave, [], [])
    scene = ops.set_picture_rules(scene, grave, [])
    assert ops.entity_behaviours(ops.find_entity(scene, grave)) == []


def test_a_trigger_zone_starts_its_conversation_and_sets_flags_through_existing_behaviours() -> None:
    scene, zone = ops.place_blank(_scene(), "start", "Gate", 300, 300)
    with pytest.raises(ops.OpError, match="conversation first"):
        ops.set_trigger_zone(scene, zone, width=96, height=64, start_conversation=True)
    scene, _ = ops.add_line(scene, zone, text="A cold wind.")
    scene = ops.set_trigger_zone(scene, zone, width=96, height=64, start_conversation=True, set_flags="entered")
    entity = ops.find_entity(scene, zone)
    event = ops.zone_event(zone)
    assert entity["behaviour_config"]["TriggerVolume"]["on_enter_event"] == event
    assert entity["behaviour_config"]["TriggerVolume"]["target_tags"] == ["player"]
    assert entity["behaviour_config"]["Dialogue"]["start_event"] == event
    assert entity["behaviour_config"]["SetGameStateOnEvent"]["set_flags"] == {"entered": True}
    assert ops.trigger_zone(entity) == {"width": 96.0, "height": 64.0, "once": True, "set_flags": ["entered"],
                                        "start_conversation": True}
    scene = ops.remove_trigger_zone(scene, zone)
    entity = ops.find_entity(scene, zone)
    assert ops.trigger_zone(entity) is None and "start_event" not in entity["behaviour_config"]["Dialogue"]
    assert ops.entity_behaviours(entity) == ["Dialogue"]


def test_flag_uses_lists_every_flag_with_where_it_is_set_or_checked() -> None:
    scene, grave = _with_grave()
    scene, line = ops.add_line(scene, grave, text="Dig?")
    scene = ops.add_choice(scene, grave, line, "Dig")
    scene = ops.set_choice(scene, grave, line, 0, require_flags="has_shovel", set_flags="grave_open")
    scene = ops.set_show_when(scene, grave, "", "grave_open")
    uses = ops.flag_uses({"start": ("Cemetery", scene)})
    assert list(uses) == ["grave_open", "has_shovel"]
    assert uses["grave_open"] == ["Cemetery: Grave sets it", "Cemetery: Grave checks it"]
    assert ops.counter_steps("graves, gold+5, lives-1") == {"graves": 1.0, "gold": 5.0, "lives": -1.0}


def test_a_new_clip_guesses_frames_from_the_sheet_never_the_whole_picture() -> None:
    from engine.studio_inspector import _guess_frame  # noqa: PLC0415

    assert _guess_frame((256, 128)) == (64, 64)  # the starter sheet: 4 across, square frames
    assert _guess_frame((96, 192)) == (32, 32)  # 3 across: a 3x4 character sheet with square frames
    assert _guess_frame((384, 512)) == (128, 128)
    assert _guess_frame(None) == (32, 32)


def test_arrival_spots_and_doors_only_get_the_tabs_that_mean_something() -> None:
    """Hollowmere: an "Arrival from ..." marker opened Picture, Animation and Dialogue tabs (Milestone 11)."""
    from engine.studio_inspector import TABS, _tabs_for  # noqa: PLC0415

    assert _tabs_for({"tag": "spawn_point"}) == ()
    assert [key for key, _title in _tabs_for({"tag": "door"})] == ["look", "conditions", "behaviours"]
    assert _tabs_for({"tag": "npc"}) == TABS


def test_shadow_settings_store_only_what_differs_from_the_defaults() -> None:
    """Milestone 12.1: an object's two shadows. Players and NPCs cast from lamps unless told not to."""
    scene = {"entities": [{"id": "p", "name": "Hero", "tag": "player", "x": 1, "y": 1},
                          {"id": "d", "name": "Sign", "tag": "sign", "x": 5, "y": 5}]}
    assert ops.casts_shadow(scene["entities"][0]) and not ops.casts_shadow(scene["entities"][1])
    scene = ops.set_shadows(scene, "p", strength=0.5, height=60)
    assert scene["entities"][0]["cast_shadow"] == {"height": 60.0, "strength": 0.5}
    scene = ops.set_shadows(scene, "p", strength=0.85, height=None)  # back to the defaults: nothing stored
    assert "cast_shadow" not in scene["entities"][0]
    scene = ops.set_shadows(scene, "p", cast=False, ground=False)
    assert scene["entities"][0]["shadow_enabled"] is False and not ops.casts_shadow(scene["entities"][0])
    scene = ops.set_shadows(scene, "d", cast=True)
    assert ops.casts_shadow(scene["entities"][1])
    with pytest.raises(ops.OpError, match="strength"):
        ops.set_shadows(scene, "p", strength=5)


@pytest.mark.parametrize("tag", ["door", "npc"])
def test_in_an_hd2d_room_everything_casts_the_suns_shadow_until_it_is_told_not_to(tag: str) -> None:
    """#375: off is stored for a door too (a 2D room, where that is its default, stores nothing), on is no key again."""
    scene = {"settings": {"hd2d": {}}, "entities": [{"id": "d", "name": "Door", "tag": tag, "x": 5, "y": 5}]}
    before = scene["entities"][0]
    assert ops.casts_shadow(before, scene)
    off = ops.set_shadows(scene, "d", cast=False)
    assert off["entities"][0]["cast_shadow"] == {"enabled": False} and not ops.casts_shadow(off["entities"][0], off)
    assert ops.set_shadows(off, "d", ground=False)["entities"][0]["cast_shadow"] == {"enabled": False}, "kept by other edits"
    assert ops.set_shadows(off, "d", cast=True)["entities"][0] == before
    flat = {**scene, "settings": {}}
    assert ("cast_shadow" in ops.set_shadows(flat, "d", cast=False)["entities"][0]) is (tag == "npc")


# #650 (S1 5.5): each kills its named mutant in docs/s1/evidence/mutation_probe.py.

def test_removing_an_object_that_is_not_there_is_refused() -> None:
    """Mutant O1: an MCP/AI remove of a wrong id must fail, not report success with nothing removed."""
    scene, grave = _with_grave()
    with pytest.raises(ops.OpError, match="no object with id 'grave_typo'"):
        ops.remove_entity(scene, "grave_typo")
    assert [e["id"] for e in ops.entities(ops.remove_entity(scene, grave))] == ["start_player"]


def test_unticking_solid_makes_the_object_passable_again() -> None:
    """Mutant O3: Studio's "solid" box unticked takes the field away (absent = passable)."""
    scene, grave = _with_grave()
    scene = ops.set_solid(ops.set_solid(scene, grave, True), grave, False)
    assert "solid" not in ops.find_entity(scene, grave)


def test_unticking_only_once_stores_false() -> None:
    """Mutant O4: the conversation's "Only once" toggle turned off again is off in the data the runtime reads."""
    scene, grave = _with_grave()
    scene, _line = ops.add_line(scene, grave, text="Rest here.")
    scene = ops.set_conversation(ops.set_conversation(scene, grave, once=True), grave, once=False)
    assert ops.conversation(ops.find_entity(scene, grave))["once"] is False
    assert ops.find_entity(scene, grave)["behaviour_config"]["Dialogue"]["once"] is False
