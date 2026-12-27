"""Automated runs never write a person's real Mesh folders (engine/user_dir_guard.py).

The real folders are the ones Mesh derives from APPDATA / XDG / the home folder when no override variable is set. Every
test here gives a child process FAKE ones (a temporary folder as APPDATA, LOCALAPPDATA, XDG_*, HOME, USERPROFILE) and
asserts that nothing appears in it when the run is automated, and that a person's run (no pytest, no hidden window)
still uses it as its normal folder. The incident (2026-12-01): a script made a hidden HiddenGame, set only
MESH_RUNTIME_SETTINGS_PATH, drove the main menu's project switch, and the owner's real recent-projects list got the
script's temporary projects.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from engine import optional_arcade
from engine import user_dir_guard as guard

pytestmark = pytest.mark.integration  # (subprocesses; folders in tmp_path)

REPO = Path(__file__).resolve().parent.parent
OVERRIDES = ("MESH_USER_DIR", "MESH_PROJECTS_DIR", "MESH_PROJECTS_PATH", "MESH_USER_DATA_HOME",
             "MESH_RUNTIME_SETTINGS_PATH")


def _fake_user(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """A fake user profile and the environment of a process that has no override set: as a person's own."""
    fake = tmp_path / "fake user"
    fake.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MESH_", "PYTEST_"))}
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "HOME", "USERPROFILE"):
        env[name] = str(fake)
    env["HOMEDRIVE"], env["HOMEPATH"] = "", str(fake)
    env["XDG_CACHE_HOME"] = str(tmp_path / "cache")  # (a graphics driver's shader cache is not Mesh's: Mesa on Linux)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO), str(REPO / "tooling")])
    return fake, env


def _run(code: str, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=cwd, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=300)


