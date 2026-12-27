"""T3g-2: the replay tools play the shipped game (a hidden GameWindow), not a second runtime of their own.

The episode and campaign replays used to run a mock window with a gameplay event bus and a quest engine the game
never uses: a replay could pass while the game did something else, and a content gap the mock filled in (a dialogue
script, an enemy-dead event only the harness sent) never showed. Here the replays' events are the ones on the game's
own bus, in the order it sent them.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import engine.optional_arcade as optional_arcade

pytestmark = [pytest.mark.integration,
              pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                                 reason="opens real hidden windows: the gpu lane runs this on MESH_GL_SMOKE=1")]

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _in_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(REPO)


def test_a_campaign_replay_gets_its_enemy_dead_event_from_the_game_not_from_the_harness() -> None:
    from tooling.campaign_replay import load_campaign_script_from_path, run_campaign_replay

    script = load_campaign_script_from_path(REPO / "tests/fixtures/campaign_scripts/mini_campaign_01.json")
    assert not any(step.get("event_type") == "cv_enemy_dead" for scene in script["scenes"] for step in scene["steps"])
    result = run_campaign_replay(script)
    kinds = result.event_types
    assert kinds.count("scene_loaded") == 3, kinds  # (the game loaded its three rooms)
    died = kinds.index("died")
    assert kinds.index("cv_enemy_dead", died) > died  # (the sentry's death, then the room's own controller's event)
    assert kinds.count("cv_enemy_dead") == 1
    assert result.checkpoints["after_combat"]["flags"]["cv.enemy_dead"] is True
    assert result.final_flags["campaign.combat_complete"] is True


def test_an_episode_replays_events_are_the_games_bus_in_the_order_it_sent_them(tmp_path: Path) -> None:
    from mesh_cli.episode import RuntimeSpec, _run_replay_once

    spec = RuntimeSpec(
        repo_root=REPO, scene_path=REPO / "scenes/episode_06_ep06.json", scene_rel="scenes/episode_06_ep06.json",
        script_path=REPO / "replays/ep06.json", script_rel="replays/ep06.json", out_dir=tmp_path, out_dir_rel=".",
        seed=123, episode_prefix="ep06", quest_id="episode_06_ep06", intro_cutscene_id="ep06_intro",
        outro_cutscene_id="ep06_outro",
    )
    import json

    run = _run_replay_once(spec, json.loads((REPO / "replays/ep06.json").read_text(encoding="utf-8")))
    assert run.ok, run.error
    kinds = [e["event_type"] for e in run.events]
    assert [e["sequence"] for e in run.events] == list(range(len(kinds)))
    # the intro cutscene ran in the game's CutsceneController and handed over to the mentor's dialogue
    assert kinds.index("ep06_intro_done") < kinds.index("dialogue_started")
    # a record names its emitter inside the payload
    started = next(e for e in run.events if e["event_type"] == "dialogue_started")
    assert started["payload"]["source_behaviour"] == "DialogueRunner"
    # nothing machine-specific is recorded
    assert str(REPO).replace("\\", "/") not in json.dumps(run.events)


def test_a_replay_window_leaves_the_process_environment_as_it_found_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI run 50452853636: a replay's hidden window marked the whole process as automated (MESH_AUTOMATION) and the
    release bundle's next step, the debug export, then refused to write the checkout's settings. Each replay window
    hands back the marker and the per-user folders it set."""
    from tooling.replay_window import close_replay_window, open_replay_window

    names = ("MESH_AUTOMATION", "MESH_RUNTIME_SETTINGS_PATH", "MESH_USER_DIR", "MESH_PROJECTS_DIR", "MESH_PROJECTS_PATH",
             "MESH_USER_DATA_HOME", "MESH_SAVE_DIR")
    for name in names:
        monkeypatch.delenv(name, raising=False)
    window = open_replay_window()
    try:
        assert os.environ.get("MESH_AUTOMATION") == "1" and os.environ.get("MESH_USER_DIR")  # (while it is open)
    finally:
        close_replay_window(window)
    assert [name for name in names if name in os.environ] == []


def _intro_window():  # noqa: ANN202
    from tooling.replay_window import EventTap, SaveSlots, open_replay_window

    window = open_replay_window()
    tap = EventTap(window, root=REPO)
    slots = SaveSlots(window)
    window.load_scene("scenes/episode_06_ep06.json")
    window.on_update(0.0)
    return window, tap, slots


