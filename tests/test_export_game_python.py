"""G3 item 24: an export ships the game's own Python files that ``main.py`` imports (``engine.tooling.export_imports``).

``main.py`` saying ``import helpers`` exported "OK" without ``helpers.py``, and the exported game died at its first
line. Each game here is made the supported way (``engine.project_scaffold``) and exported through ``mesh export build``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engine import optional_arcade
from tests.test_export_follows_config import HIDDEN, _env, _export, _link

pytestmark = [pytest.mark.integration]  # (projects and exports in tmp_path)

# The exported game's own main.py, started in a hidden, never-activated window with silent audio; both are asserted
# before the game starts and again on its window.
BOOT = r'''
import importlib.util, json, runpy, sys
from pathlib import Path
game, hidden = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(game))
import pyglet
pyglet.options["audio"] = ("silent",)
assert pyglet.options["audio"] == ("silent",)
spec = importlib.util.spec_from_file_location("hidden_windows", hidden)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.no_activate()
import pyglet.window
shown = pyglet.window.Window.__init__
def never_shown(self, *args, **kwargs):
    kwargs["visible"] = False
    shown(self, *args, **kwargs)
pyglet.window.Window.__init__ = never_shown
from engine.game import GameWindow
facts = {}
def drive(window):
    try:
        assert not window.visible, "the window must be hidden"
        window._allow_dispatch_event = True
        clock = window.motion_time
        for _ in range(5):
            window.dispatch_event("on_update", 1 / 60)
        facts["frames"] = round((window.motion_time - clock) * 60)
        facts["helpers"] = sorted(m for m in ("helpers", "rules.combat") if m in sys.modules)
    finally:
        window.close()
GameWindow.run = drive
runpy.run_path(str(game / "main.py"), run_name="__main__")
print("MESH-BOOT " + json.dumps(facts))
'''


def _boot(game: Path, cwd: Path) -> dict[str, object]:
    out = subprocess.run([sys.executable, "-c", BOOT, str(game), str(HIDDEN)], cwd=cwd, env=_env(), capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=180)
    line = next((x for x in out.stdout.splitlines() if x.startswith("MESH-BOOT ")), None)
    assert line is not None, f"the game didn't start (exit {out.returncode}):\n{(out.stdout + out.stderr)[-3000:]}"
    return dict(json.loads(line[len("MESH-BOOT "):]))



def _game(root: Path, imports: str, files: dict[str, str] | None = None) -> Path:
    """A starter game whose ``main.py`` begins with ``imports``, and more files (path -> text)."""
    from engine.project_scaffold import create_project

    create_project(root, "Game", "starter")
    main = root / "main.py"
    text = main.read_text(encoding="utf-8")
    main.write_text(text.replace("\n\ndef main()", f"\n{imports}\n\n\ndef main()", 1), encoding="utf-8")
    for name, body in (files or {}).items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(body, encoding="utf-8")
    return root


def _shipped(bundle: Path) -> set[str]:
    return {f["path"] for f in json.loads((bundle / "bundle_manifest.json").read_text(encoding="utf-8"))["files"]}


def _py(listed: set[str]) -> set[str]:
    return {p for p in listed if p.endswith(".py") and not p.startswith("engine/")}


def test_modules_and_packages_main_imports_go_along_and_nothing_else(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", "import helpers\nfrom rules import combat\nimport lib.deep.thing", {
        "helpers.py": "import shared\nVALUE = 1\n", "shared.py": "X = 1\n",
        "rules/__init__.py": "from . import combat\nfrom .tables import TABLE\nfrom .sub import deep\n",
        "rules/combat.py": "from . import tables\n", "rules/tables.py": "TABLE = {}\n", "rules/unused.py": "UNUSED = 1\n",
        "rules/sub/__init__.py": "", "rules/sub/deep.py": "from .. import tables\n",
        "lib/__init__.py": "", "lib/deep/thing.py": "import os\n", "lib/deep/other.py": "OTHER = 1\n",  # (lib/deep: a namespace folder)
        "notes.py": "NOT_IMPORTED = 1\n", "settings.local.py": "API_KEY = 'secret'\n", ".env": "TOKEN=secret"})
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    assert _py(_shipped(tmp_path / "bundle")) == {
        "main.py", "helpers.py", "shared.py", "rules/__init__.py", "rules/combat.py", "rules/tables.py", "rules/sub/__init__.py",
        "rules/sub/deep.py", "lib/__init__.py", "lib/deep/thing.py"}
    assert not (tmp_path / "bundle" / ".env").exists()


def test_a_name_found_nowhere_stops_the_export_and_is_named(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", "import helpers_typo\nfrom rules import nothing_here", {"rules/__init__.py": ""})
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0 and not (tmp_path / "bundle").exists()
    assert "main.py line 3: `import helpers_typo` names a module that is neither in the project nor installed" in said, said


def test_a_function_import_is_followed_and_a_failing_optional_one_is_allowed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game",
                 "try:\n    import fast_math\nexcept ImportError:\n    fast_math = None\ntry:\n    import not_installed_anywhere\n"
                 "except (ImportError, OSError):\n    pass\nfrom typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import typing_only\n"
                 "def later():\n    import lazy\n", {"fast_math.py": "X = 1\n", "lazy.py": "Y = 1\n", "typing_only.py": "Z = 1\n"})
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    assert _py(_shipped(tmp_path / "bundle")) == {"main.py", "fast_math.py", "lazy.py"}
    shutil.rmtree(tmp_path / "bundle")
    (game / "lazy.py").unlink()
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0 and "`import lazy`" in said, said  # (a function's import runs when it is called: not optional)


def test_a_project_file_named_like_the_standard_library_is_the_games_as_it_is_at_run_time(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", "import colorsys\nimport json\nimport string", {
        "colorsys.py": "MINE = 1\n", "json/data.py": "X = 1\n", "string/__init__.py": "", "string/more.py": "X = 1\n"})
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    assert _py(_shipped(tmp_path / "bundle")) == {"main.py", "colorsys.py", "string/__init__.py"}  # (json/: no __init__, json is the library's)


@pytest.mark.parametrize(("imports", "files", "said"), [
    ("import engine", {"engine.py": ""}, "has an engine.py"),  # (beside the engine package the export ships)
    ("import mods.extra", {"mods/__init__.py": "", "mods/extra.py": ""}, "mods/ is not exported"),
    ("import mesh_cli", {}, "has the engine package only"),
    ("import helpers", {"helpers.py": "def broken(:\n"}, "helpers.py can't be read as Python"),
    ("import helpers", {"helpers.py": "from . import sibling\n"}, "has no parent package"),
    ("import rules.nothing", {"rules/__init__.py": ""}, "`import rules.nothing`"),
])
def test_what_cannot_be_shipped_stops_the_export_naming_it(tmp_path: Path, capsys: pytest.CaptureFixture[str], imports: str,
                                                          files: dict[str, str], said: str) -> None:
    game = _game(tmp_path / "game", imports, files)
    code, out = _export(game, tmp_path / "bundle", capsys)
    assert code != 0 and not (tmp_path / "bundle").exists(), out
    assert said in out, out


def test_a_link_pointing_out_of_the_project_is_never_followed_or_shipped(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "evil.py").write_text("SECRET = 'outside the project'\n", encoding="utf-8")
    game = _game(tmp_path / "game", "import linked.evil")
    _link(game / "linked", outside)
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0 and not (tmp_path / "bundle").exists(), said
    assert "outside the project" in said and "linked/evil.py" in said, said


@pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                    reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")
def test_an_exported_game_with_its_own_python_starts_in_a_hidden_silent_window(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", "import helpers\nfrom rules import combat", {
        "helpers.py": "VALUE = 1\n", "rules/__init__.py": "", "rules/combat.py": "import helpers\n"})
    assert _export(game, tmp_path / "bundle", capsys)[0] == 0
    bundle = Path(shutil.copytree(tmp_path / "bundle", tmp_path / "shipped"))
    shutil.rmtree(game)
    (tmp_path / "elsewhere").mkdir()
    facts = _boot(bundle, tmp_path / "elsewhere")
    assert facts["frames"] == 5 and facts["helpers"] == ["helpers", "rules.combat"], facts
