"""G3 item 24: an export ships the game's own Python files that ``main.py`` imports (``engine.tooling.export_imports``).

``main.py`` saying ``import helpers`` exported "OK" without ``helpers.py``, and the exported game died at its first
line. Each game here is made the supported way (``engine.project_scaffold``) and planned as ``mesh export`` plans it
(``compute_export_plan``); one is built, and one started in a hidden, silent window.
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
from engine.tooling.export_bundle import compute_export_plan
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
        facts["helpers"] = sorted(m for m in ("helpers", "brain", "rules.combat") if m in sys.modules)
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


def _plan(game: Path) -> tuple[set[str], list[str], list[str]]:
    """(the game's own Python files in the plan, its errors, its warnings)."""
    plan = compute_export_plan(game)
    code = {f.rel_path for f in plan.files if f.rel_path.endswith(".py") and not f.rel_path.startswith("engine/")}
    return code, plan.errors, plan.warnings


def test_modules_and_packages_main_imports_go_along_and_nothing_else(tmp_path: Path) -> None:
    game = _game(tmp_path / "game", "import helpers\nfrom rules import combat\nimport lib.deep.thing", {
        "helpers.py": "import shared\nVALUE = 1\n", "shared.py": "X = 1\n",
        "rules/__init__.py": "from . import combat\nfrom .tables import TABLE\nfrom .sub import deep\n",
        "rules/combat.py": "from . import tables\n", "rules/tables.py": "TABLE = {}\n", "rules/unused.py": "UNUSED = 1\n",
        "rules/sub/__init__.py": "", "rules/sub/deep.py": "from .. import tables\n",
        "lib/__init__.py": "", "lib/deep/thing.py": "import os\n", "lib/deep/other.py": "OTHER = 1\n",  # (lib/deep: a namespace folder)
        "notes.py": "NOT_IMPORTED = 1\n", "settings.local.py": "API_KEY = 'secret'\n", ".env": "TOKEN=secret"})
    code, errors, warnings = _plan(game)
    assert (errors, warnings) == ([], [])
    assert code == {"main.py", "helpers.py", "shared.py", "rules/__init__.py", "rules/combat.py", "rules/tables.py",
                    "rules/sub/__init__.py", "rules/sub/deep.py", "lib/__init__.py", "lib/deep/thing.py"}


def test_a_star_import_ships_the_modules_all_names_and_warns_when_it_is_not_a_list(tmp_path: Path) -> None:
    files = {"rules/__init__.py": "__all__ = ['combat', 'gone']\n", "rules/combat.py": "", "rules/other.py": ""}
    code, errors, warnings = _plan(_game(tmp_path / "a", "from rules import *", files))
    assert (code - {"main.py"}, errors, warnings) == ({"rules/__init__.py", "rules/combat.py"}, [], [])
    files["rules/__init__.py"] = "__all__ = ['comb' + 'at']\n"
    code, errors, warnings = _plan(_game(tmp_path / "b", "from rules import *", files))
    assert (code - {"main.py"}, errors) == ({"rules/__init__.py"}, [])
    assert len(warnings) == 1 and "main.py line 3" in warnings[0] and "__all__" in warnings[0], warnings


@pytest.mark.parametrize(("imports", "files", "said"), [
    ("import helpers_typo", {}, "main.py line 3: `import helpers_typo` names a module that is neither in the project nor installed"),
    ("import rules.nothing", {"rules/__init__.py": ""}, "`import rules.nothing`"),
    ("import Helpers", {"helpers.py": ""}, "`import Helpers`"),  # (the exact case, as Python looks it up on every system)
    ("import engine", {"engine.py": ""}, "has an engine.py"),  # (beside the engine package the export ships)
    ("import mods.extra", {"mods/__init__.py": "", "mods/extra.py": ""}, "mods/ is not exported"),
    ("import mesh_cli", {}, "has the engine package only"),
    ("import helpers", {"helpers.py": "def broken(:\n"}, "helpers.py can't be read as Python"),
    ("import helpers", {"helpers.py": "from . import sibling\n"}, "has no parent package"),
    ("import helpers", {"helpers.py": "import deeper_typo\n"}, "helpers.py line 1: `import deeper_typo`"),
    ("import sprites", {"assets/sprites/hero.png": ""}, "`import sprites`"),  # (a folder of pictures isn't a module)
    ("import brain", {"src/brain.py": ""}, "`import brain`"),  # (a folder nothing puts on sys.path)
    ("import sys\ndef later():\n    sys.path.append('x')\nimport typo_zz", {}, "`import typo_zz`"),  # (a sys.path call changes nothing)
    ("from typing import TYPE_CHECKING\nif not TYPE_CHECKING:\n    import helpers", {}, "`import helpers`"),  # (it runs)
    ("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    pass\nelse:\n    import helpers", {}, "`import helpers`"),
])
def test_an_import_that_certainly_runs_and_is_found_nowhere_stops_the_export(
        tmp_path: Path, imports: str, files: dict[str, str], said: str) -> None:
    _code, errors, _warnings = _plan(_game(tmp_path / "game", imports, files))
    assert any(said in e for e in errors), errors


# Games that export and run without these names: each is a warning that names file and line, never a stop.
TRY_TOMLLIB = "try:\n    import tomllib\nexcept ImportError:\n    import tomli as tomllib"
OPTIONAL = [
    ("own folder on sys.path", "import os, sys\nsys.path.insert(0, os.path.join('src'))\nimport brain", {"src/brain.py": ""},
     "the exported game will stop at this line. Move it beside main.py or under assets/"),
    ("sys.path into zip", "import sys\nsys.path.insert(0, 'assets/lib.zip')\nimport brain",
     {'assets/lib.zip': ''}, "`import brain`"),  # (it runs when exported)
    ("sys.path into compiled", "import sys\nsys.path.insert(0, 'assets/code')\nimport brain",
     {'assets/code/brain.pyc': ''}, "`import brain`"),  # (it runs when exported)
    ("sys.path into pictures only", "import sys\nsys.path.insert(0, 'assets')\nimport sprites",
     {'assets/sprites/hero.png': ''}, "`import sprites`"),  # (it runs when exported)
    ("sys.path into scenes", "import sys\nsys.path.insert(0, 'scenes/code')\nimport brain",
     {'scenes/code/brain.py': ''}, "`import brain`"),  # (it runs when exported)
    ("tomllib", TRY_TOMLLIB, {}, "main.py line 6: `import tomli as tomllib`"),
    ("version", "import sys\nif sys.version_info < (3, 11):\n    import tomli", {}, "main.py line 5: `import tomli`"),
    ("platform", "import sys\nif sys.platform == 'darwin':\n    import AppKit", {}, "`import AppKit`"),
    ("developer", "import os\nif os.environ.get('MY_DEV'):\n    import my_dev_tool", {}, "`import my_dev_tool`"),
    ("find_spec", "from importlib.util import find_spec\nif find_spec('x'):\n    import x", {}, "`import x`"),
    ("suppress", "import contextlib\nwith contextlib.suppress(ImportError):\n    import x", {}, "`import x`"),
    ("function", "def debug():\n    import x", {}, "`import x`"),
    ("type checking or", "import typing\nif typing.TYPE_CHECKING or True:\n    import x", {}, "`import x`"),  # (an ordinary if)
    ("try relative", "try:\n    from .dev import cheats\nexcept ImportError:\n    cheats = None", {}, "`from .dev import cheats`"),
    ("main", "import __main__", {}, None),
    ("optional module that is itself broken", "try:\n    import devtools\nexcept ImportError:\n    pass",
     {"devtools.py": "import not_there_anywhere\n"}, "devtools.py line 1: `import not_there_anywhere`"),
    ("optional module that can't be parsed", "try:\n    import devtools\nexcept ImportError:\n    pass",
     {"devtools.py": "def broken(:\n"}, "devtools.py can't be read as Python"),
    ("sys.path", "import os, sys\nsys.path.insert(0, os.path.join('assets', 'code'))\nimport brain",
     {"assets/code/brain.py": "X = 1\n"}, "`import brain`"),
]


def test_all_plus_equals_adds_to_the_names_and_a_file_reached_late_by_a_certain_import_is_read_as_certain(tmp_path: Path) -> None:
    files = {"rules/__init__.py": "__all__ = ['combat']\n__all__ += ['other']\n", "rules/combat.py": "", "rules/other.py": ""}
    code, errors, _warnings = _plan(_game(tmp_path / "a", "from rules import *", files))
    assert (code - {"main.py"}, errors) == ({"rules/__init__.py", "rules/combat.py", "rules/other.py"}, [])
    files = {"a.py": "import b\n", "b.py": "import typo_in_b\n", "c.py": "import b\n"}
    game = _game(tmp_path / "b", "import c\ntry:\n    import a\nexcept ImportError:\n    pass", files)
    _code, errors, warnings = _plan(game)
    assert any("b.py line 1: `import typo_in_b`" in e for e in errors), (errors, warnings)  # (b is certain through c)


@pytest.mark.parametrize(("imports", "files", "said"), [pytest.param(i, f, s, id=name) for name, i, f, s in OPTIONAL])
def test_an_import_that_may_not_run_is_a_warning_and_the_export_goes_on(
        tmp_path: Path, imports: str, files: dict[str, str], said: str | None) -> None:
    _code, errors, warnings = _plan(_game(tmp_path / "game", imports, files))
    assert errors == [], errors
    if said is None:
        assert warnings == [], warnings
    else:
        assert any(said in w for w in warnings), warnings


def test_an_optional_import_of_a_project_file_still_ships_it_and_a_certain_one_wins(tmp_path: Path) -> None:
    game = _game(tmp_path / "game", "try:\n    import fast_math\nexcept ImportError:\n    pass\nimport typing\n"
                 "if typing.TYPE_CHECKING:\n    import typing_only\ndef later():\n    import lazy",
                 {"fast_math.py": "import helpers\n", "helpers.py": "import first_typo\n", "lazy.py": "", "typing_only.py": ""})
    code, errors, warnings = _plan(game)
    assert code == {"main.py", "fast_math.py", "helpers.py", "lazy.py"} and errors == [] and warnings, (errors, warnings)
    (game / "main.py").write_text((game / "main.py").read_text(encoding="utf-8").replace("def later", "import helpers\ndef later"),
                                  encoding="utf-8")
    assert any("helpers.py line 1: `import first_typo`" in e for e in _plan(game)[1])  # (reached by a certain import too)


def test_a_project_file_named_like_the_standard_library_is_the_games_as_it_is_at_run_time(tmp_path: Path) -> None:
    game = _game(tmp_path / "game", "import colorsys\nimport json\nimport string", {
        "colorsys.py": "MINE = 1\n", "json/data.py": "X = 1\n", "string/__init__.py": "", "string/more.py": "X = 1\n"})
    code, errors, warnings = _plan(game)
    assert (code, errors, warnings) == ({"main.py", "colorsys.py", "string/__init__.py"}, [], [])  # (json/: no __init__)


def test_a_link_pointing_out_of_the_project_is_never_followed_or_shipped(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "evil.py").write_text("SECRET = 'outside the project'\n", encoding="utf-8")
    game = _game(tmp_path / "game", "try:\n    import linked.evil\nexcept ImportError:\n    pass")  # (even an optional one)
    _link(game / "linked", outside)
    code, errors, _warnings = _plan(game)
    assert "linked/evil.py" not in code and any("outside the project" in e and "linked/evil.py" in e for e in errors), errors


def test_the_build_prints_the_games_own_python_it_ships_and_what_it_warns_of(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", "import helpers\ntry:\n    import local_settings\nexcept ImportError:\n    pass\nimport typo_name_x\n"
                 "def f():\n    import typo_name_y", {"helpers.py": "", "local_settings.py": "KEY = 'secret'\n"})
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0 and not (tmp_path / "bundle").exists() and "`import typo_name_x`" in said, said
    (game / "main.py").write_text((game / "main.py").read_text(encoding="utf-8").replace("import typo_name_x\n", ""), encoding="utf-8")
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    assert "WARNING: main.py line 9: `import typo_name_y`" in said, said
    assert "the game's own Python files shipped: helpers.py, local_settings.py, main.py" in said, said
    assert (tmp_path / "bundle" / "local_settings.py").is_file()


def test_the_build_names_the_python_under_assets_and_packs_too(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", "import assets.code.keys", {"assets/code/keys.py": "", "packs/mine/other.py": ""})
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    assert "the game's own Python files shipped: assets/code/keys.py, main.py, packs/mine/other.py" in said, said


@pytest.mark.skipif(os.environ.get("MESH_GL_SMOKE") != "1" or not optional_arcade.has_arcade(),
                    reason="real-GPU render test is opt-in (set MESH_GL_SMOKE=1 with a display/GL context)")
def test_exported_games_with_their_own_python_start_in_a_hidden_silent_window(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", "import os, sys\nimport helpers\nfrom rules import combat\n" + TRY_TOMLLIB + "\n"
                 "if sys.version_info < (3, 8):\n    import tomli\n"
                 "sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', 'code'))\nimport brain",
                 {"helpers.py": "VALUE = 1\n", "rules/__init__.py": "", "rules/combat.py": "import helpers\n",
                  "assets/code/brain.py": "X = 1\n"})
    assert _export(game, tmp_path / "bundle", capsys)[0] == 0
    bundle = Path(shutil.copytree(tmp_path / "bundle", tmp_path / "shipped"))
    shutil.rmtree(game)
    (tmp_path / "elsewhere").mkdir()
    facts = _boot(bundle, tmp_path / "elsewhere")
    assert facts["frames"] == 5 and facts["helpers"] == ["brain", "helpers", "rules.combat"], facts