def test_a_save_taken_during_the_intro_cutscene_does_not_lose_the_intro_when_it_is_loaded() -> None:
    """P1-1 (review of #944): F5 while the ep06 intro cutscene plays, F9 after it ended. The cutscene was not part of
    the save but the play-once flag was, so the mentor's dialogue never started and the quest stuck at step 0."""
    from tooling.replay_window import close_replay_window

    window, tap, slots = _intro_window()
    try:
        window.on_update(0.2)
        assert window.cutscene_controller.active is not None  # (mid-cutscene: the wait step has 0.1 s to go)
        assert slots.save("mid_cutscene")
        for _ in range(6):
            window.on_update(0.2)  # (the intro ends, the dialogue opens)
        assert window.cutscene_controller.active is None
        taken = len(tap.events)
        assert slots.load("mid_cutscene")
        for _ in range(6):
            window.on_update(0.2)
        after_load = [event["event_type"] for event in tap.events[taken:]]
        assert "ep06_intro_done" in after_load and "dialogue_started" in after_load, after_load
    finally:
        slots.close()
        close_replay_window(window)


def test_a_save_carries_the_cutscene_only_while_one_plays_and_older_saves_still_load() -> None:
    import json

    from tooling.replay_window import close_replay_window

    window, _tap, slots = _intro_window()
    try:
        window.on_update(0.2)
        assert slots.save("playing")
        for _ in range(4):
            window.on_update(0.2)
        assert slots.save("idle")
        playing = json.loads((slots.dir / "playing.json").read_text(encoding="utf-8"))
        idle = json.loads((slots.dir / "idle.json").read_text(encoding="utf-8"))
        assert playing["saved_cutscene"]["id"] == "ep06_intro" and "saved_cutscene" not in idle
        assert slots.load("idle")  # (a save without the key, as every save made before this was)
        assert window.cutscene_controller.active is None
    finally:
        slots.close()
        close_replay_window(window)


def test_loading_a_slot_takes_the_recorded_events_back_to_where_it_was_saved() -> None:
    """P2-1 (review of #944): the golden is the timeline the player keeps, not the abandoned one plus the retaken one."""
    from engine.event_emit import emit_gameplay_event
    from tooling.replay_window import EventTap, SaveSlots, close_replay_window, open_replay_window

    window = open_replay_window()
    tap = EventTap(window, root=REPO)
    slots = SaveSlots(window, tap)
    try:
        window.load_scene("scenes/episode_06_ep06.json")
        window.on_update(0.0)
        assert slots.save("a")
        kept = [event["event_type"] for event in tap.events]
        emit_gameplay_event(window, "abandoned_timeline", {})
        assert slots.load("a")
        types = [event["event_type"] for event in tap.events]
        assert "abandoned_timeline" not in types and types[: len(kept)] == kept
        assert [event["sequence"] for event in tap.events] == list(range(len(tap.events)))
    finally:
        slots.close()
        close_replay_window(window)


def test_a_save_and_load_keeps_the_state_the_world_clock_gives() -> None:
    """P2-2 (review of #944): ep05's vendor.open flag was true in the old golden and false in the new one. The script's
    hand-sent ep05_vendor_opened contradicts the clock (the vendor is closed at night), and a load makes the schedule
    say what the restored hour says. Saved and loaded at an hour the vendor is open, the flag is what it was."""
    from tooling.replay_window import EventTap, SaveSlots, close_replay_window, open_replay_window

    window = open_replay_window()
    slots = SaveSlots(window, EventTap(window, root=REPO))
    try:
        for hour, expected in ((8.0, True), (14.0, False)):
            window.load_scene("scenes/episode_05_ep05.json")
            window.on_update(0.0)
            window.day_night.set_hour(hour)
            for _ in range(5):
                window.on_update(0.1)
            assert window.get_flag("ep05.vendor.open") is expected
            assert slots.save("hour") and slots.load("hour")
            window.on_update(0.0)
            assert window.get_flag("ep05.vendor.open") is expected, hour
    finally:
        slots.close()
        close_replay_window(window)


def test_a_save_whose_cutscene_values_are_not_numbers_loads_and_plays_the_intro_from_its_start() -> None:
    """r2 P3-A: a hand-edited or corrupt `saved_cutscene` must not fail the load after the save is half-applied."""
    import json

    from tooling.replay_window import close_replay_window

    window, tap, slots = _intro_window()
    try:
        window.on_update(0.2)
        assert slots.save("playing")
        path = slots.dir / "playing.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["saved_cutscene"].update({"step_index": "abc", "step_elapsed": "x"})
        path.write_text(json.dumps(data), encoding="utf-8")
        for _ in range(6):
            window.on_update(0.2)
        taken = len(tap.events)
        assert slots.load("playing") is True  # (the load is reported as it happened: a success, not a half-applied failure)
        assert window.cutscene_controller.active is not None and window.cutscene_controller.step_index == 0
        for _ in range(6):
            window.on_update(0.2)
        assert "dialogue_started" in [event["event_type"] for event in tap.events[taken:]]
    finally:
        slots.close()
        close_replay_window(window)