def _files(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*"))


WRITES = """
    from engine import projects
    projects.add_recent_project(r"{root}")
    print("RECENT", projects.get_recent_projects())
"""


def test_a_persons_run_keeps_using_the_normal_folder(tmp_path: Path) -> None:
    """No pytest, no hidden window, no mark: the recent list, the logs folder, the default projects folder, a player's
    data folder and the checkout's settings are where the product always put them (here under a fake profile)."""
    fake, env = _fake_user(tmp_path)
    project = tmp_path / "game"
    project.mkdir()
    (project / "config.json").write_text("{}", encoding="utf-8")
    code = textwrap.dedent(WRITES.format(root=project)) + textwrap.dedent("""
    import json
    from engine.save_runtime import storage
    from engine.runtime_settings_storage import resolve_runtime_settings_path
    print("WHERE", json.dumps([str(projects.user_data_dir()), str(projects.default_projects_dir()),
                               str(storage.user_data_home()), str(resolve_runtime_settings_path())]))
    """)
    done = _run(code, env, tmp_path)
    assert done.returncode == 0, done.stderr[-2000:]
    line = next(line for line in done.stdout.splitlines() if line.startswith("WHERE "))
    logs, projects_dir, data_home, settings = (Path(x) for x in json.loads(line[len("WHERE "):]))
    assert logs == fake / "Mesh" and (logs / "projects.json").is_file()
    assert projects_dir == fake / "Mesh Projects"
    assert data_home == (fake / "Library" / "Application Support" if sys.platform == "darwin" else fake)
    assert settings == REPO / "user_settings.json"


@pytest.mark.parametrize("how", ["marked", "inherited pytest"])
def test_an_automated_process_without_overrides_is_refused_and_writes_nothing(tmp_path: Path, how: str) -> None:
    """A pure script (no window) that was marked, or a subprocess a test starts, writing the recent list directly."""
    fake, env = _fake_user(tmp_path)
    env["MESH_AUTOMATION" if how == "marked" else "PYTEST_CURRENT_TEST"] = "1" if how == "marked" else "t (call)"
    done = _run(WRITES.format(root=tmp_path), env, tmp_path)
    assert done.returncode != 0 and "RealUserDataError" in done.stderr and "MESH_USER_DIR" in done.stderr
    assert _files(fake) == []


@pytest.mark.parametrize(("setting", "call", "variable"), [
    (None, "projects.user_data_dir()", "MESH_USER_DIR"),
    (None, "projects.default_projects_dir()", "MESH_PROJECTS_DIR"),
    (None, "storage.user_data_home()", "MESH_USER_DATA_HOME"),
    ("MESH_RUNTIME_SETTINGS_PATH", "projects.user_data_dir()", "MESH_USER_DIR"),  # (the incident's one variable)
])
def test_each_per_user_place_names_its_variable(tmp_path: Path, setting: str | None, call: str, variable: str) -> None:
    fake, env = _fake_user(tmp_path)
    env["MESH_AUTOMATION"] = "1"
    if setting:
        env[setting] = str(tmp_path / "somewhere.json")
    done = _run(f"from engine import projects\nfrom engine.save_runtime import storage\nprint({call})", env, tmp_path)
    assert done.returncode != 0 and variable in done.stderr, done.stderr[-1500:]
    assert _files(fake) == []


def test_the_checkout_s_own_settings_file_needs_its_override(tmp_path: Path) -> None:
    fake, env = _fake_user(tmp_path)
    env["MESH_AUTOMATION"] = "1"
    tracked = REPO / "user_settings.json"
    before = tracked.read_bytes() if tracked.exists() else None
    code = "from engine.runtime_settings_storage import resolve_runtime_settings_path as r\nprint(r())"
    done = _run(code, env, tmp_path)
    assert done.returncode != 0 and "MESH_RUNTIME_SETTINGS_PATH" in done.stderr
    assert (tracked.read_bytes() if tracked.exists() else None) == before
    env["MESH_RUNTIME_SETTINGS_PATH"] = str(tmp_path / "mine.json")
    assert _run(code, env, tmp_path).returncode == 0


def test_every_override_lets_an_automated_run_through(tmp_path: Path) -> None:
    """Each override is used, and wins over a different APPDATA/XDG/HOME (a mutant that ignores it would write there)."""
    fake, env = _fake_user(tmp_path)
    env["MESH_AUTOMATION"] = "1"
    env.update(MESH_USER_DIR=str(tmp_path / "u"), MESH_PROJECTS_DIR=str(tmp_path / "p"),
               MESH_USER_DATA_HOME=str(tmp_path / "d"))
    code = textwrap.dedent(WRITES.format(root=tmp_path)) + textwrap.dedent("""
    import json
    from engine.save_runtime import storage
    print("WHERE", json.dumps([str(projects.user_data_dir()), str(projects.default_projects_dir()),
                               str(storage.user_data_home())]))
    """)
    done = _run(code, env, tmp_path)
    assert done.returncode == 0, done.stderr[-2000:]
    line = next(line for line in done.stdout.splitlines() if line.startswith("WHERE "))
    assert [Path(x) for x in json.loads(line[len("WHERE "):])] == [tmp_path / "u", tmp_path / "p", tmp_path / "d"]
    assert (tmp_path / "u" / "projects.json").is_file() and _files(fake) == []


def test_a_blank_override_is_no_override_and_a_zero_mark_is_no_mark(tmp_path: Path) -> None:
    fake, env = _fake_user(tmp_path)
    env["MESH_AUTOMATION"] = "1"
    env["MESH_USER_DIR"] = "   "
    code = "from engine import projects\nprint(projects.user_data_dir())"
    done = _run(code, env, tmp_path)
    assert done.returncode != 0 and "MESH_USER_DIR" in done.stderr
    env["MESH_AUTOMATION"] = "0"
    del env["MESH_USER_DIR"]
    done = _run(code, env, tmp_path)
    assert done.returncode == 0 and str(fake / "Mesh") in done.stdout


def test_pytest_being_loaded_is_a_signal_on_its_own(tmp_path: Path) -> None:
    """Imported at collection time, before any test runs: PYTEST_CURRENT_TEST is not set yet."""
    fake, env = _fake_user(tmp_path)
    done = _run("import pytest\nfrom engine import projects\nprint(projects.user_data_dir())", env, tmp_path)
    assert done.returncode != 0 and "MESH_USER_DIR" in done.stderr
    assert _files(fake) == []


def test_a_fallback_that_is_reached_is_refused_even_with_its_override_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """The guard fails closed: a caller that ignored its override and fell back is refused, not let through."""
    monkeypatch.setenv("MESH_USER_DIR", "anywhere")
    with pytest.raises(guard.RealUserDataError, match="MESH_USER_DIR"):
        guard.require_override("MESH_USER_DIR", "the user folder")


def test_the_message_says_a_file_for_the_settings_path(tmp_path: Path) -> None:
    fake, env = _fake_user(tmp_path)
    env["MESH_AUTOMATION"] = "1"
    done = _run("from engine.runtime_settings_storage import resolve_runtime_settings_path as r\nprint(r())",
                env, tmp_path)
    assert "a file in a temporary folder" in done.stderr and "per-user" not in done.stderr


def test_another_checkout_is_guarded_and_a_project_is_not(tmp_path: Path) -> None:
    """A marked run whose MESH_REPO_ROOT is another Mesh checkout would write that checkout's tracked
    user_settings.json; a project (no engine/game.py) keeps its own, as every test and tool relies on."""
    fake, env = _fake_user(tmp_path)
    env["MESH_AUTOMATION"] = "1"
    checkout, project = tmp_path / "checkout", tmp_path / "project"
    (checkout / "engine").mkdir(parents=True)
    (checkout / "engine" / "game.py").write_text("", encoding="utf-8")
    project.mkdir()
    (project / "config.json").write_text("{}", encoding="utf-8")
    code = "from engine.runtime_settings_storage import resolve_runtime_settings_path as r\nprint(r())"
    other = _run(code, {**env, "MESH_REPO_ROOT": str(checkout)}, tmp_path)
    assert other.returncode != 0 and "MESH_RUNTIME_SETTINGS_PATH" in other.stderr
    mine = _run(code, {**env, "MESH_REPO_ROOT": str(project)}, tmp_path)
    assert mine.returncode == 0 and Path(mine.stdout.strip()) == project / "user_settings.json", mine.stderr[-1500:]


def test_pytest_without_the_overrides_is_refused_in_process(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A direct add_recent_project, here in pytest with the conftest's variables removed and fake APPDATA/HOME."""
    from engine import projects

    for name in OVERRIDES:
        monkeypatch.delenv(name, raising=False)
    for name in ("APPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path))
    with pytest.raises(guard.RealUserDataError, match="MESH_USER_DIR"):
        projects.add_recent_project(str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_the_main_menu_project_switch_is_refused_too(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The incident's own call: MainMenuOverlay._apply_project_root, with only the settings path set."""
    from engine.ui_overlays.main_menu_overlay import MainMenuOverlay

    for name in OVERRIDES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MESH_RUNTIME_SETTINGS_PATH", str(tmp_path / "s.json"))
    for name in ("APPDATA", "XDG_CONFIG_HOME", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "fake"))
    (tmp_path / "fake").mkdir()
    project = tmp_path / "game"
    project.mkdir()
    (project / "config.json").write_text("{}", encoding="utf-8")
    overlay = MainMenuOverlay.__new__(MainMenuOverlay)
    overlay.window = type("W", (), {"engine_config": None})()
    monkeypatch.setattr(MainMenuOverlay, "_editor_allows_project_switch", lambda self: True)
    with pytest.raises(guard.RealUserDataError):
        overlay._apply_project_root(str(project))
    assert list((tmp_path / "fake").iterdir()) == []


# --------------------------------------------------------------------------- the signals, without a window

FAKE_WINDOW = """
    import sys
    from engine import optional_arcade
    from engine.user_dir_guard import is_automation
    class Stop(BaseException): pass
    def fake_init(self, *a, **k):
        def stop(*a): raise Stop()
        self.set_minimum_size = stop   # (GameWindow calls it right after the mark: no graphics, no window)
    optional_arcade.arcade.Window.__init__ = fake_init
    from engine.game import GameWindow
    def seen(self):
        if {visible} is None:
            raise AttributeError('visible')   # (a window class without it: counts as visible)
        return {visible}
    GameWindow.visible = property(seen)
    try:
        GameWindow(width=64, height=64, title="t")
    except Stop:
        pass
    print("AUTOMATED", is_automation())
"""


@pytest.mark.parametrize(("visible", "automated"), [(True, False), (False, True), (None, False)])
def test_only_a_hidden_game_window_marks_the_process(tmp_path: Path, visible: bool | None,
                                                      automated: bool) -> None:
    """The product's windows are visible and leave a person's run alone; a hidden one is a test's or a tool's."""
    if not optional_arcade.has_arcade():
        pytest.skip("needs arcade installed to import the game window")
    fake, env = _fake_user(tmp_path)
    done = _run(FAKE_WINDOW.format(visible=visible), env, tmp_path)
    assert done.returncode == 0, done.stderr[-2000:]
    assert f"AUTOMATED {automated}" in done.stdout


def test_the_hidden_window_helper_marks_the_process(tmp_path: Path) -> None:
    fake, env = _fake_user(tmp_path)
    done = _run("import hidden_windows\nhidden_windows.no_activate()\nfrom engine.user_dir_guard import is_automation\n"
                "print('AUTOMATED', is_automation())", env, tmp_path)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "AUTOMATED True" in done.stdout


def test_the_product_never_creates_a_hidden_window() -> None:
    """The mark is only safe because no product path makes a hidden window: a call with ``visible=False`` in the
    engine, the CLI or the net server (on one line or several) would make a person's run look automated."""
    hits = []
    for folder in ("engine", "mesh_cli", "mesh_net"):
        for path in (REPO / folder).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_bytes())):
                if isinstance(node, ast.Call) and "Window" in ast.unparse(node.func) and any(
                        k.arg == "visible" and isinstance(k.value, ast.Constant) and k.value.value is False
                        for k in node.keywords):
                    hits.append(f"{path.relative_to(REPO)}:{node.lineno}")
                if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "kwargs['visible']":
                    hits.append(f"{path.relative_to(REPO)}:{node.lineno}")
    assert hits == [], "a call with visible=False in the product (or a widget taking visible=; then name it here)"


# --------------------------------------------------------------------------- the incident, with a real hidden window

INCIDENT = """
    import json, os, sys, tempfile
    from pathlib import Path
    import pyglet
    pyglet.options["audio"] = ("silent",)   # (nothing plays aloud)
    scratch = Path(tempfile.mkdtemp(prefix="incident_"))
    os.environ["MESH_RUNTIME_SETTINGS_PATH"] = str(scratch / "user_settings.json")   # the only one the script set
    from engine.project_scaffold import create_project
    A, B = scratch / "A", scratch / "B"
    create_project(A, "A"); create_project(B, "B")
    from hd2d_demo import HiddenGame
    game = HiddenGame(A, size=(320, 180))
    from engine.repo_root import clear_launched_project_root
    clear_launched_project_root()
    overlay = game.window.main_menu_overlay
    try:
        overlay._apply_project_root(str(B))
        print("WROTE")
    except Exception as exc:
        print("REFUSED", type(exc).__name__, exc)
"""


@pytest.mark.gl
@pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                    reason="real-window test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")
def test_the_incident_script_unchanged_writes_nothing(tmp_path: Path) -> None:
    """A hidden HiddenGame, one override only, the main menu's project switch: refused, and the (fake) user folder
    stays empty."""
    fake, env = _fake_user(tmp_path)
    own_temp = tmp_path / "child temp"  # (the script makes its scratch folder in the temp folder: this one, not the machine's)
    own_temp.mkdir()
    env.update(TEMP=str(own_temp), TMP=str(own_temp), TMPDIR=str(own_temp))
    done = _run(INCIDENT, env, tmp_path)
    assert "REFUSED RealUserDataError" in done.stdout and "MESH_USER_DIR" in done.stdout, (done.stdout + done.stderr)[-3000:]
    assert _files(fake) == []


# --------------------------------------------------------------------------- an ignored override fails, never writes

IGNORED = [
    ("MESH_USER_DIR", "x", "from engine import projects\nprint(projects.user_data_dir())"),
    ("MESH_PROJECTS_PATH", "x/projects.json",
     "from engine import projects\nprojects.add_recent_project(r'{root}')\nprint(projects._resolve_projects_path())"),
    ("MESH_PROJECTS_DIR", "x", "from engine import projects\nprint(projects.default_projects_dir())"),
    ("MESH_USER_DATA_HOME", "x", "from engine.save_runtime import storage\nprint(storage.user_data_home())"),
    ("MESH_RUNTIME_SETTINGS_PATH", "x/settings.json",
     "from engine.runtime_settings import RuntimeSettings\n"
     "from engine.runtime_settings_storage import resolve_runtime_settings_path as r, save_runtime_settings as s\n"
     "s(None, RuntimeSettings())\nprint(r())"),
]


@pytest.mark.parametrize(("variable", "relative", "code"), IGNORED, ids=[row[0] for row in IGNORED])
def test_each_override_alone_is_the_place_used_in_an_automated_run(tmp_path: Path, variable: str, relative: str,
                                                                   code: str) -> None:
    """The one variable set, a different (fake) profile, an automated run: the place is the override. A guard that
    ignored it would raise (the run fails here) or write the fake profile (it is checked empty); neither passes."""
    fake, env = _fake_user(tmp_path)
    env["MESH_AUTOMATION"] = "1"
    checkout = tmp_path / "checkout"  # (what MESH_REPO_ROOT names for the settings case: a Mesh checkout)
    (checkout / "engine").mkdir(parents=True)
    (checkout / "engine" / "game.py").write_text("", encoding="utf-8")
    env["MESH_REPO_ROOT"] = str(checkout)
    target = tmp_path / relative
    env[variable] = str(target)
    done = _run(code.format(root=tmp_path), env, tmp_path)
    assert done.returncode == 0, done.stderr[-1500:]
    assert Path(done.stdout.strip().splitlines()[-1]) == target
    assert _files(fake) == [] and not (checkout / "user_settings.json").exists()
    if target.suffix:
        assert target.is_file()


# --------------------------------------------------------------------------- a person's entry points, no window

PERSON = """
    import sys, json
    from pathlib import Path
    assert "pytest" not in sys.modules
    from engine.user_dir_guard import is_automation
    assert not is_automation()
    root = Path(sys.argv[1])
    from mesh_cli.main import main
    assert main(["new", "game", "--template", "blank", "--dest", str(root)]) == 0      # the CLI
    from engine import launcher, projects
    ok_root, said = launcher.check_new_project("Second", str(projects.default_projects_dir()))   # the launcher's steps
    assert ok_root is not None, said
    log = launcher.fresh_log(projects.user_data_dir() / "logs" / "launcher.log")
    projects.add_recent_project(str(root / "game"))
    print("PERSON", json.dumps([str(ok_root), str(log), projects.get_recent_projects()]))
"""

EXPORTED = """
    import sys, json
    from pathlib import Path
    sys.path.insert(0, ".")   # (as the export's own main.py: its own engine, in its folder)
    assert "pytest" not in sys.modules
    from engine.user_dir_guard import is_automation
    assert not is_automation()
    from engine.save_runtime import storage
    from engine.runtime_settings import RuntimeSettings
    from engine.runtime_settings_storage import resolve_runtime_settings_path, save_runtime_settings
    bundle = Path(sys.argv[1])
    where = storage.resolve(bundle, {"game_id": "exported-0000"})
    where.save_dir.mkdir(parents=True)
    (where.save_dir / "slot.json").write_text("{}", encoding="utf-8")
    settings = resolve_runtime_settings_path()
    assert save_runtime_settings(settings, RuntimeSettings())
    print("EXPORTED", json.dumps([str(where.save_dir), str(settings)]))
"""


def test_a_persons_cli_and_launcher_steps_use_the_normal_folders(tmp_path: Path) -> None:
    """No window, no pytest in the process, no MESH_*, a fake profile: ``mesh new game`` and the launcher's own steps
    (new-project check, logs folder, recent list) work and land in the fake profile, as they always did."""
    fake, env = _fake_user(tmp_path)
    done = subprocess.run([sys.executable, "-c", textwrap.dedent(PERSON), str(tmp_path / "made")], cwd=tmp_path, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert done.returncode == 0, (done.stdout + done.stderr)[-2500:]
    new_root, log, recent = json.loads(next(x for x in done.stdout.splitlines() if x.startswith("PERSON "))[7:])
    assert Path(log) == fake / "Mesh" / "logs" / "launcher.log"
    assert Path(recent[0]) == (tmp_path / "made" / "game").resolve() and (fake / "Mesh" / "projects.json").is_file()


def test_a_persons_exported_game_saves_and_keeps_settings_in_its_player_folder(tmp_path: Path) -> None:
    from engine.project_scaffold import create_project
    from engine.tooling.export_bundle import build_bundle

    project, bundle = tmp_path / "game", tmp_path / "bundle"
    create_project(project, "Game", "blank")
    assert build_bundle(project, bundle, deterministic=True)[0] == 0  # (a real export: the game's own engine inside)
    fake, env = _fake_user(tmp_path)
    del env["PYTHONPATH"]  # (the game finds only its own engine, and its own folder is where it looks for its settings)
    done = subprocess.run([sys.executable, "-I", "-c", textwrap.dedent(EXPORTED), str(bundle)], cwd=bundle, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert done.returncode == 0, (done.stdout + done.stderr)[-2500:]
    saves, settings = (Path(x) for x in json.loads(next(x for x in done.stdout.splitlines()
                                                         if x.startswith("EXPORTED "))[9:]))
    player = fake if sys.platform != "darwin" else fake / "Library" / "Application Support"
    assert saves.is_relative_to(player / "MeshMind Studios") and (saves / "slot.json").is_file()
    assert settings.is_relative_to(player / "MeshMind Studios") and settings.is_file()  # (its own game id)
