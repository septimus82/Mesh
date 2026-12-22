"""A test never writes ``os.environ[...] = ...`` bare: it stays set for every test after it (TD3-T0a F5). Use
``monkeypatch.setenv`` or ``patch.dict(os.environ)``. Found by syntax, so strings (a script a test runs in a
subprocess) are not."""

from __future__ import annotations

import ast
import re
import unicodedata
from pathlib import Path

import pytest

pytestmark = pytest.mark.fast

TESTS = Path(__file__).parent

# file name -> why its bare writes are fine
ALLOWED = {
    "conftest.py": "the session fixtures own the environment and put it back",
    "_save_store_worker.py": "a subprocess worker: its environment dies with it",
    "_real_game.py": "MESH_REPO_ROOT, as run_game writes it; conftest's per-test undo clears the pin",
    "test_state_lifecycle_gpu.py": "puts MESH_REPO_ROOT back to the value it saw before (conftest undoes the pin)",
}
# unittest classes that set the variables under test in every test: their setUp holds ``patch.dict(os.environ)``
PATCHED_IN_SETUP = ("test_preset_header_toast.py", "test_preset_mode_toast.py", "test_shadowmask_enabled_toast.py",
                    "test_variant_d_first_input_toast.py")


def bare_environ_writes(source: str) -> list[int]:
    """The lines of ``os.environ[...] = ...`` (and ``+=``) in ``source``. A new form here needs _may_write widened too."""
    lines = []
    for node in ast.walk(ast.parse(source)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AugAssign) else []
        for target in targets:
            if (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Attribute)
                    and target.value.attr == "environ" and isinstance(target.value.value, ast.Name)
                    and target.value.value.id == "os"):
                lines.append(node.lineno)
    return lines


# os.environ then its "[", with only what may stand between two tokens there: blanks, a comment, a backslash or a ")".
_SUBSCRIPTS_ENVIRON = re.compile(r"environ(?:[\s\\)]|#[^\n]*\n)*\[")


def _may_write(source: str) -> bool:
    """Whether ``source`` can hold what bare_environ_writes finds, so it must be parsed (~20 of ~2,290 files). NFKC, as
    the parser reads identifiers. It knows only the finder's one form, ``environ[``: widen the finder (``.update``, an
    alias, ``from os import environ``) and this must be widened with it, or the new finds are skipped unseen."""
    return bool(_SUBSCRIPTS_ENVIRON.search(unicodedata.normalize("NFKC", source)))


def test_the_pre_check_flags_every_spelling_the_scan_finds() -> None:
    for source in ("os.environ['A'] = '1'", "os.environ ['A'] += '1'", "(os.environ)['A'] = '1'", "os.environ\\\n['A'] = '1'",
                   "((os.environ  # one [\n # two\n ))['A'] = '1'", "os.\uff45nviron['A'] = '1'"):
        assert bare_environ_writes(source) and _may_write(source), source
    assert not _may_write("dict(os.environ)\nx = ['A']")


def test_the_scan_finds_bare_writes_and_not_the_safe_forms() -> None:
    assert bare_environ_writes("import os\nos.environ['A'] = '1'\nos.environ['B'] += 'x'\n") == [2, 3]
    assert bare_environ_writes("import os\nmonkeypatch.setenv('A', '1')\nx = os.environ['A']\nd['A'] = 1\n"
                               "script = \"os.environ['A'] = '1'\"\n") == []


def test_no_test_writes_the_environment_bare() -> None:
    found = {}
    for path in sorted(TESTS.rglob("*.py")):
        if path.name in ALLOWED or path.name in PATCHED_IN_SETUP:
            continue
        source = path.read_text(encoding="utf-8-sig")
        if not _may_write(source):
            continue
        lines = bare_environ_writes(source)
        if lines:
            found[path.relative_to(TESTS).as_posix()] = lines
    unpatched = [name for name in PATCHED_IN_SETUP if "patch.dict(os.environ)" not in (TESTS / name).read_text("utf-8")]
    assert not unpatched, f"these set os.environ in their tests and must hold patch.dict(os.environ) in setUp: {unpatched}"
    assert not found, (f"bare os.environ[...] = writes outlive the test; use monkeypatch.setenv or "
                       f"patch.dict(os.environ), or allow the file in ALLOWED with a reason: {found}")
