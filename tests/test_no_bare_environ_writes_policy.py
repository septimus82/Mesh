"""A test never writes the process environment for good, by any route (``os.environ[...] =``, ``del``, ``pop``,
``update``, ``|=``, ``os.putenv``, an alias): it stays set, or gone, for every test after it (TD3-T0a F5; one scan since
TD4 H4, tests/_env_writes.py). Use ``monkeypatch.setenv`` / ``delenv`` or ``patch.dict(os.environ)``. Found by syntax,
so strings (a script a test runs in a subprocess) are not."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests._env_writes import may_write_env, raw_env_writes

pytestmark = pytest.mark.fast

TESTS = Path(__file__).parent

# file (under tests/) -> the lines that write it, as text, and why they are fine. Any other write in the file fails.
ALLOWED = {
    "conftest.py": (None, "the session fixtures own the environment and put it back"),
    "_save_store_worker.py": ({'os.environ["MESH_SAVEGAME_PATH"] ='}, "a subprocess worker: its environment dies with it"),
    "_real_game.py": ({'os.environ["MESH_REPO_ROOT"] ='},
                      "as run_game writes it; conftest's per-test undo clears the pin"),
    "test_state_lifecycle_gpu.py": ({'os.environ["MESH_REPO_ROOT"] = before'},
                                    "back to the value it saw before (conftest undoes the pin)"),
    "test_project_root_selection.py": ({'os.environ.pop("MESH_REPO_ROOT", None)'},
                                       "a later start in a clean shell; conftest's per-test undo puts it back"),
}


def _unscoped(source: str) -> list[int]:
    return raw_env_writes(source, scoped=False) if may_write_env(source) else []


def test_the_pre_check_flags_every_spelling_the_scan_finds() -> None:
    for source in ("os.environ['A'] = '1'", "os.environ ['A'] += '1'", "(os.environ)['A'] = '1'", "os.environ\\\n['A'] = '1'",
                   "((os.environ  # one [\n # two\n ))['A'] = '1'", "os.\uff45nviron['A'] = '1'", "del os.environ['A']",
                   "os.environ.pop('A')", "os.environ . pop('A')", "os.environ.update(A='1')", "os.environ |= {'A': '1'}",
                   "os.environ.clear()", "os.putenv('A', '1')", "os.unsetenv('A')", "import os as o\no.environ.pop('A')",
                   "from os import environ as e\ne['A'] = '1'", "env = os.environ\nenv['A'] = '1'",
                   "env = (os.environ)\nenv.setdefault('A', '1')", "from os import putenv as p\np('A', '1')",
                   "x = 'A' in os.environ.pop('A')", "x = dict(os.environ.setdefault('A', '1'))"):
        assert raw_env_writes(source) and may_write_env(source), source
    assert not may_write_env("dict(os.environ)\nx = ['A']\nos.environ.get('A')\n'A' in os.environ\nf(**os.environ)")


def test_the_scan_finds_bare_writes_and_not_the_safe_forms() -> None:
    assert _unscoped("import os\nos.environ['A'] = '1'\nos.environ['B'] += 'x'\n") == [2, 3]
    assert _unscoped("import os\nmonkeypatch.setenv('A', '1')\nx = os.environ['A']\nd['A'] = 1\n"
                     "script = \"os.environ['A'] = '1'\"\nenv = os.environ.copy()\nenv['A'] = '1'\n") == []


SETUP = """class T(TestCase):
    def setUp(self):
        held = patch.dict(os.environ)
        held.start()
        self.addCleanup(held.stop)

    def test_a(self):
        os.environ['A'] = '1'
"""


def test_only_writes_patch_dict_puts_back_are_scoped() -> None:
    assert _unscoped("with patch.dict(os.environ, {}):\n    os.environ.pop('A')\nos.environ.pop('B')\n") == [3]
    assert _unscoped("@patch.dict('os.environ')\ndef test():\n    os.environ['A'] = '1'\n") == []
    assert _unscoped(SETUP) == []
    assert _unscoped(SETUP + "\n\ndef test_b():\n    os.environ['A'] = '1'\n") == [12], "outside the class"
    assert _unscoped(SETUP.replace("        self.addCleanup(held.stop)\n", "")) == [7], "never stopped"
    assert _unscoped(SETUP.replace("patch.dict(os.environ)", "patch.dict(other)")) == [8]
    assert _unscoped("with patch.dict(other):\n    os.environ['A'] = '1'\n") == [2]


def test_no_test_writes_the_environment_bare() -> None:
    found, unused = {}, {name: set(lines) for name, (lines, _why) in ALLOWED.items() if lines is not None}
    for path in sorted(TESTS.rglob("*.py")):
        name = path.relative_to(TESTS).as_posix()
        allowed = ALLOWED[name][0] if name in ALLOWED else set()
        if allowed is None:
            continue
        source = path.read_text(encoding="utf-8-sig")
        text = source.splitlines()
        for line in _unscoped(source):
            known = [entry for entry in allowed if entry in text[line - 1]]
            unused.get(name, set()).difference_update(known)
            if not known:
                found.setdefault(name, []).append(line)
    assert not found, (f"os.environ writes that outlive the test; use monkeypatch.setenv / delenv or "
                       f"patch.dict(os.environ), or list the line in ALLOWED with a reason: {found}")
    stale = {name: lines for name, lines in unused.items() if lines}
    assert not stale, f"ALLOWED lines that no longer write the environment (drop them): {stale}"