def test_episode_ones_mentor_speaks_in_the_dialogue_box_and_the_player_answers_with_the_keys() -> None:
    """#751: the intro told the mentor to speak and the talk went on in events only: no box, so no way to answer."""
    from engine.optional_arcade import arcade
    from tooling.replay_window import EventTap, SaveSlots, close_replay_window, open_replay_window

    window = open_replay_window()
    tap = EventTap(window, root=REPO)
    slots = SaveSlots(window)
    box = lambda: window.ui_controller.dialogue_box  # noqa: E731  # (a load builds the UI anew)

    def press(key: int) -> None:
        window.input.press(key)
        window.on_update(0.1)
        window.input.release(key)
        window.on_update(0.1)

    def shown() -> str:
        return str((box().get_current_entry() or {}).get("text"))

    try:
        window.load_scene("scenes/episode_01_intro.json")
        window.on_update(0.0)
        window.emit_signal("ep01_entered")
        for _ in range(8):
            window.on_update(0.1)
        script = window.scene_controller.find_entity("Episode01Mentor").mesh_behaviours_runtime[0].script
        first = script["start"]
        assert shown() == first["text"]
        assert [c["text"] for c in box().get_choices()] == [c["text"] for c in first["choices"]]

        assert slots.save("asked") and slots.load("asked")  # (saved while the question stands: asked again)
        for _ in range(3):
            window.on_update(0.1)
        assert shown() == first["text"]

        window.show_dialogue([{"text": "Hey, you two!"}], owner="somebody else")  # (cut off: waits, then asks again)
        window.on_update(0.1)
        assert shown() == "Hey, you two!"
        window.close_dialogue(owner="somebody else")
        window.on_update(0.1)
        assert shown() == first["text"]

        for _ in range(20):  # (this small window pages the long line: the answers come with its last page, E turns them)
            if box().has_choices():
                break
            press(arcade.key.E)
        assert box().has_choices()
        press(arcade.key.DOWN)
        press(arcade.key.E)
        picked = first["choices"][1]
        chosen = [e["payload"]["choice_text"] for e in tap.events if e["event_type"] == "dialogue_choice"]
        assert chosen == [picked["text"]]
        assert shown() == script[picked["next"]]["text"]  # (the answer to it, though the script has gone on by itself)
        for _ in range(4):
            press(arcade.key.E)
        assert not box().is_active()
        assert [e["event_type"] for e in tap.events].count("dialogue_completed") == 1
        assert window.get_flag("ep01.choice_solo")
    finally:
        slots.close()
        close_replay_window(window)


def test_a_dialogue_runner_that_waits_is_stepped_on_by_the_key_and_one_a_game_draws_itself_opens_no_box() -> None:
    from types import SimpleNamespace

    from engine.behaviours.dialogue_runner import DialogueRunnerBehaviour
    from engine.optional_arcade import arcade
    from tooling.replay_window import close_replay_window, open_replay_window

    window = open_replay_window()
    try:
        window.load_scene("scenes/episode_01_intro.json")
        box = window.ui_controller.dialogue_box
        script = {"start": {"text": "One.", "next": "silent"}, "silent": {"next": "last"}, "last": {"text": "Two."}}
        entity = SimpleNamespace(mesh_id="guide", mesh_name="guide")

        def frame(runner: DialogueRunnerBehaviour, *, press: bool = False) -> str | None:
            if press:
                window.input.press(arcade.key.E)
            window.input.update(0.1)
            runner.late_update(0.1)
            window.input.release(arcade.key.E)
            return (box.get_current_entry() or {}).get("text")

        runner = DialogueRunnerBehaviour(entity, window, script=script, show_box=True)
        assert runner.start()
        assert [frame(runner), frame(runner)] == ["One.", "One."]  # (it waits for the player)
        frame(runner, press=True)
        assert (frame(runner), runner.current_node) == ("Two.", "last")  # (past the one with no words)
        assert frame(runner, press=True) is None and not runner.is_running

        assert runner.start() and frame(runner) == "One."
        runner.on_destroy()  # (its object is gone: so is its box)
        assert not box.is_active()

        silent = DialogueRunnerBehaviour(entity, window, script=script)
        assert silent.start() and frame(silent) is None and silent.current_node == "start"
    finally:
        close_replay_window(window)


