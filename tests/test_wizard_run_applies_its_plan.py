"""``mesh wizard ... --run`` applies the plan it writes, as an AI-safe plan: only the files the plan lists.

It never could: its plans had no ``inputs.meta.touches``, the sandbox looked for its NPCs by a role they don't say, and
auto-wire, asked for the whole world, also "repaired" the one-way doors of rooms the wizard had nothing to do with.
A plan's safety information is in ``inputs.meta``; fix plans used to have it at the top level, and such files still read.
``mesh assist`` can't apply fixes yet, and says so.
"""

from __future__ import annotations

import itertools
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

import mesh_cli
from engine import json_io
from engine.paths import using_content_roots
from engine.tooling import triage_command
from engine.tooling.auto_wire import AutoWireController
from engine.tooling.plan_executor import PlanExecutor
from engine.tooling.plan_types import Action, Plan

pytestmark = pytest.mark.integration  # (filesystem, cwd)

WORLD, HALL, CAVE, QUESTS = "worlds/main.json", "scenes/hall.json", "scenes/cave.json", "assets/data/quests.json"


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A valid project whose hall has a one-way door to the cave, as its maker wants it."""
    path = tmp_path / "game"
    door = {"name": "Slide", "x": 1, "y": 1, "behaviours": ["SceneTransition"],
            "behaviour_config": {"SceneTransition": {"target_scene": CAVE}}}
    for rel, data in {
        "config.json": {"start_scene": HALL, "world_file": WORLD},
        HALL: {"name": "hall", "settings": {}, "layers": [], "entities": [door]},
        CAVE: {"name": "cave", "settings": {}, "layers": [], "entities": []},
        WORLD: {"id": "main", "start_scene": "hall", "scenes": {"hall": {"path": HALL}, "cave": {"path": CAVE}}, "links": []},
        QUESTS: {"quests": []}, "assets/prefabs.json": [], "assets/data/events.json": {"events": []},
        "assets/data/items.json": {"items": []},
    }.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(path)
    with using_content_roots([path]):
        yield path


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and not {".mesh", "artifacts"} & set(p.relative_to(root).parts)}


def _changed(before: dict[str, bytes], after: dict[str, bytes]) -> set[str]:
    return {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}


def _plan(root: Path) -> dict[str, Any]:
    return dict(json.loads((root / "../w.json").read_text(encoding="utf-8")))


def _wizard(*args: str) -> int:
    return int(mesh_cli.main(["wizard", *args, "--plan", "../w.json", "--world", WORLD, "--run"]))


REGION = ["scenes/demo_dungeon.json", "scenes/demo_hub.json", "scenes/demo_interior.json"]
INTO = ["--into-world", WORLD]
WIZARDS: dict[str, tuple[list[str], list[str]]] = {  # (what is asked, the files that change)
    "region": (["new-region", "--name-prefix", "demo", *INTO], [*REGION, WORLD, QUESTS]),
    "region, fast": (["new-region", "--name-prefix", "demo", *INTO, "--profile", "fast"], [*REGION, WORLD, QUESTS]),
    "region, no world": (["new-region", "--name-prefix", "demo"], [*REGION, QUESTS]),
    "ruins": (["new-region", "--name-prefix", "demo", "--template", "ruins", "--with-boss", "--with-puzzle", *INTO],
              ["scenes/demo_dungeon.json", "scenes/demo_hub.json", "scenes/demo_path.json", WORLD, QUESTS]),
    "deep dungeon": (["new-region", "--name-prefix", "demo", "--template", "deep-dungeon", *INTO],
                     ["scenes/demo_depths.json", "scenes/demo_entry.json", WORLD]),
    "region in a new pack": (["new-region", "--name-prefix", "demo", "--pack", "mine", *INTO],
                             [*(f"packs/mine/{name}" for name in REGION), "packs/mine/manifest.json", f"packs/mine/{QUESTS}", WORLD]),
    "questline": (["new-questline", "--name-prefix", "demo", *INTO], ["scenes/demo_scene.json", WORLD, QUESTS]),
    "shrine": (["shrine", "--name", "demo", "--perks", "a,b", *INTO], ["scenes/demo.json", WORLD]),
    "puzzle": (["new-puzzle", "--scene", "cave"], [CAVE]),
}


@pytest.mark.parametrize("wizard", WIZARDS)
def test_a_wizard_applies_exactly_what_its_plan_lists_and_can_be_undone(root: Path, wizard: str) -> None:
    asked, files = WIZARDS[wizard]
    before, meanings = _tree(root), _meanings(root)
    assert _wizard(*asked) == 0
    assert not _changed_meanings(meanings, _meanings(root))
    plan = _plan(root)
    assert plan["inputs"]["meta"] == {"touches": sorted(files)} and "meta" not in plan
    assert _changed(before, _tree(root)) == set(files)  # (the cave's one-way door is as its maker left it)
    assert mesh_cli.main(["undo-last-plan"]) == 0
    assert _tree(root) == before


MAIN = "packs/core_regions/worlds/main.json"


@pytest.mark.parametrize("asked", [
    ["new-region", "--name-prefix", "demo", "--into-world", MAIN], ["new-questline", "--name-prefix", "demo", "--into-world", MAIN],
    ["shrine", "--name", "demo", "--perks", "swift", "--into-world", MAIN],
    ["new-puzzle", "--scene", "start", "--pack", "core_regions"]], ids=lambda asked: asked[0])
def test_every_wizard_works_in_a_new_mesh_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asked: list[str]) -> None:
    """A new project's world has no ``links``, and is not at ``worlds/main_world.json``: both used to stop a wizard."""
    from engine.project_scaffold import create_project

    path = tmp_path / "new"
    create_project(path, "New", template_id="blank")
    monkeypatch.chdir(path)
    before = _tree(path)
    with using_content_roots([path / "packs/core_regions", path]):
        assert mesh_cli.main(["wizard", *asked, "--run"]) == 0
        assert _changed(before, _tree(path))
        assert mesh_cli.main(["undo-last-plan"]) == 0
    assert _tree(path) == before


