"""An exported game keeps the keys its player chose in the player's own folder: a real export, on its own engine in its own
process (hidden, silent, both asserted there), its installation not writable. The rules one at a time:
tests/test_controls_page.py."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import engine.optional_arcade as optional_arcade
from tests.test_f6_exported_game import DRIVER, HIDDEN, _in_folder
from tooling.installed_product_check import read_only, tree_digest

pytestmark = [pytest.mark.e2e,
              pytest.mark.skipif(not optional_arcade.has_arcade(), reason="needs real arcade (a hidden window)")]

KEY = optional_arcade.arcade.key


@pytest.fixture(scope="module", name="bundle")
def _bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    from mesh_cli.main import main as mesh

    base = tmp_path_factory.mktemp("exported")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        assert mesh(["new", "game", "--template", "starter", "--dest", str(base)]) == 0
        with _in_folder(base / "game"):
            assert mesh(["export", "build", "--deterministic"]) == 0
    return base / "game" / "dist" / "bundle"


def _play(bundle: Path, home: Path, choice: str) -> dict[str, Any]:
    """The game started, Settings, Controls, ``choice`` (see the driver), and closed again."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("MESH_") and k != "PYTHONPATH"}
    env |= {var: str(home) for var in ("APPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "MESH_USER_DATA_HOME")}
    env["MESH_USER_DIR"] = str(home / "Mesh")
    home.mkdir(exist_ok=True)
    proc = subprocess.run([sys.executable, "-I", "-B", str(DRIVER), str(bundle), str(HIDDEN), choice], cwd=home,
                          env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=420)
    line = next((x for x in reversed(proc.stdout.splitlines()) if x.startswith("MESH-KEYS ")), None)
    assert line is not None, f"the game crashed (exit {proc.returncode}):\n{(proc.stdout + proc.stderr)[-4000:]}"
    facts: dict[str, Any] = json.loads(line[len("MESH-KEYS "):])
    assert "error" not in facts, facts["error"]
    assert str(bundle) in facts["engine"] and facts["hidden"] and facts["page"] == "controls"
    return facts


def _keys_file(home: Path) -> Path:
    (found,) = home.glob("MeshMind Studios/*/keys.json")
    return found


def test_the_keys_are_kept_though_the_installation_cant_be_written(bundle: Path, tmp_path: Path) -> None:
    before, home = tree_digest(bundle), tmp_path / "player"
    with read_only(bundle):
        changed = _play(bundle, home, "F")
        assert (changed["at_start"], changed["now"], changed["note"]) == ([KEY.SPACE], [KEY.F], "Attack is now F.")
        assert json.loads(_keys_file(home).read_text(encoding="utf-8")) == {"keybinds": {"attack": KEY.F}}
        assert _play(bundle, home, "look")["at_start"] == [KEY.F]
        assert _play(bundle, tmp_path / "another", "look")["at_start"] == [KEY.SPACE], "each player has his own"
    assert tree_digest(bundle) == before


def test_keys_an_older_export_kept_in_its_installation_still_count(bundle: Path, tmp_path: Path) -> None:
    old, home = bundle / "artifacts" / "settings.json", tmp_path / "player"
    old.parent.mkdir()
    old.write_text(json.dumps({"keybinds": {"attack": KEY.K}, "sfx_volume": 1.0, "music_volume": 1.0}), encoding="utf-8")
    was = old.read_bytes()
    put_back = _play(bundle, home, "own")
    assert (put_back["at_start"], put_back["now"]) == ([KEY.K], [KEY.SPACE])
    assert json.loads(_keys_file(home).read_text(encoding="utf-8")) == {"keybinds": {}}
    assert _play(bundle, home, "look")["at_start"] == [KEY.SPACE] and old.read_bytes() == was