def test_a_talk_cut_off_by_another_speaker_opens_again_in_the_game_and_after_a_save_made_while_it_waits(tmp_path: Path) -> None:
    """#801: with the game's own box and signals. A save made while the first talk waits loads as a room just entered: it
    opens by itself."""
    import json
    from types import SimpleNamespace

    from engine.optional_arcade import arcade
    from tooling.replay_window import SaveSlots, close_replay_window, open_replay_window

    def person(name: str, x: float, **talk: object) -> dict[str, object]:
        return {"id": name.lower(), "name": name, "x": x, "y": 100.0, "sprite": "assets/placeholder.png",
                "behaviours": ["Dialogue"], "behaviour_config": {"Dialogue": talk}}

    room = tmp_path / "talk.json"
    room.write_text(json.dumps({"name": "Talk", "entities": [
        person("Elder", 100.0, auto_start=True, dialogue={"start": "ask", "nodes": {
            "ask": {"text": "Will you?", "choices": [{"text": "Yes", "set_flags": {"yes": True}}]}}}),
        person("Guard", 200.0, dialogue_lines=["Halt!", "Move along."])]}), encoding="utf-8")
    window = open_replay_window()
    slots = SaveSlots(window)

    def said() -> object:
        return (window.ui_controller.dialogue_box.get_current_entry() or {}).get("text")

    def press() -> None:
        window.input.press(arcade.key.E)
        window.on_update(0.1)
        window.input.release(arcade.key.E)
        window.on_update(0.1)

    def cut_off() -> None:
        guard = window.scene_controller.find_entity("Guard").mesh_behaviours_runtime[0]
        guard.on_interact(window, SimpleNamespace(mesh_name="Player"))
        window.on_update(0.1)

    try:
        window.load_scene(str(room))
        window.on_update(0.1)
        window.on_update(0.1)
        assert said() == "Will you?"
        cut_off()
        assert said() == "Halt!" and slots.save("waiting")
        press()
        press()
        assert said() == "Will you?" and not window.get_flag("yes")

        assert slots.load("waiting")
        for _ in range(3):
            window.on_update(0.1)
        assert said() == "Will you?" and not window.get_flag("yes")

        cut_off()
        window.scene_controller.find_entity("Elder").remove_from_sprite_lists()  # (defeated while it waits)
        press()
        press()
        assert said() is None
    finally:
        slots.close()
        close_replay_window(window)


def test_a_talk_that_opens_by_itself_waits_for_the_games_shop_and_cutscenes(tmp_path: Path) -> None:
    """With the game's own shop panel and cutscenes: it was drawn over an open shop, and in a cutscene's first pause (the
    cutscene's line then took the box, and the talk was gone)."""
    import json
    from types import SimpleNamespace

    from tooling.replay_window import close_replay_window, open_replay_window

    room = tmp_path / "greeting.json"
    room.write_text(json.dumps({"name": "Greeting", "entities": [
        {"id": "elder", "name": "Elder", "x": 100.0, "y": 100.0, "sprite": "assets/placeholder.png", "behaviours": ["Dialogue"],
         "behaviour_config": {"Dialogue": {"auto_start": True, "dialogue_lines": ["Welcome."]}}}]}), encoding="utf-8")
    window = open_replay_window()

    def after(frames: int) -> object:
        for _ in range(frames):
            window.on_update(0.1)
        return (window.ui_controller.dialogue_box.get_current_entry() or {}).get("text")

    try:
        window.load_scene(str(room))
        window.ui_controller.open_shop(SimpleNamespace(), [])
        assert after(5) is None
        window.ui_controller.close_shop()
        assert after(2) == "Welcome."

        window.load_scene(str(room))
        window.cutscene_controller.register_cutscenes([{"id": "intro", "steps": [
            {"type": "wait", "duration": 0.5}, {"type": "start_dialogue", "text": "A long time ago..."},
            {"type": "wait", "duration": 0.5}]}])
        assert window.cutscene_controller.play_cutscene("intro")
        assert after(3) is None
        assert after(5) == "A long time ago..."
        window.ui_controller.close_dialogue(owner="cutscene")
        assert after(10) == "Welcome." and not window.cutscene_controller.is_running
    finally:
        close_replay_window(window)