def test_the_regions_rooms_are_wired_to_each_other(root: Path) -> None:
    assert _wizard(*WIZARDS["region"][0]) == 0
    for room, leads_to in {"hub": {"interior", "dungeon"}, "interior": {"hub"}, "dungeon": {"hub"}}.items():
        text = (root / f"scenes/demo_{room}.json").read_text(encoding="utf-8")
        assert all(f'"target_scene": "scenes/demo_{other}.json"' in text for other in leads_to)


def test_a_wizard_never_replaces_a_room(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(root)
    assert _wizard("shrine", "--name", "cave", "--perks", "a") == 1
    assert "already exists" in capsys.readouterr().out and _tree(root) == before


# --------------------------------------------------------------------------------------- a room's name in the world
def _wire(scene_id: str, path: str) -> Action:
    return Action("wire_world", {"world_path": WORLD, "scene_id": scene_id, "scene_path": path}, "wires it")


def _ai_safe(*actions: Action) -> None:
    listed = sorted(PlanExecutor()._collect_action_targets(Plan("t", 1, {}, list(actions))))
    PlanExecutor().execute(Plan("t", 1, {"meta": {"touches": listed}}, list(actions)), ai_safe=True)


@pytest.mark.parametrize("asked", [["new-questline", "--name-prefix", "start"], ["shrine", "--name", "start", "--perks", "a"]],
                         ids=lambda asked: asked[0])
def test_a_wizard_never_takes_over_the_room_a_new_project_starts_in(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asked: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    from engine.project_scaffold import create_project

    path = tmp_path / "new"
    create_project(path, "New", template_id="blank")
    monkeypatch.chdir(path)
    before = _tree(path)
    with using_content_roots([path]):
        assert mesh_cli.main(["wizard", *asked, "--into-world", MAIN, "--run"]) == 1
    out = capsys.readouterr().out
    assert "'start' means" in out and "start.json in the game now, and would mean scenes" in out and "--name-prefix" in out
    assert _tree(path) == before


def test_a_second_region_never_takes_over_the_firsts_rooms(root: Path) -> None:
    assert _wizard(*WIZARDS["region"][0]) == 0
    before = _tree(root)
    assert _wizard(*WIZARDS["region"][0], "--pack", "other") == 1
    assert _tree(root) == before


def test_the_same_room_can_be_wired_again_and_keeps_what_its_entry_says(root: Path) -> None:
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    world["scenes"]["hall"] |= {"label": "The Hall", "tags": ["start"]}
    (root / WORLD).write_text(json.dumps(world), encoding="utf-8")
    _ai_safe(_wire("hall", HALL), _wire("hall", "scenes\\hall.json"), _wire("hall", (root / HALL).as_posix()))
    assert json.loads((root / WORLD).read_text(encoding="utf-8"))["scenes"]["hall"] == world["scenes"]["hall"]


def test_one_plan_cant_give_two_rooms_one_name(root: Path) -> None:
    before = _tree(root)
    with pytest.raises(ValueError, match="'new' means .*hall.json in the game now, and would mean .*cave.json"):
        _ai_safe(_wire("new", HALL), _wire("new", CAVE))
    assert _tree(root) == before


def test_names_are_compared_as_the_game_compares_them(root: Path) -> None:
    """A world's names letter for letter; a name it doesn't have, as the file system finds ``scenes/<name>.json``."""
    _ai_safe(_wire("Great", CAVE))
    _ai_safe(_wire("great", HALL))
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))["scenes"]
    assert (world["Great"]["path"], world["great"]["path"]) == (CAVE, HALL)
    if os.name == "nt":  # (a door that says ``Hall`` finds scenes/hall.json there today)
        with pytest.raises(ValueError, match="'Hall' means .*hall.json"):
            _ai_safe(_wire("Hall", CAVE))
    else:
        _ai_safe(_wire("Hall", CAVE))


