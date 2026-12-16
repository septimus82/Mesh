"""The game's own state files cannot be a creator-authored file (TD3-T1c, #917 owner rule D1/D2).

Player saves and runtime settings are out of the one-lock scope *provided* they cannot modify a file a creator authors
(scenes, worlds, prefabs, ``config.json``, packs, assets). This pins where each of them writes, with the real path
resolvers over a real project folder:

- ``save_manager`` and ``save_runtime``: ``<project>/saves/<slot>.json`` (and its ``.diagnostics`` sidecars and v2 backup
  beside it). A slot name keeps only letters, digits, ``_`` and ``-`` (``SaveManager.get_save_path``), so no slot name
  names another folder or file.
- ``user_settings.json``: the one fixed name at the project root (``runtime_settings_storage``).
- ``command_palette_state``, ``ai_history`` and ``editor_palette_thumbs``: under the project's ``.mesh/`` folder, which is
  engine state and git-ignored.

``MESH_SAVE_DIR``, ``MESH_RUNTIME_SETTINGS_PATH`` and ``MESH_COMMAND_PALETTE_STATE_PATH`` are the owner's and the tests'
own overrides: an environment, not something a project's content can set.
"""

from __future__ import annotations

import hashlib
import types
from pathlib import Path

import pytest

from engine import ai_history, command_palette_state, editor_palette_thumbs, runtime_settings_storage
from engine.save_manager import SaveManager
from engine.save_runtime import storage

pytestmark = pytest.mark.fast

AUTHORED = ("config.json", "scenes", "worlds", "packs", "assets", "prefabs.json", "mesh_index.json")


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for env in ("MESH_SAVE_DIR", "MESH_RUNTIME_SETTINGS_PATH", "MESH_COMMAND_PALETTE_STATE_PATH", "MESH_REPO_ROOT"):
        monkeypatch.delenv(env, raising=False)
    root = tmp_path / "game"
    (root / "scenes").mkdir(parents=True)
    (root / "config.json").write_bytes(b"{}\n")
    monkeypatch.chdir(root)
    monkeypatch.setenv("MESH_REPO_ROOT", str(root))
    return root.resolve()


def _inside(path: Path, folder: Path) -> bool:
    return path.resolve().is_relative_to(folder.resolve())


def test_a_slot_name_cannot_name_an_authored_file(project: Path) -> None:
    location = storage.resolve(project, {})
    assert location.save_dir == project / "saves"
    manager = SaveManager(types.SimpleNamespace(), save_dir=location.save_dir)
    for slot in ("../config.json", "..\\scenes\\a", "/etc/passwd", "C:\\x", "../../packs/p", "a/b", "scenes/room", ".."):
        path = manager.get_save_path(slot)
        assert path.parent == location.save_dir, slot
        assert path.suffix == ".json" and path.stem.replace("_", "").replace("-", "").isalnum(), slot


def test_settings_and_palette_and_history_and_thumbs_write_fixed_non_authored_names(project: Path) -> None:
    settings = runtime_settings_storage.resolve_runtime_settings_path(None)
    assert settings == project / "user_settings.json"
    assert settings.name not in AUTHORED
    mesh = project / ".mesh"
    assert command_palette_state.resolve_command_palette_state_path() == mesh / "command_palette_state.json"
    assert ai_history._history_file() == mesh / "ai_history.jsonl"
    key = hashlib.sha1(b"any|key").hexdigest()
    thumb = editor_palette_thumbs._thumb_path_for_key("any|key", repo_root=project)
    assert thumb == mesh / "cache" / "thumbs" / f"{key}.png"


def test_the_save_folder_and_the_mesh_folder_are_not_authored_folders(project: Path) -> None:
    saves, mesh = project / "saves", project / ".mesh"
    for authored in AUTHORED:
        assert not _inside(saves, project / authored) and not _inside(mesh, project / authored)
