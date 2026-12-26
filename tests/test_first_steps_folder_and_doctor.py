"""TD5-A3: ``mesh play``, ``mesh edit`` and ``mesh doctor`` in a folder that isn't a Mesh project say so in one line,
before any window; ``mesh doctor`` never fails without naming an error, and a new project gets no lock-file warning.
Which folder is a project stays ``engine.project_context``'s rule."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

import mesh_cli
from engine import game, game_launch
from engine.paths import reset_path_caches

pytestmark = pytest.mark.integration  # (projects in temporary folders)

NEW_GAME = "make a new game: mesh new my_game"


class _Window:
    """Stands in for the game's window: what it was asked to open."""

    world_controller = None
    config: Any = None
    room: str | None = None

    def __init__(self, **kwargs: Any) -> None:
        _Window.config = kwargs["config"]

    def set_next_spawn_point(self, _spawn: str) -> None: ...

    def load_scene(self, path: str) -> dict[str, Any]:
        _Window.room = path
        return {}

    def run(self) -> None: ...


@pytest.fixture(autouse=True)
def _no_real_window(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(game, "GameWindow", _Window)
    monkeypatch.setattr(game_launch, "GameWindow", _Window)
    monkeypatch.setattr(_Window, "config", None)
    monkeypatch.setattr(_Window, "room", None)
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    reset_path_caches()
    yield
    reset_path_caches()


@pytest.fixture
def mesh(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    def run(folder: Path, *args: str) -> tuple[int, str]:
        monkeypatch.chdir(folder)
        reset_path_caches()
        assert game.GameWindow is _Window and game_launch.GameWindow is _Window, "no real window may open"
        capsys.readouterr()
        return mesh_cli.main(list(args)), capsys.readouterr().out

    return run


@pytest.fixture
def project(tmp_path: Path) -> Path:
    from engine.project_scaffold import create_project

    create_project(tmp_path / "my_game", "my_game")
    return tmp_path / "my_game"


# ------------------------------------------------------------------------------------------------- the wrong folder
@pytest.mark.parametrize("command", ["play", "edit"])
def test_a_folder_that_isnt_a_project_is_said_in_one_line_before_any_window(mesh: Any, tmp_path: Path, command: str) -> None:
    code, out = mesh(tmp_path, command)
    assert code == 1 and _Window.config is None
    assert out == (f"[Mesh][CLI] {tmp_path} isn't a Mesh project (no config.json). Run `mesh {command}` in your game's "
                   f"folder, or {NEW_GAME}\n")


def test_doctor_says_it_too(mesh: Any, tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")  # (someone's Python project is no game)
    said = f"{tmp_path} isn't a Mesh project (no config.json). Run `mesh doctor` in your game's folder, or {NEW_GAME}"
    code, out = mesh(tmp_path, "doctor")
    assert code == 1 and "Summary: errors=1 warnings=0" in out and f"  - {said}\n" in out, out
    assert "worlds/main_world.json" not in out and "  - mesh new my_game\n" in out, out
    code, out = mesh(tmp_path, "doctor", "--json")
    report = json.loads(out)  # (nothing before it)
    assert code == 1 and said in [check["message"] for check in report["checks"] if not check["ok"]]
    code, out = mesh(tmp_path, "doctor", "--fix-health-defaults")
    assert (code, out) == (1, f"[DOCTOR] {said}\n")


@pytest.mark.parametrize("command", ["play", "doctor"])
def test_a_wrong_mesh_repo_root_is_what_gets_named(mesh: Any, project: Path, tmp_path: Path, command: str,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MESH_REPO_ROOT", str(tmp_path))
    code, out = mesh(project, command)
    assert code == 1 and _Window.config is None
    assert f"MESH_REPO_ROOT names {tmp_path}, which isn't a Mesh project (no config.json or packs/)" in out, out


def test_edit_in_a_folder_of_a_project_names_the_project(mesh: Any, project: Path) -> None:
    code, out = mesh(project / "packs", "edit")
    assert (code, out) == (1, f"[Mesh][CLI] {project / 'packs'} isn't a Mesh project itself: it's inside {project}. "
                              "Run `mesh edit` there.\n")


def test_edit_inside_a_packs_only_project_sends_nobody_to_a_folder_it_refuses_too(mesh: Any, tmp_path: Path) -> None:
    (tmp_path / "packs" / "core").mkdir(parents=True)
    in_it, at_it = mesh(tmp_path / "packs" / "core", "edit"), mesh(tmp_path, "edit")
    assert in_it == at_it == (1, f"[Mesh][CLI] Error: no config.json in project root: {tmp_path}\n")


def test_play_still_starts_wherever_it_found_a_game(mesh: Any, project: Path, tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    for folder in (project, project / "packs"):  # (a folder inside the project plays the project)
        monkeypatch.setattr(_Window, "config", None)
        assert mesh(folder, "play")[0] == 0 and Path(_Window.config._config_path) == project / "config.json"
    monkeypatch.setenv("MESH_REPO_ROOT", str(project))
    monkeypatch.setattr(_Window, "config", None)
    assert mesh(tmp_path, "play")[0] == 0 and Path(_Window.config._config_path) == project / "config.json"


def test_play_still_plays_a_room_file_it_is_given_in_no_project(mesh: Any, tmp_path: Path) -> None:
    (tmp_path / "room.json").write_text("{}", encoding="utf-8")
    assert mesh(tmp_path, "play", "room.json")[0] == 0 and _Window.room == "room.json"
    _Window.room = None
    code, out = mesh(tmp_path, "play", "cellar.json")
    assert code == 1 and "isn't a Mesh project" in out and _Window.room is None


# ---------------------------------------------------------------------------------------- doctor never fails silently
def test_a_failed_check_is_always_an_error(mesh: Any, project: Path) -> None:
    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    code, out = mesh(project / "packs", "doctor")  # (the world is read from the current folder)
    assert code == 1 and "Summary: errors=1 warnings=0" in out, out
    assert (f"  - No validation targets found for path: {config['world_file']}. "
            f"Run `mesh doctor` in the project's own folder: {project}\n") in out, out

    (project / config["world_file"]).unlink()
    code, out = mesh(project, "doctor")
    assert code == 1 and "Summary: errors=1 warnings=0" in out, out
    assert f"  - No validation targets found for path: {config['world_file']}\n" in out, out


def test_a_check_that_crashes_is_an_error_with_its_reason(mesh: Any, project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def crash(_argv: list[str]) -> int:
        print("[Mesh][Config] a line before it")
        raise RuntimeError("disk on fire")

    monkeypatch.setattr("engine.tooling.doctor.validate_all.main", crash)
    code, out = mesh(project, "doctor")
    assert code == 1 and "Summary: errors=1 " in out and "exception: disk on fire" in out, out


@pytest.mark.parametrize("world", [(), ("--world", "packs/core_regions/worlds/main.json")])
@pytest.mark.parametrize(("config", "why"), [
    ('{\n  "title": "x"\n  "width": 1\n}', "Expecting ',' delimiter: line 3 column 3 (char 19)"),
    ('{"width": "wide"}', "against 'config.schema.json' at '/width': 'wide' is not of type"),
])
def test_a_config_that_cant_be_read_is_an_error_with_file_and_place(mesh: Any, project: Path, config: str, why: str,
                                                                    world: tuple[str, ...]) -> None:
    (project / "config.json").write_text(config, encoding="utf-8")
    code, out = mesh(project, "doctor", *world)
    assert code == 1 and "Summary: errors=1 warnings=0" in out, out
    assert f"  - {project / 'config.json'} can't be read: " in out and why in out, out
    assert "Suggested next commands:\n  - (none)\n" in out, out
    code, out = mesh(project, "doctor", "--json", *world)
    assert code == 1 and [why in check["message"] for check in json.loads(out)["checks"]] == [True]
    code, out = mesh(project, "doctor", "--fix-health-defaults")
    assert code == 1 and out.startswith(f"[DOCTOR] {project / 'config.json'} can't be read: "), out


def test_doctor_says_which_rooms_the_check_refuses(mesh: Any, project: Path) -> None:
    """It said only "Quality gate failed": `mesh check` had to be run to see which rooms."""
    room = project / "packs/core_regions/scenes/start.json"
    scene = json.loads(room.read_text(encoding="utf-8"))
    scene["entities"][0]["scale"] = 1.0  # (the value it has anyway: "not compact")
    room.write_text(json.dumps(scene), encoding="utf-8")
    code, out = mesh(project, "doctor")
    assert code == 1 and "Summary: errors=2 warnings=0 checks=2" in out and "  - Quality gate failed." in out, out
    assert f"  - Scene {room} is not compact. Run 'mesh tidy-scene' to fix.\n[DOCTOR]" in out, out


def test_doctor_says_what_else_the_check_refuses(mesh: Any, project: Path) -> None:
    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    config["ui_theme"] = {"fonts": ["assets/fonts/none.ttf"]}
    (project / "config.json").write_text(json.dumps(config), encoding="utf-8")
    code, out = mesh(project, "doctor")
    assert code == 1 and "assets/fonts/none.ttf' is missing from the project" in out, out


def test_a_quest_and_a_room_a_person_writes_pass(mesh: Any, project: Path) -> None:
    """Mesh's own events need no line in events.json, and curly quotes (UTF-8, as the game reads it) are no error."""
    stage = {"id": "beat", "text": "The warden’s “errand”", "complete_on": {"type": "died"}}
    (project / "assets/data/quests.json").write_text(json.dumps({"quests": [{"id": "errand", "stages": [stage]}]},
                                                                ensure_ascii=False), encoding="utf-8")
    room = project / "packs/core_regions/scenes/start.json"
    scene = json.loads(room.read_text(encoding="utf-8"))
    scene["name"] = "“Home”"
    room.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
    code, out = mesh(project, "doctor")
    assert code == 0 and "Summary: errors=0 warnings=0 checks=3" in out, out


@pytest.mark.parametrize("where", ["assets/data", "packs/core_regions/assets/data"])
def test_a_missing_quest_file_is_named_only_when_something_needs_it(mesh: Any, project: Path, where: str) -> None:
    """The game itself says nothing at start: a new one has no quests, and no quests.json."""
    assert "quests.json" not in mesh(project, "doctor")[1]
    room = project / "packs/core_regions/scenes/start.json"
    scene = json.loads(room.read_text(encoding="utf-8"))
    scene["entities"].append({"name": "Warden", "x": 5, "y": 5, "behaviours": ["QuestGiver"],
                              "behaviour_config": {"QuestGiver": {"quest_id": "supplies"}}})
    room.write_text(json.dumps(scene), encoding="utf-8")
    code, out = mesh(project, "doctor")
    assert code == 0 and "Summary: errors=0 warnings=1 " in out, out
    assert "assets/data/quests.json is missing, but Scene " in out and "QuestGiver of 'Warden' (quest 'supplies')" in out, out
    (project / where).mkdir(parents=True, exist_ok=True)
    (project / where / "quests.json").write_text('{"quests": [{"id": "supplies", "stages": []}]}', encoding="utf-8")
    assert "Summary: errors=0 warnings=0 " in mesh(project, "doctor")[1]


@pytest.mark.parametrize("case", ["left from a removed behaviour", "only counts under the quest's name", "in a second content root"])
def test_a_missing_quest_file_isnt_named_when_nothing_is_missing(mesh: Any, project: Path, case: str) -> None:
    room = project / "packs/core_regions/scenes/start.json"
    scene = json.loads(room.read_text(encoding="utf-8"))
    behaviour = "QuestHook" if case.startswith("only") else "QuestGiver"
    scene["entities"].append({"name": "Warden", "x": 5, "y": 5, "behaviours": [] if case.startswith("left") else [behaviour],
                              "behaviour_config": {behaviour: {"quest_id": "supplies"}}})
    room.write_text(json.dumps(scene), encoding="utf-8")
    if case.startswith("in a second"):
        assert "quests.json is missing" in mesh(project, "doctor")[1]
        config = json.loads((project / "config.json").read_text(encoding="utf-8"))
        config["content_roots"] = [*config["content_roots"], "content"]
        (project / "config.json").write_text(json.dumps(config), encoding="utf-8")
        (project / "content/assets/data").mkdir(parents=True)
        (project / "content/assets/data/quests.json").write_text('{"quests": []}', encoding="utf-8")
    assert "quests.json is missing" not in mesh(project, "doctor")[1]


def test_what_loading_the_config_says_stays_out_of_the_json(mesh: Any, tmp_path: Path) -> None:
    (tmp_path / "packs").mkdir()  # (a project without a config.json: loading it says the defaults are used)
    code, out = mesh(tmp_path, "doctor", "--json")
    assert code == 1 and json.loads(out)["world"] == "worlds/main_world.json"


def test_a_sign_the_pipe_cant_write_is_no_crash(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Piped on Windows (cp1252), `mesh release-check` crashed on the check mark after everything had passed."""
    monkeypatch.chdir(project)
    for command, code, said in [(("release-check", "packs/core_regions/worlds/main.json", "--profile", "demo"), 0, "READY FOR RELEASE"),
                                (("validate", "\u2603.json"), 1, "Scene file '\\u2603.json' does not exist")]:
        reset_path_caches()
        pipe = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        with monkeypatch.context() as patch:
            patch.setattr("sys.stdout", pipe)
            assert mesh_cli.main(list(command)) == code
        pipe.flush()
        assert said in pipe.buffer.getvalue().decode("cp1252")


# ------------------------------------------------------------------------------------------------------ the lock file
def test_a_new_project_gets_no_lock_file_warning(mesh: Any, project: Path) -> None:
    code, out = mesh(project, "doctor")
    assert code == 0 and "Summary: errors=0 warnings=0 checks=3" in out and "lock" not in out, out
    report = json.loads(mesh(project, "doctor", "--json")[1])
    assert [(check["id"], check["ok"]) for check in report["checks"]] == [("validate-all", True), ("check", True), ("lock", True)]


def test_what_lock_packs_writes_is_what_doctor_checks(mesh: Any, project: Path) -> None:
    """It locked worlds/main_world.json, which a new project hasn't got; doctor compared the world config.json names,
    and said "out of date" however often one locked."""
    config = json.loads((project / "config.json").read_text(encoding="utf-8"))
    assert mesh(project, "lock-packs")[0] == 0
    lock = json.loads((project / "content.lock.json").read_text(encoding="utf-8"))
    assert config["world_file"] in lock["content_files"]
    code, out = mesh(project, "doctor")
    assert code == 0 and "Summary: errors=0 warnings=0" in out, out
    second = project / "packs/core_regions/worlds/second.json"
    second.write_text((project / config["world_file"]).read_text(encoding="utf-8"), encoding="utf-8")
    code, out = mesh(project, "doctor", "--world", "packs/core_regions/worlds/second.json")
    assert code == 0 and "content.lock.json" not in out, out
    (project / config["world_file"]).write_text(json.dumps({**json.loads(second.read_text(encoding="utf-8")), "title": "new"}),
                                                encoding="utf-8")
    code, out = mesh(project, "doctor")
    assert code == 1 and "content.lock.json is out of date" in out, out
    assert mesh(project, "lock-packs")[0] == 0 and mesh(project, "lock-packs", "--update-audit-snapshot")[0] == 0
    assert mesh(project, "doctor")[0] == 0


@pytest.mark.parametrize("pack", ["a second pack", "a pack with a manifest", "a pack whose manifest can't be read"])
def test_a_project_with_packs_to_lock_is_still_warned(mesh: Any, project: Path, pack: str) -> None:
    if pack == "a second pack":
        config = json.loads((project / "config.json").read_text(encoding="utf-8"))
        (project / "my_mod").mkdir()
        config["content_roots"] = [*config["content_roots"], "my_mod"]
        (project / "config.json").write_text(json.dumps(config), encoding="utf-8")
    else:
        manifest = "{not json" if "can't" in pack else json.dumps({"id": "my_game", "version": "1.2.0"})
        (project / "manifest.json").write_text(manifest, encoding="utf-8")
    code, out = mesh(project, "doctor")
    assert code == 0 and "content.lock.json not found" in out and "  - mesh lock-packs\n" in out, out