def test_without_ai_safe_a_name_can_still_be_pointed_elsewhere(root: Path) -> None:
    PlanExecutor().execute(Plan("t", 1, {}, [_wire("hall", CAVE)]))
    assert json.loads((root / WORLD).read_text(encoding="utf-8"))["scenes"]["hall"] == {"path": CAVE}


@pytest.mark.parametrize("roots", [[".", "packs/core"], ["packs/core", "."]], ids=["project first", "pack first"])
def test_a_new_room_never_stands_in_front_of_one_in_another_content_root(root: Path, roots: list[str],
                                                                         capsys: pytest.CaptureFixture[str]) -> None:
    """The world's ``scenes/cave.json`` is the pack's; a new file of that name in the project would be loaded instead."""
    (root / "packs/core/scenes").mkdir(parents=True)
    (root / CAVE).rename(root / "packs/core/scenes/cave.json")
    before = _tree(root)
    with using_content_roots([root / folder for folder in roots]):
        assert _wizard("shrine", "--name", "cave", "--perks", "a") == 1
    out = capsys.readouterr().out
    assert "'scenes/cave.json' finds packs" in out
    assert _tree(root) == before


# --------------------------------------------------------------------------------------- THE rule: what a room reference means
def _meanings(root: Path) -> dict[str, Path | None]:
    """The file each room reference loads, asked of the game's own room change (``scene_runtime.transitions``) with the
    world the game itself would load: every name in it, every JSON file as each content root sees it, the bare name of
    each, both also spelled another way, every door's target, and the room the game starts in."""
    from engine.game_runtime.scene_flow import resolve_game_start_scene
    from engine.paths import get_content_roots, resolve_path
    from engine.scene_runtime.transitions import _resolve_scene_path
    from engine.world_controller import WorldController

    config = SimpleNamespace(**json.loads((root / "config.json").read_text(encoding="utf-8")))
    world = WorldController(json.loads(resolve_path(config.world_file).read_text(encoding="utf-8")))
    game = SimpleNamespace(window=SimpleNamespace(world_controller=world))
    refs = set(world._scenes)
    for folder in get_content_roots():
        for path in (path for path in folder.rglob("*.json") if ".mesh" not in path.parts):
            ref = path.relative_to(folder).as_posix()
            refs |= {ref, f"./{ref}", path.stem} | set(re.findall(r'"target_scene": "([^"]+)"', path.read_text(encoding="utf-8")))

    def loads(ref: str | None) -> Path | None:
        path = resolve_path(_resolve_scene_path(game, ref)) if ref else None
        return path.resolve() if path and path.is_file() else None

    return {**{ref: loads(ref) for ref in refs},
            "(start)": loads(resolve_game_start_scene(engine_config=config, world_controller=world))}


def _changed_meanings(before: dict[str, Path | None], after: dict[str, Path | None]) -> set[str]:
    return {ref for ref, file in before.items() if file is not None and after.get(ref) != file}


ROOTS = {"project": ["."], "project, pack": [".", "packs/core"], "two packs, project": ["packs/other", "packs/core", "."],
         "only the pack": ["packs/core"]}  # (then the plan's paths, from the project's folder, aren't the game's)
NAMES = ["new", "hall", "great", "scenes/hall.json", "scenes/great.json", "attic"]


