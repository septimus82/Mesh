"""Renaming an object: the name shown changes; the name the game finds it by stays when anything uses it (9a), through the
authoring entry every tool, the CLI and Studio's name box share."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from engine import authoring_session, project_name_uses
from engine.entity_naming import game_name, shown_name, shown_of
from engine.project_scaffold import create_project

pytestmark = pytest.mark.integration
ROOM = "packs/core_regions/scenes/start.json"
PLACE = [{"op": "place_prefab", "prefab": "person", "x": 320, "y": 224}]


@pytest.fixture
def root(tmp_path: Path) -> Path:
    path = tmp_path / "game"
    create_project(path, "Game", template_id="blank")
    return path


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file() and ".mesh" not in p.parts}


def _placed(root: Path) -> tuple[str, str]:
    """A person placed and saved; its id and its name."""
    known = {e["id"] for e in json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"]}
    done = authoring_session.apply(root, PLACE)
    assert done["ok"], done
    entity = next(e for e in json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"] if e["id"] not in known)
    return str(entity["id"]), str(entity["name"])


def _entity(root: Path, entity_id: str) -> dict[str, Any]:
    return next(e for e in json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"] if e["id"] == entity_id)


def _rename(root: Path, entity_id: str, name: str, **kw: Any) -> dict[str, Any]:
    return authoring_session.apply(root, [{"op": "rename_entity", "entity_id": entity_id, "name": name}], **kw)


def test_nobody_uses_the_name_so_both_change_as_before(root: Path) -> None:
    pid, _ = _placed(root)
    done = _rename(root, pid, "Mira")
    assert done["ok"] and not done.get("warnings"), done
    assert "mesh_name" not in _entity(root, pid) and _entity(root, pid)["name"] == "Mira"


def test_a_quest_that_names_it_keeps_it_found_and_it_is_said(root: Path) -> None:
    pid, old = _placed(root)
    made = authoring_session.apply(root, [
        {"op": "add_quest", "title": "Wolf Hunt", "steps": ["Hunt"], "start": "game"},
        {"op": "set_step_done", "quest": "wolf_hunt", "step": "Hunt", "defeated": old}])
    assert made["ok"], made
    done = _rename(root, pid, "Mira")
    assert done["ok"], done
    assert (_entity(root, pid)["name"], _entity(root, pid)["mesh_name"]) == ("Mira", old)
    said = " ".join(done["warnings"])
    assert "Players see 'Mira'" in said and "Wolf Hunt" in said and f"finding it as '{old}'" in said, said


def test_a_python_file_that_names_it_counts_but_a_word_in_a_comment_does_not(root: Path) -> None:
    pid, old = _placed(root)
    (root / "main.py").write_text(f"# {old} is somebody\nx = 1\n", encoding="utf-8")
    assert "mesh_name" not in _entity(root, pid) and _rename(root, pid, "Mira")["ok"] and "mesh_name" not in _entity(root, pid)
    pid2, _ = _placed(root)
    (root / "main.py").write_text(f"window.find({json.dumps(_entity(root, pid2)['name'])})\n", encoding="utf-8")
    done = _rename(root, pid2, "Vera")
    assert "main.py" in " ".join(done["warnings"]) and "mesh_name" in _entity(root, pid2)


def test_a_file_that_cannot_be_read_pins_on_the_safe_side_and_says_why(root: Path) -> None:
    pid, old = _placed(root)
    (root / "packs" / "extra.json").write_text("{not json " + old, encoding="utf-8")
    done = _rename(root, pid, "Mira")
    assert _entity(root, pid)["mesh_name"] == old and "extra.json could not be read" in " ".join(done["warnings"]).lower(), done


def test_shown_words_and_the_objects_own_names_are_not_uses_and_the_rest_is_read_as_the_game_reads_it() -> None:
    wolf = frozenset({"wolf"})
    own = {"entities": [{"name": "Wolf", "mesh_name": "Wolf",
                         "behaviour_config": {"Dialogue": {"dialogue": {"speaker": "Wolf"}}}}]}
    assert not project_name_uses.found_in(own, wolf)
    assert not project_name_uses.found_in({"quests": {"q": {"title": "Wolf", "text": "Wolf"}}}, wolf)
    assert project_name_uses.found_in({"quests": {"q": {"steps": [{"done": {"payload": {"name": "Wolf"}}}]}}}, wolf)
    assert project_name_uses.found_in({"entities": [{"name": "Bear", "behaviour_config": {"Follow": {"follow_target": "Wolf"}}}]}, wolf)
    assert project_name_uses.found_in({"spawn": " WOLF "}, wolf)  # (spaces and capitals don't tell apart)
    assert project_name_uses.found_in({"portraits": {"Wolf": 1}}, wolf) and project_name_uses.found_in({"who": "Bear, Wolf"}, wolf)


def test_renaming_again_keeps_it_pinned_and_the_old_name_again_drops_it(root: Path) -> None:
    pid, old = _placed(root)
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    assert _rename(root, pid, "Mira")["ok"]
    assert _rename(root, pid, "Lena")["ok"] and _entity(root, pid)["mesh_name"] == old
    assert _rename(root, pid, old)["ok"] and "mesh_name" not in _entity(root, pid)


def test_renaming_into_a_name_that_something_uses_changes_both_names_and_says_it_counts_this_one(root: Path) -> None:
    """As before this work: three people all called "Wolf" are wolves to a quest ("defeat any wolf" works)."""
    pid, _ = _placed(root)
    second, _ = _placed(root)
    made = authoring_session.apply(root, [
        {"op": "add_quest", "title": "Wolf Hunt", "steps": ["Hunt"], "start": "game"},
        {"op": "set_step_done", "quest": "wolf_hunt", "step": "Hunt", "defeated": "Wolf"}])
    assert made["ok"], made
    done = _rename(root, second, "Wolf")
    assert done["ok"] and "mesh_name" not in _entity(root, second), done
    assert "Quest 'Wolf Hunt' now counts this one too." in " ".join(done["warnings"]) and "still mean" not in " ".join(done["warnings"])
    assert pid != second


def test_renaming_into_the_name_of_another_object_changes_both_names(root: Path) -> None:
    pid, old = _placed(root)
    second, _ = _placed(root)
    done = _rename(root, second, old)  # (the first is called so)
    assert done["ok"] and "mesh_name" not in _entity(root, second) and not done.get("warnings"), done


def test_two_renamed_twins_can_each_have_their_own_name_back(root: Path) -> None:
    room = json.loads((root / ROOM).read_text(encoding="utf-8"))
    room["entities"] += [{"id": "w1", "name": "Wolf", "x": 100.0, "y": 100.0}, {"id": "w2", "name": "Wolf", "x": 200.0, "y": 100.0}]
    (root / ROOM).write_text(json.dumps(room), encoding="utf-8")
    (root / "main.py").write_text("find('Wolf')\n", encoding="utf-8")
    assert _rename(root, "w1", "Bear")["ok"] and _rename(root, "w2", "Fox")["ok"]
    assert _entity(root, "w1")["mesh_name"] == _entity(root, "w2")["mesh_name"] == "Wolf"
    assert _rename(root, "w1", "Wolf")["ok"] and _rename(root, "w2", "Wolf")["ok"]
    assert "mesh_name" not in _entity(root, "w1") and "mesh_name" not in _entity(root, "w2")


def test_a_copy_of_a_renamed_one_is_found_by_its_own_name(root: Path) -> None:
    from engine import project_ops as ops

    pid, old = _placed(root)
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    assert _rename(root, pid, "Bear")["ok"]
    scene = json.loads((root / ROOM).read_text(encoding="utf-8"))
    pasted, new_id = ops.paste_entity(scene, "start", _entity(root, pid), 50, 50)
    copy = ops.find_entity(pasted, new_id)
    assert "mesh_name" not in copy and copy["name"] == "Bear 2"


def test_who_has_to_be_defeated_writes_the_games_name_and_shows_the_visible_one(root: Path) -> None:
    pid, old = _placed(root)
    assert authoring_session.apply(root, [{"op": "add_behaviour", "entity_id": pid, "behaviour": "Health"}])["ok"]
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    assert _rename(root, pid, "Beast")["ok"]
    from engine.studio_project import Project

    project = Project.open(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    assert project is not None
    assert list(project.can_be_defeated()) == [old] and project.shown_as() == {old: "Beast"}
    made = authoring_session.apply(root, [
        {"op": "add_quest", "title": "Hunt", "steps": ["Hunt"], "start": "game"},
        {"op": "set_step_done", "quest": "hunt", "step": "Hunt", "defeated": "Beast"}])  # (what the AI read as his name)
    assert made["ok"], made
    assert '"name": "%s"' % old in (root / "assets/data/quests.json").read_text(encoding="utf-8")
    assert f"Written as '{old}'" in " ".join(made["warnings"])


def test_the_arrival_spot_is_found_by_the_games_name_online_too(root: Path) -> None:
    from mesh_net.world import room_defs

    room = json.loads((root / ROOM).read_text(encoding="utf-8"))
    room["entities"][0]["components"] = {"collider": {"kind": "box", "w": 16, "h": 16}}
    room["entities"].append({"id": "gate", "name": "Gate", "mesh_name": "West Gate", "tag": "spawn_point", "x": 64.0, "y": 64.0})
    (root / ROOM).write_text(json.dumps(room), encoding="utf-8")
    start, defs = room_defs(root)
    assert "west gate" in defs[start].arrivals and "gate" not in defs[start].arrivals


def test_python_is_read_generously(root: Path) -> None:
    pid, old = _placed(root)
    (root / "main.py").write_text('kind = "wolf"\nname = f"Gre{kind}"  # "Person" stays off\nwho = "the person here"\n', encoding="utf-8")
    done = _rename(root, pid, "Mira")  # ("person" stands in a quoted string, in any case)
    assert "mesh_name" in _entity(root, pid) and "main.py" in " ".join(done["warnings"])


def test_a_pinned_name_can_go_back_even_if_another_is_found_by_it(root: Path) -> None:
    test_two_renamed_twins_can_each_have_their_own_name_back(root)


def test_a_new_object_placed_by_a_pinned_name_gets_a_suffix(root: Path) -> None:
    pid, old = _placed(root)
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    _rename(root, pid, "Mira")
    second, name = _placed(root)
    assert name != old and name.startswith(old)


def test_the_scan_is_one_pass_over_the_files(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pid, _ = _placed(root)
    seen: list[str] = []
    real = project_name_uses.in_files
    monkeypatch.setattr(project_name_uses, "in_files", lambda *a, **k: (seen.append("pass"), real(*a, **k))[1])
    assert _rename(root, pid, "Mira", dry_run=True)["ok"]
    assert seen == ["pass"]  # (a dry run is one pass; writing it does one more on the real project, Studio's box one)


def test_the_shown_name_is_the_name_unless_a_pin_says_otherwise() -> None:
    assert (game_name({"mesh_name": "Wolf", "name": "Bear"}), shown_name({"mesh_name": "Wolf", "name": "Bear"})) == ("Wolf", "Bear")
    assert game_name({"name": "Bear"}) == shown_name({"name": "Bear"}) == "Bear"
    assert game_name({"prefab_id": "bear"}) == shown_name({"prefab_id": "bear"}) == "bear"
    sprite = SimpleNamespace(mesh_name="Wolf", mesh_shown_name="Bear")
    assert shown_of(sprite) == "Bear" and shown_of(SimpleNamespace(mesh_name="Wolf")) == "Wolf" and shown_of(object(), "Door") == "Door"


def test_every_sample_object_without_a_pin_shows_what_it_is_found_by() -> None:
    """Over every room of the repo and its packs: the same name both ways, but for the objects that carry two different
    ones (their shown name is the readable one)."""
    repo = Path(__file__).resolve().parents[1]
    two = 0
    for path in sorted([*repo.glob("packs/*/scenes/*.json"), *repo.glob("scenes/*.json")]):
        try:
            room = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for entity in room.get("entities", []) if isinstance(room, dict) else ():
            if not isinstance(entity, dict):
                continue
            if entity.get("mesh_name") and entity.get("name") and entity["mesh_name"] != entity["name"]:
                two += 1
                assert shown_name(entity) == entity["name"] and game_name(entity) == entity["mesh_name"]
            else:
                assert shown_name(entity) == game_name(entity), (path.name, entity.get("id"))
    assert two > 0


def test_studios_name_box_asks_the_same_question(root: Path) -> None:
    """Studio's box gives ``ops.rename_entity`` what ``Project.rename_users`` finds, and says it (``notices``)."""
    from engine import project_ops as ops
    from engine.studio_project import Project

    pid, old = _placed(root)
    project = Project.open(root, json.loads((root / "config.json").read_text(encoding="utf-8")).get("world_file"))
    assert project is not None
    room = project.scenes[project.current] if project.current in project.scenes else project._room(project.start_key())
    assert project.rename_users(room, pid, "Mira") == [] and not project.take_notices()
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    used = project.rename_users(room, pid, "Mira")
    assert used == ["main.py"] and "main.py goes on finding it as" in " ".join(project.take_notices())
    assert ops.find_entity(ops.rename_entity(room, pid, "Mira", used), pid)["mesh_name"] == old
    assert "mesh_name" not in ops.find_entity(ops.rename_entity(room, pid, "Mira", []), pid)


