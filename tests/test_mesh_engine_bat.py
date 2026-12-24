"""TD5-A3: ``Mesh Engine.bat``, what a person double-clicks. It starts Mesh without a console, so whatever stops Mesh
from starting has to be said before that: a missing package, one that can't be loaded, or no Python Mesh runs on.

Run for real by cmd, with stand-ins for ``py`` and ``pyw`` in the only folder on the PATH that has them (asserted before
each run): no real Python launcher is reached, nothing starts and no window opens. The stand-in runs the file's own
check code, with only the packages the test installs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
BAT = "Mesh Engine.bat"
SYSTEM32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
ALL = {"arcade": "", "jsonschema": "", "PIL": ""}
PACKAGES = '"arcade>=3,<4" "jsonschema>=4,<5" "pillow>=10,<12"'
WAIT = 120

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="a .bat file; the default lane runs this on Windows")

STAND_IN = '''\
import json, os, sys
from pathlib import Path
here, name = Path({here!r}), {name!r}
with open(here / (name + ".calls"), "a", encoding="utf-8") as calls:
    calls.write(json.dumps([sys.argv[1:], os.getcwd(), os.environ.get("PYTHONPATH")]) + "\\n")
packages = here / sys.argv[1].lstrip("-")
if not packages.is_dir():
    sys.exit(103)  # (what the real launcher answers for a Python that isn't installed)
if sys.argv[2] == "-c":
    sys.path[:] = [str(packages)] + [p for p in sys.path if "site-packages" not in p]
    exec(sys.argv[3], {{}})
'''


class Pc:
    """A PC with the Python launcher (``py``, ``pyw``) and these Pythons, each with its packages (name: its code)."""

    def __init__(self, tmp_path: Path, pythons: dict[str, dict[str, str]], launchers: tuple[str, ...] = ("py", "pyw")) -> None:
        from pip._vendor.distlib.scripts import ScriptMaker

        self.bin = tmp_path / "stand-ins"
        self.bin.mkdir()
        for version, packages in pythons.items():
            (self.bin / version).mkdir()
            for package, code in packages.items():
                (self.bin / version / f"{package}.py").write_text(code, encoding="utf-8")
        for name in launchers:
            script = tmp_path / f"{name}.py"
            script.write_text("#!python\n" + STAND_IN.format(here=str(self.bin), name=name), encoding="utf-8")
            maker = ScriptMaker(str(tmp_path), str(self.bin))
            maker.variants = {""}
            maker.make(script.name, {"gui": True})  # (an .exe without a console: ``start`` opens no window for it)
            (self.bin / f"{name}.exe").exists() or pytest.fail(f"no stand-in for {name}")
        self.launchers = launchers
        self.env = {"PATH": f"{self.bin};{SYSTEM32}", "PATHEXT": ".COM;.EXE;.BAT;.CMD", "SystemRoot": str(SYSTEM32.parent),
                    "TEMP": str(tmp_path), "TMP": str(tmp_path), "PYTHONPATH": r"C:\their own", "PYTHONIOENCODING": "utf-8"}

    def _cmd(self, line: str, cwd: Path) -> subprocess.CompletedProcess[str]:
        # /s with quotes around the line: as Explorer starts a .bat, whatever its path holds. No stdin: ``pause`` ends.
        return subprocess.run(f'"{SYSTEM32}\\cmd.exe" /d /s /c "{line}"', cwd=cwd, env=self.env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=WAIT,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def open(self, bat: Path, cwd: Path) -> tuple[int, str]:
        """Double-click ``bat``: its exit code and what its window says."""
        for name in ("py", "pyw"):
            found = self._cmd(f"where {name}", cwd).stdout.splitlines()
            assert found == ([str(self.bin / f"{name}.exe")] if name in self.launchers else []), "not only the stand-ins"
        done = self._cmd(f'"{bat}"', cwd)
        return done.returncode, done.stdout + done.stderr

    def calls(self, name: str, at_least: int = 0) -> list[Any]:
        """What the stand-in was started with (``at_least`` times: ``start`` doesn't wait for it)."""
        log, end = self.bin / f"{name}.calls", time.monotonic() + WAIT
        while True:
            lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
            if len(lines) >= at_least and (not at_least or log.read_text(encoding="utf-8").endswith("\n")):
                return [json.loads(line) for line in lines]
            assert time.monotonic() < end, f"{name} was not started: {lines}"
            time.sleep(0.05)


pytestmark = pytest.mark.integration


@windows_only
def test_with_python_3_13_and_everything_installed_mesh_starts_as_before(tmp_path: Path) -> None:
    pc = Pc(tmp_path, {"3.13": ALL, "3.11": ALL})
    assert pc.open(REPO / BAT, tmp_path) == (0, "")
    [[args, _, path]] = pc.calls("pyw", at_least=1)
    assert args == ["-3.13", "-m", "engine.launcher"] and path == f"{REPO}\\;C:\\their own"
    assert [args[:2] for args, *_ in pc.calls("py")] == [["-3.13", "-c"]]  # (one check, as before: no second wait)


@windows_only
@pytest.mark.parametrize(("gone", "said"), [("jsonschema", "jsonschema"), ("PIL", "pillow"), ("arcade", "arcade")])
def test_a_missing_package_is_named_with_how_to_install_it(tmp_path: Path, gone: str, said: str) -> None:
    pc = Pc(tmp_path, {"3.13": {name: code for name, code in ALL.items() if name != gone}})
    code, text = pc.open(REPO / BAT, tmp_path)
    assert code == 1 and f"Missing: {said}\n" in text, text
    assert "can't start with Python 3.13" in text and "To install what it needs, run:\n" in text
    assert f"  py -3.13 -m pip install {PACKAGES}\n" in text, text
    assert pc.calls("pyw") == []


@windows_only
def test_a_package_that_cant_be_loaded_is_said_with_its_error(tmp_path: Path) -> None:
    pc = Pc(tmp_path, {"3.13": {**ALL, "arcade": "raise ImportError('DLL load failed')"}})
    code, text = pc.open(REPO / BAT, tmp_path)
    assert code == 1 and "ImportError: DLL load failed" in text and "Missing:" not in text, text
    # (pip does nothing for a package that is there, damaged or not, unless it is told to)
    assert "To repair it, run:\n" in text and f"  py -3.13 -m pip install --force-reinstall {PACKAGES}\n" in text, text
    assert pc.calls("pyw") == []


@windows_only
@pytest.mark.parametrize(("pythons", "used"), [
    ({"3.11": ALL}, "3.11"), ({"3.12": ALL, "3.11": ALL}, "3.12"), ({"3.13": {}, "3.11": ALL}, "3.11"),
])
def test_another_supported_python_is_used(tmp_path: Path, pythons: dict[str, dict[str, str]], used: str) -> None:
    pc = Pc(tmp_path, pythons)
    assert pc.open(REPO / BAT, tmp_path) == (0, "")
    assert [args for args, *_ in pc.calls("pyw", at_least=1)] == [[f"-{used}", "-m", "engine.launcher"]]


@windows_only
def test_the_packages_are_asked_for_the_python_that_is_there(tmp_path: Path) -> None:
    code, text = Pc(tmp_path, {"3.11": {}}).open(REPO / BAT, tmp_path)
    assert code == 1 and "Missing: arcade, jsonschema, pillow\n" in text and "py -3.11 -m pip install" in text, text


@windows_only
@pytest.mark.parametrize("launchers", [("py", "pyw"), ()])
def test_without_a_supported_python_it_says_what_it_looked_for(tmp_path: Path, launchers: tuple[str, ...]) -> None:
    pc = Pc(tmp_path, {"3.10": ALL, "3.14": ALL}, launchers)
    code, text = pc.open(REPO / BAT, tmp_path)
    assert code == 1 and "needs Python 3.13, 3.12 or 3.11" in text and "https://www.python.org/downloads/" in text, text
    assert ("It asked the Python launcher (py) for each and found none." in text) == bool(launchers), text
    assert ("through the Python launcher (py), which it can't find." in text) == (not launchers), text
    assert "Missing:" not in text and "not recognized" not in text and pc.calls("pyw") == []


@windows_only
def test_without_pyw_it_starts_with_py(tmp_path: Path) -> None:
    pc = Pc(tmp_path, {"3.13": ALL}, ("py",))
    assert pc.open(REPO / BAT, tmp_path) == (0, "")
    assert pc.calls("py", at_least=2)[1][0] == ["-3.13", "-m", "engine.launcher"]


@windows_only
def test_from_another_folder_and_with_spaces_in_its_path(tmp_path: Path) -> None:
    folder, elsewhere = tmp_path / "My Games (new) & more", tmp_path / "some where"
    folder.mkdir()
    elsewhere.mkdir()
    shutil.copyfile(REPO / BAT, folder / BAT)
    pc = Pc(tmp_path, {"3.13": ALL})
    assert pc.open(folder / BAT, elsewhere) == (0, "")
    assert pc.calls("pyw", at_least=1) == [[["-3.13", "-m", "engine.launcher"], str(elsewhere), f"{folder}\\;C:\\their own"]]


def test_it_checks_and_installs_exactly_what_mesh_declares() -> None:
    declared = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"]
    text = (REPO / BAT).read_text(encoding="utf-8")
    assert " ".join(f'"{spec}"' for spec in declared) == PACKAGES
    assert text.count("-m pip install") == text.count(PACKAGES) == 2
    assert [spec.split(">")[0] for spec in declared] == ["arcade", "jsonschema", "pillow"]  # (what the .bat's check names)