@pytest.mark.parametrize("roots", ROOTS)
@pytest.mark.parametrize("folder", ["scenes", "packs/core/scenes"])
def test_a_plan_is_refused_exactly_when_a_room_reference_would_change(
        root: Path, roots: str, folder: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every way a new room can be named and placed, against what the game then finds: no list of known tricks."""
    (root / "packs/core/scenes").mkdir(parents=True)
    room = (root / CAVE).read_text(encoding="utf-8")
    for path in ("scenes/great.json", "packs/core/scenes/attic.json", "scenes/porch.json"):  # (the porch: in no world)
        (root / path).write_text(room, encoding="utf-8")
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    world["scenes"] |= {"Great Hall": {"path": "scenes/great.json"}, "loft": {"path": "packs/core/scenes/attic.json"},
                        "annex": {"path": "scenes/attic.json"}, "scenes/attic.json": {"path": HALL}}  # (a path as a name, too)
    (root / WORLD).write_text(json.dumps(world), encoding="utf-8")
    world_path = WORLD
    if "." not in ROOTS[roots]:  # (the whole game is in the pack)
        for path in [*(root / "scenes").iterdir(), root / WORLD]:
            target = root / "packs/core" / path.relative_to(root)
            target.parent.mkdir(exist_ok=True)
            path.rename(target)
        world_path = f"packs/core/{WORLD}"
    answers = set()
    with using_content_roots([root / part for part in ROOTS[roots]]):
        tree, before = _tree(root), _meanings(root)
        named_as = [""] if "." in ROOTS[roots] else ["", "packs/core/"]  # (from the project's folder, and as the game sees it)
        for name, file, drop in itertools.product(NAMES, ["new", "hall", "attic", "porch"], named_as):
            new = f"{folder}/{file}.json"
            if new in tree:
                continue  # (a room that is there is never replaced: its own rule)
            plan = [Action("create_scene", {"path": new, "template": "empty"}, "d"),
                    Action("wire_world", {"world_path": world_path, "scene_id": name, "scene_path": new.removeprefix(drop)}, "d")]
            refused = ""
            with monkeypatch.context() as patch:  # (what each action would do, one by one, with no rule in the way)
                patch.setattr(PlanExecutor, "_look_ahead", lambda self, plan: None)
                steps = [before]
                for action in plan:
                    PlanExecutor().execute(Plan("t", 1, {}, [action]))
                    steps.append(_meanings(root))
            changed = set().union(*(_changed_meanings(was, now) for was, now in zip(steps, steps[1:])))
            lost = steps[1].get(f"./{new}") not in (None, (root / new).resolve())  # (its own path finds another file)
            (root / new).unlink()
            (root / world_path).write_bytes(tree[world_path])
            try:
                _ai_safe(*plan)
            except ValueError as error:
                refused = str(error)
                assert _tree(root) == tree
            else:
                (root / new).unlink()
                (root / world_path).write_bytes(tree[world_path])
            assert bool(refused) == bool(changed or lost), (name, new, refused, changed)
            answers.add(bool(refused))
            assert _tree(root) == tree
    assert answers == {True, False}


@pytest.mark.parametrize("names", [{"annex": {"path": "scenes/attic.json"}}, {}, {"attic": {"path": HALL}}],
                         ids=["a world's name", "a bare name", "another spelling"])
def test_what_changes_is_found_even_when_its_path_is_another_rooms_name(root: Path, names: dict[str, Any]) -> None:
    """``scenes/attic.json`` is a name for the hall here, so those letters mean the hall before and after; what is found
    *by* that path (a name with it, the bare ``attic``, ``./scenes/attic.json``) would still change."""
    (root / "packs/core/scenes").mkdir(parents=True)
    (root / CAVE).rename(root / "packs/core/scenes/attic.json")
    world = json.loads((root / WORLD).read_text(encoding="utf-8"))
    world["scenes"] = {"hall": {"path": HALL}, "scenes/attic.json": {"path": HALL}, **names}
    (root / WORLD).write_text(json.dumps(world), encoding="utf-8")
    before = _tree(root)
    with using_content_roots([root, root / "packs/core"]):
        with pytest.raises(ValueError, match="'scenes/attic.json' finds packs.*attic.json now, and would find scenes.*attic.json"):
            _ai_safe(Action("create_scene", {"path": "scenes/attic.json", "template": "empty"}, "d"))
    assert _tree(root) == before


def test_a_name_in_another_world_of_the_project_isnt_taken_either(root: Path) -> None:
    (root / "worlds/second.json").write_text(json.dumps({"scenes": {"attic": {"path": CAVE}}}), encoding="utf-8")
    before = _tree(root)
    with pytest.raises(ValueError, match="'attic' means .*cave.json in the game now, and would mean .*hall.json"):
        _ai_safe(Action("wire_world", {"world_path": "worlds/second.json", "scene_id": "attic", "scene_path": HALL}, "d"))
    assert _tree(root) == before


@pytest.mark.parametrize("ref, loads", [("hall", "a/hall.json"), ("scenes/hall.json", "b.json"), ("cave", "scenes/cave.json"),
                                        ("attic", "attic"), ("scenes/cave.json", "scenes/cave.json"), (" hall ", "a/hall.json"), ("", "")])
def test_the_games_room_lookup_is_names_then_bare_names_then_paths(ref: str, loads: str) -> None:
    from engine.world_controller import room_path

    names = {"hall": "a/hall.json", "scenes/hall.json": "b.json"}
    assert room_path(ref, names.get, {"scenes/cave.json", "scenes/hall.json"}.__contains__) == loads


def test_naming_the_room_a_world_starts_in_never_moves_the_start(root: Path) -> None:
    """The world names a start room it doesn't have, so the game starts in config.json's: making it would move the start."""
    world = json.loads((root / WORLD).read_text(encoding="utf-8")) | {"start_scene": "intro"}
    (root / WORLD).write_text(json.dumps(world), encoding="utf-8")
    before = _tree(root)
    with pytest.raises(ValueError, match="the room the game starts in is .*hall.json now, and would be .*intro.json.*"
                                         "make it in Mesh Studio, or apply the plan without --ai-safe"):
        _ai_safe(Action("create_scene", {"path": "scenes/intro.json", "template": "empty"}, "d"), _wire("intro", "scenes/intro.json"))
    assert _tree(root) == before


def test_a_room_that_is_edited_is_still_the_same_room(root: Path) -> None:
    before = _meanings(root)
    _ai_safe(Action("add_npc", {"scene_path": HALL, "role": "guard"}, "d"), Action("polish_scene", {"path": HALL}, "d"),
             Action("auto_wire_transitions", {"world_path": WORLD, "scene_ids": ["hall"]}, "d"))
    assert not _changed_meanings(before, _meanings(root))


def test_a_new_packs_quests_never_hide_the_projects(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Not a room, but found the same way: with the pack first, the game would read the pack's quests instead."""
    (root / "packs/core").mkdir(parents=True)
    before = _tree(root)
    with using_content_roots([root / "packs/core", root]):
        assert _wizard("new-region", "--name-prefix", "demo", "--pack", "core", *INTO) == 1
    out = capsys.readouterr().out
    assert "'assets/data/quests.json' finds assets" in out and 'put "." before the pack in config.json\'s content_roots' in out
    assert _tree(root) == before


def test_another_packs_manifest_is_nothing_a_new_pack_could_hide(root: Path) -> None:
    """The game reads a manifest in its pack's folder, never through the content roots."""
    (root / "packs/core").mkdir(parents=True)
    (root / "packs/core/manifest.json").write_text('{"id": "core"}', encoding="utf-8")
    with using_content_roots([root / "packs/mine", root / "packs/core", root]):
        assert _wizard("shrine", "--name", "moon", "--perks", "a", "--pack", "mine") == 0
    assert (root / "packs/mine/manifest.json").is_file()


# --------------------------------------------------------------------------------------- nothing to compare is no answer
def test_a_name_is_never_pointed_at_a_room_that_isnt_there(root: Path) -> None:
    before = _tree(root)
    with pytest.raises(ValueError, match="'hall' means .*hall.json in the game now, and would mean no file"):
        _ai_safe(_wire("hall", "scenes/nowhere.json"))
    assert _tree(root) == before


def test_a_world_the_content_roots_dont_lead_to_is_still_compared(root: Path) -> None:
    """The plan opens it from the project's folder; looked up as the game looks up a file, it isn't there."""
    (root / "packs/core/scenes").mkdir(parents=True)
    (root / HALL).rename(root / "packs/core" / HALL)
    before = _tree(root)
    with using_content_roots([root / "packs/core"]):
        with pytest.raises(ValueError, match="'hall' means packs.*hall.json in the game now"):
            _ai_safe(_wire("hall", CAVE))
    assert _tree(root) == before


@pytest.mark.parametrize("broken, says", [(WORLD, "isn't valid JSON"), ("config.json", "isn't valid JSON")])
def test_a_plan_is_refused_when_what_the_game_would_find_cant_be_told(root: Path, broken: str, says: str) -> None:
    (root / broken).write_text("{ not json", encoding="utf-8")
    before = _tree(root)
    with pytest.raises(ValueError, match=says):
        _ai_safe(Action("create_scene", {"path": "scenes/new.json", "template": "empty"}, "d"))
    assert _tree(root) == before


def test_a_world_that_isnt_there_is_refused_not_skipped(root: Path) -> None:
    before = _tree(root)
    with pytest.raises(ValueError, match="worlds/nowhere.json' isn't there"):
        _ai_safe(Action("wire_world", {"world_path": "worlds/nowhere.json", "scene_id": "x", "scene_path": HALL}, "d"))
    assert _tree(root) == before


# --------------------------------------------------------------------------------------- applied, and then checked
def test_a_wizard_says_the_plan_was_applied_when_the_check_after_it_fails(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(root)
    assert _wizard("new-region", "--name-prefix", "demo", *INTO, "--profile", "release-ready") == 1
    out = capsys.readouterr().out
    assert "The plan was applied" in out and "mesh undo-last-plan" in out
    assert _changed(before, _tree(root)) == {*REGION, WORLD, QUESTS}
    assert mesh_cli.main(["undo-last-plan"]) == 0 and _tree(root) == before


def test_a_wizard_whose_plan_was_refused_never_says_it_was_applied(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _wizard("shrine", "--name", "cave", "--perks", "a") == 1
    assert "The plan was applied" not in capsys.readouterr().out


# --------------------------------------------------------------------------------------- folders
def _folders(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir() and ".mesh" not in p.parts and "artifacts" not in p.parts}


def test_an_undo_removes_the_folders_the_plan_made_and_the_pack_can_be_made_again(root: Path) -> None:
    asked, files = WIZARDS["region in a new pack"]
    before, folders = _tree(root), _folders(root)
    for _ in range(2):
        assert _wizard(*asked) == 0
        assert _changed(before, _tree(root)) == set(files)  # (the manifest too, the second time)
        assert mesh_cli.main(["undo-last-plan"]) == 0
        assert _tree(root) == before and _folders(root) == folders


def test_an_undo_leaves_every_folder_that_isnt_the_plans_or_isnt_empty(root: Path) -> None:
    (root / "packs/old/scenes").mkdir(parents=True)  # (empty, and there before)
    before = _folders(root)
    make = Action("create_scene", {"path": "packs/mine/scenes/new.json", "template": "empty"}, "d")
    inside = Action("create_scene", {"path": "packs/old/scenes/new.json", "template": "empty"}, "d")
    PlanExecutor().execute(Plan("t", 1, {}, [make, inside]))
    (root / "packs/mine/notes.txt").write_text("the maker's own", encoding="utf-8")
    assert PlanExecutor().undo_last() is True
    assert _folders(root) == before | {"packs/mine"} and (root / "packs/mine/notes.txt").is_file()


def test_an_undo_never_removes_a_folder_outside_the_project(root: Path, tmp_path: Path) -> None:
    from engine.tooling.plan_executor import MADE_FOLDERS

    outside = tmp_path / "outside"
    outside.mkdir()
    assert _wizard("shrine", "--name", "demo", "--perks", "a") == 0
    json_io.write_json_atomic(next((root / ".mesh/plan_backups").iterdir()) / MADE_FOLDERS, [str(outside.resolve())])
    assert mesh_cli.main(["undo-last-plan"]) == 0
    assert outside.is_dir()


def test_a_folder_that_is_a_link_now_is_left(root: Path, tmp_path: Path) -> None:
    from tests.test_plan_undo_one_entry_per_file import _link_folder

    PlanExecutor().execute(Plan("t", 1, {}, [Action("create_scene", {"path": "rooms/sub/new.json", "template": "empty"}, "d")]))
    text = (root / "rooms/sub/new.json").read_bytes()
    (root / "rooms/sub/new.json").unlink()
    (root / "rooms/sub").rmdir()
    (root / "rooms").rmdir()
    _link_folder(root)  # (``rooms`` now leads to ``scenes``)
    (root / "scenes/sub").mkdir()
    (root / "scenes/sub/new.json").write_bytes(text)
    PlanExecutor().undo_last()
    assert (root / "rooms/hall.json").is_file() and (root / HALL).is_file()


def test_an_empty_folder_is_no_pack_yet(root: Path) -> None:
    """What an older Mesh's undo left of one: the pack is made whole, not without its manifest."""
    (root / "packs/mine/scenes").mkdir(parents=True)
    assert _wizard(*WIZARDS["region in a new pack"][0]) == 0
    assert (root / "packs/mine/manifest.json").is_file()


def test_a_pack_that_is_there_without_a_manifest_isnt_given_one(root: Path) -> None:
    """Every new project's own pack is one."""
    (root / "packs/core/scenes").mkdir(parents=True)
    (root / "packs/core/scenes/start.json").write_text((root / CAVE).read_text(encoding="utf-8"), encoding="utf-8")
    before = _tree(root)
    assert _wizard("new-puzzle", "--scene", "start", "--pack", "core") == 0
    assert _changed(before, _tree(root)) == {"packs/core/scenes/start.json"}


def test_auto_wire_asked_for_some_rooms_changes_no_other(root: Path) -> None:
    everywhere, here = AutoWireController(WORLD), AutoWireController(WORLD, only=["hall"])
    for controller in (everywhere, here):
        controller.load()
    assert everywhere.process() == ["Added transition from cave to hall"] and here.process() == []


def test_an_npc_with_no_name_is_found_by_its_templates(root: Path) -> None:
    from engine.tooling.plan_tester import PlanTester

    npc = Action("add_npc", {"scene_path": CAVE, "role": "guard"}, "a guard")
    assert PlanTester(root).run_ai_tests(Plan("t", 1, {}, [npc])).passed
    missing = PlanTester(root).infer_tests(Plan("t", 1, {}, [npc]))
    assert not PlanTester(root).run_tests(missing).passed  # (nobody added it to the project itself)


# --------------------------------------------------------------------------------------- one home for a plan's meta
def _plan_file(root: Path, **where: Any) -> str:
    path = root.parent / "old.json"
    path.write_text(json.dumps({"wizard": "fix-from-doctor", "version": 1, "inputs": {}, "actions": [
        {"type": "create_scene", "args": {"path": "scenes/new.json", "template": "empty"}, "description": "d"}], **where}),
        encoding="utf-8")
    return str(path)


def test_a_plan_file_from_before_with_meta_at_the_top_still_applies(root: Path) -> None:
    plan = _plan_file(root, meta={"touches": ["scenes/new.json"], "source": "doctor"})
    assert mesh_cli.main(["plan", "lint-ai", plan]) == 0
    assert mesh_cli.main(["apply-plan", "--ai-safe", plan]) == 0
    assert (root / "scenes/new.json").is_file()


@pytest.mark.parametrize("inputs, top", [(["scenes/new.json", HALL], ["scenes/new.json"]), (["scenes/new.json"], ["scenes/new.json", HALL])])
@pytest.mark.parametrize("command", [["apply-plan", "--ai-safe"], ["plan", "lint-ai"], ["plan", "test-ai"], ["plan", "lint"]],
                         ids=lambda command: command[-1])
def test_a_plan_that_lists_its_files_in_two_places_is_refused(
        root: Path, inputs: list[str], top: list[str], command: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    """Neither list wins: the wider one would allow what the other doesn't."""
    plan = _plan_file(root, meta={"touches": top}, inputs={"meta": {"touches": inputs}})
    before = _tree(root)
    assert mesh_cli.main([*command, plan]) == 1
    out = capsys.readouterr().out
    assert "in two places" in out and f"inputs.meta {inputs}" in out and f"meta {top}" in out and "Keep the right one" in out
    assert _tree(root) == before


def test_two_places_that_list_the_same_files_and_differ_otherwise_are_shown_whole(
        root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    listed = {"touches": ["scenes/new.json"]}
    plan = _plan_file(root, meta={**listed, "notes": ["old"]}, inputs={"meta": {**listed, "notes": ["new"]}})
    assert mesh_cli.main(["apply-plan", "--ai-safe", plan]) == 1
    out = capsys.readouterr().out
    assert "'notes': ['new']" in out and "'notes': ['old']" in out


def test_the_same_list_in_both_places_is_one_list(root: Path) -> None:
    listed = {"touches": ["scenes/new.json"]}
    assert mesh_cli.main(["apply-plan", "--ai-safe", _plan_file(root, meta=listed, inputs={"meta": listed})]) == 0


def test_an_unknown_key_in_a_plan_file_is_still_an_error(root: Path) -> None:
    assert mesh_cli.main(["apply-plan", _plan_file(root, extra=1)]) == 1


def test_a_plan_read_and_written_is_the_same_plan() -> None:
    plan = Plan("w", 1, {"meta": {"touches": ["a"]}, "pack": None}, [Action("validate", {"scene_path": "s"}, "d")])
    assert Plan.read(plan.to_data()) == plan == Plan.from_dict(plan.to_data())


# --------------------------------------------------------------------------------------- assist
def test_assist_says_it_cant_apply_fixes(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = _tree(root)
    assert mesh_cli.main(["assist", "--world", WORLD]) == 2
    out = capsys.readouterr().out
    assert "can't apply fixes yet, so nothing was changed" in out and f"mesh doctor --world {WORLD}" in out
    assert _tree(root) == before


def test_assist_never_applies_a_fix_plan(root: Path, monkeypatch: pytest.MonkeyPatch,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    def triage(args: Any) -> int:
        json_io.write_json_atomic(args.out, json.loads(Path(_plan_file(root, meta={"touches": ["scenes/new.json"]})).read_text()))
        return 0

    monkeypatch.setattr(triage_command, "run_triage_command", triage)
    before = _tree(root)
    assert mesh_cli.main(["assist", "--world", WORLD]) == 1
    out = capsys.readouterr().out
    assert "can't apply fixes yet" in out and "undo-last-plan" not in out  # (that would undo some earlier plan)
    assert _tree(root) == before


# --------------------------------------------------------------------------------------- a key named twice
TWICE = '{"name": "cave", "layers": [], "entities": [{"name": "Kept by hand"}], "entities": []}'


@pytest.mark.parametrize("text", [TWICE, '{"entities": [], "settings": {"a": 1, "a": 2}}'], ids=["at the top", "inside"])
def test_a_room_that_names_a_key_twice_is_never_written_back(root: Path, text: str, capsys: pytest.CaptureFixture[str]) -> None:
    (root / CAVE).write_text(text, encoding="utf-8")
    before = _tree(root)
    npc = Action("add_npc", {"scene_path": CAVE, "role": "guard"}, "d")
    with pytest.raises(ValueError, match='twice in one object, .*left as it is'):
        PlanExecutor().execute(Plan("t", 1, {}, [Action("add_npc", {"scene_path": HALL, "role": "guard"}, "d"), npc]))
    assert _tree(root) == before


def test_auto_wire_reads_past_a_key_named_twice_until_it_would_write_the_room(root: Path) -> None:
    (root / CAVE).write_text(TWICE, encoding="utf-8")
    before = _tree(root)
    PlanExecutor().execute(Plan("t", 1, {}, [Action("auto_wire_transitions", {"world_path": WORLD, "scene_ids": ["hall"]}, "d")]))
    assert _tree(root) == before
    with pytest.raises(ValueError, match='"entities" twice'):
        PlanExecutor().execute(Plan("t", 1, {}, [Action("auto_wire_transitions", {"world_path": WORLD}, "d")]))
    assert _tree(root) == before


def test_the_auto_wire_command_reads_past_a_key_named_twice_in_a_room_it_leaves(root: Path) -> None:
    (root / HALL).write_text((root / HALL).read_text(encoding="utf-8").replace('"name": "hall"', '"name": "x", "name": "hall"'),
                             encoding="utf-8")
    hall = (root / HALL).read_bytes()
    assert mesh_cli.main(["auto-wire-transitions", WORLD, "--apply"]) == 0
    assert (root / HALL).read_bytes() == hall and HALL in (root / CAVE).read_text(encoding="utf-8")


def test_a_folder_where_a_file_should_be_is_found_before_the_first_write(root: Path) -> None:
    (root / QUESTS).unlink()
    (root / QUESTS).mkdir()
    before = _tree(root)
    with pytest.raises(ValueError, match="is a folder, not a file"):
        PlanExecutor().execute(Plan("t", 1, {}, [
            Action("add_npc", {"scene_path": HALL, "role": "guard"}, "d"),
            Action("create_quest", {"path": QUESTS, "id": "q", "title": "Q", "type": "fetch"}, "d")]))
    assert _tree(root) == before