def test_an_object_tied_to_a_template_without_a_name_of_its_own_is_found_by_the_templates_name(root: Path) -> None:
    """Its game's name comes through the template; a quest that names it keeps it found after a rename."""
    prefabs = root / "assets" / "prefabs.json"
    entries = json.loads(prefabs.read_text(encoding="utf-8"))
    entries.append({"id": "wolf", "display_name": "Wolf", "tags": [], "entity": {"name": "Wolf", "sprite": "assets/placeholder.png"}})
    prefabs.write_text(json.dumps(entries), encoding="utf-8")
    room = json.loads((root / ROOM).read_text(encoding="utf-8"))
    room["entities"].append({"id": "w1", "prefab_id": "wolf", "x": 200.0, "y": 200.0})
    (root / ROOM).write_text(json.dumps(room), encoding="utf-8")
    (root / "main.py").write_text("find('Wolf')\n", encoding="utf-8")
    done = _rename(root, "w1", "Grey Wolf")
    assert done["ok"], done
    assert (_entity(root, "w1")["name"], _entity(root, "w1")["mesh_name"]) == ("Grey Wolf", "Wolf")
    assert "main.py goes on finding it as 'Wolf'" in " ".join(done["warnings"])


def test_studios_name_box_keeps_what_is_used_and_says_so(root: Path) -> None:
    """Studio's own ``_rename`` (the name box), with a host that applies the edit as Studio does."""
    from types import SimpleNamespace

    from engine import studio_inspector
    from engine.studio_project import Project

    pid, old = _placed(root)
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    project = Project.open(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    assert project is not None
    said: list[str] = []

    def edit(change: Any, ok: str = "") -> bool:
        project.edit_scene(change)
        return True

    host = SimpleNamespace(project=project, _edit=edit, _say=lambda text, ok=True: said.append(text))
    cast(Any, studio_inspector.InspectorMixin)._rename(host, pid, "Mira")
    entity = next(e for e in project.scene()["entities"] if e["id"] == pid)
    assert (entity["name"], entity["mesh_name"]) == ("Mira", old)
    assert said and "Players see 'Mira'" in said[0] and "main.py" in said[0]


def test_a_use_in_a_content_folder_outside_the_project_counts(root: Path, tmp_path: Path) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    config["content_roots"] = [str(shared)]
    (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
    pid, old = _placed(root)
    (shared / "quests.json").write_text(json.dumps({"hunt": {"who": old}}), encoding="utf-8")
    done = _rename(root, pid, "Mira")
    assert _entity(root, pid)["mesh_name"] == old and "shared/quests.json" in " ".join(done["warnings"]), done


def test_cut_and_paste_keeps_the_kept_name_but_a_copy_drops_it(root: Path) -> None:
    """Through the AI's operation and Studio's Ctrl+V: only the room pasted into is asked."""
    from types import SimpleNamespace

    from engine import project_ops as ops
    from engine.studio import Studio
    from engine.studio_project import Project

    pid, old = _placed(root)
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    assert _rename(root, pid, "Bear")["ok"]
    done = authoring_session.apply(root, [{"op": "paste_entity", "entity": pid, "x": 90, "y": 90}])  # (the original is here)
    assert done["ok"], done
    assert all("mesh_name" not in e for e in json.loads((root / ROOM).read_text(encoding="utf-8"))["entities"] if e.get("name") == "Bear 2")
    project = Project.open(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    assert project is not None
    clip = ops.find_entity(project.scene(), pid)
    project.edit_scene(lambda s: ops.remove_entity(s, pid))  # (cut ...)
    said: list[str] = []
    host = SimpleNamespace(clipboard=clip, project=project, _say=lambda text, ok=True: said.append(text),
                           _edit=lambda change, ok="": (project.edit_scene(change), True)[1], select=lambda _id: None)
    cast(Any, Studio).paste_at(host, (50, 50))  # (... and paste: nobody in this room has the kept name)
    moved = next(e for e in project.scene()["entities"] if e.get("name") == "Bear")
    assert moved["mesh_name"] == old
    project.edit_scene(lambda s: ops.paste_entity(s, project.current, moved, 70, 70)[0])  # (a copy while he is here)
    assert sum(1 for e in project.scene()["entities"] if e.get("mesh_name") == old) == 1


def test_a_player_is_pinned_like_anybody_when_python_names_it(root: Path) -> None:
    room = json.loads((root / ROOM).read_text(encoding="utf-8"))
    pid = room["entities"][0]["id"]
    (root / "main.py").write_text("find_sprite_by_name('Player')\n", encoding="utf-8")
    done = _rename(root, pid, "Hero")
    assert done["ok"] and "main.py" in " ".join(done["warnings"]), done


def test_no_false_sentences_only_real_uses_are_named(root: Path) -> None:
    pid, old = _placed(root)
    assert _rename(root, pid, old.lower())["ok"] is True  # (only the capitals change)
    done = _rename(root, pid, "Moor")  # (a word that is a room's key, a behaviour's name or an item's own name)
    assert not done.get("warnings"), done
    (root / "main.py").write_text("x = 'Main is near'\n", encoding="utf-8")
    assert not _rename(root, pid, "Main").get("warnings")  # (a word in main.py is no use of a NEW name)


def test_a_box_that_names_somebody_writes_the_games_name(root: Path) -> None:
    pid, old = _placed(root)
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    assert _rename(root, pid, "Beast")["ok"]
    second, _ = _placed(root)
    done = authoring_session.apply(root, [{"op": "add_behaviour", "entity_id": second, "behaviour": "FollowTarget"},
                                          {"op": "set_behaviour_param", "entity_id": second, "behaviour": "FollowTarget",
                                           "param": "follow_target", "value": "Beast"}])
    assert done["ok"], done
    assert _entity(root, second)["behaviour_config"]["FollowTarget"]["follow_target"] == old
    assert f"Written as '{old}'" in " ".join(done["warnings"])
    same = authoring_session.apply(root, [{"op": "set_behaviour_param", "entity_id": second, "behaviour": "FollowTarget",
                                           "param": "follow_target", "value": "nobody here"}])
    assert same["ok"] and _entity(root, second)["behaviour_config"]["FollowTarget"]["follow_target"] == "nobody here"


def test_studios_setting_box_writes_the_games_name_and_says_so(root: Path) -> None:
    from types import SimpleNamespace

    from engine import project_ops as ops
    from engine import studio_inspector
    from engine.studio_project import Project

    pid, old = _placed(root)
    (root / "main.py").write_text(f"find('{old}')\n", encoding="utf-8")
    assert _rename(root, pid, "Beast")["ok"]
    second, _ = _placed(root)
    project = Project.open(root, json.loads((root / "config.json").read_text(encoding="utf-8"))["world_file"])
    assert project is not None
    project.edit_scene(lambda s: ops.add_behaviour(s, second, "FollowTarget"))
    said: list[str] = []

    def edit(change: Any, ok: str = "") -> bool:
        project.edit_scene(change)
        return True

    host = SimpleNamespace(project=project, _edit=edit, _say=lambda text, ok=True: said.append(text))
    cast(Any, studio_inspector.InspectorMixin)._set_typed(host, second, "FollowTarget", "follow_target", "Beast")
    config = next(e for e in project.scene()["entities"] if e["id"] == second)["behaviour_config"]["FollowTarget"]
    assert config["follow_target"] == old and said and f"Written as '{old}'" in said[0]


def test_only_a_defeat_or_a_setting_that_names_somebody_is_said_to_count_the_new_name(root: Path) -> None:
    pid, _ = _placed(root)
    (root / "main.py").write_text("x = 'Gem'\n", encoding="utf-8")  # (a file's name starts with its own letter, never a capital)
    assert authoring_session.apply(root, [{"op": "add_quest", "title": "Find the gem", "steps": ["Find"], "start": "game"}])["ok"]
    done = _rename(root, pid, "Gem")  # (a quest's step or an item that is called so is not somebody)
    assert not done.get("warnings"), done
    (root / "main.py").unlink()
    (root / "assets" / "tilesets").mkdir(parents=True, exist_ok=True)
    (root / "assets" / "tilesets" / "t.json").write_text(json.dumps({"tiles": ["Tree"]}), encoding="utf-8")
    again = _rename(root, pid, "Tree")  # (tilesets are not searched)
    assert not again.get("warnings"), again
    made = authoring_session.apply(root, [{"op": "set_step_done", "quest": "find_the_gem", "step": "Find", "defeated": "Oak"}])
    assert made["ok"], made
    third = _rename(root, pid, "Oak")
    assert "Quest 'Find the gem' now counts this one too." in " ".join(third["warnings"])
