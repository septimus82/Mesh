"""The content roots of a pinned project are not looked up again for every path, and still change whenever they did: another
config pinned, roots set, caches reset, the config's folder edited, a link on the way retargeted, nothing pinned."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any, Iterator

import pytest

from engine import paths
from engine.config import EngineConfig, load_config

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("MESH_REPO_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    paths.reset_path_caches()
    yield
    paths.reset_path_caches()


def project(folder: Path, roots: str = '["."]') -> Path:
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(f'{{"content_roots": {roots}}}', encoding="utf-8")
    (folder / "a.txt").write_text(folder.name, encoding="utf-8")
    return folder.resolve()


def pin(folder: Path) -> EngineConfig:
    config = load_config(str(folder / "config.json"))
    paths.pin_config(config)
    return config


def count_resolves(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    original = Path.resolve

    def resolve(self: Path, *args: Any, **kwargs: Any) -> Path:
        seen.append(str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    return seen


def test_a_plainly_pinned_project_is_looked_up_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = project(tmp_path / "game")
    pin(root)
    roots = [paths.get_content_roots() for _ in range(2)][-1]
    seen = count_resolves(monkeypatch)
    for _ in range(50):
        assert paths.resolve_path("a.txt") == root / "a.txt"
        assert paths.get_content_roots() is roots
    assert not seen  # (before: three a call)


def test_whether_a_file_exists_is_asked_every_time(tmp_path: Path) -> None:
    one, two = project(tmp_path / "game" / "one"), project(tmp_path / "game" / "two")
    (tmp_path / "game" / "config.json").write_text('{"content_roots": ["one", "two"]}', encoding="utf-8")
    pin((tmp_path / "game").resolve())
    for _ in range(3):
        assert paths.resolve_path("a.txt") == one / "a.txt"
    (one / "a.txt").unlink()
    assert paths.resolve_path("a.txt") == two / "a.txt"
    (one / "a.txt").write_text("back", encoding="utf-8")
    assert paths.resolve_path("a.txt") == one / "a.txt"


def test_another_config_pinned_set_roots_and_reset_are_seen_at_once(tmp_path: Path) -> None:
    a, b, c = (project(tmp_path / name) for name in "abc")
    config = pin(a)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a]
    pin(b)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [b]
    paths.set_content_roots([c])
    assert paths.get_content_roots() == [c]
    paths.set_content_roots([])
    assert paths.get_content_roots() == []
    paths.pin_config(config)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a]
    paths.reset_path_caches()
    os.chdir(b)
    assert paths.get_content_roots() == [b]


def test_a_pinned_configs_folder_or_path_edited_in_place_is_seen(tmp_path: Path) -> None:
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    config: Any = pin(a)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a]
    config._config_base_dir = str(b)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [b]
    config.content_roots = ["elsewhere"]
    config._config_path = str(b / "other.json")  # (a path of another: worked out again, as before)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [b / "elsewhere"]


def test_the_same_config_pinned_again_is_read_again(tmp_path: Path) -> None:
    a = project(tmp_path / "a")
    config = pin(a)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a]
    config.content_roots = ["elsewhere"]
    assert paths.get_content_roots() == [a]  # (edited in place: not until it is pinned, as before)
    paths.pin_config(config)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a / "elsewhere"]


def test_the_modules_state_set_directly_is_seen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """(As tests of other modules do.)"""
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    pin(a)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a]
    with monkeypatch.context() as patch:
        patch.setattr(paths, "_CACHED_CONFIG", load_config(str(b / "config.json")))
        assert paths.get_content_roots() == [b]
        assert paths.get_content_roots() == [b]
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a]
    monkeypatch.setattr(paths, "_CONFIG_PINNED", False)
    os.chdir(b)
    assert paths.get_content_roots() == [b]


def test_with_nothing_pinned_the_current_folder_decides_every_time(tmp_path: Path) -> None:
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    for folder in (a, b, a):
        os.chdir(folder)
        for _ in range(3):
            assert paths.get_content_roots() == [folder] and paths.resolve_path("a.txt") == folder / "a.txt"


def test_a_relative_config_follows_the_current_folder(tmp_path: Path) -> None:
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    os.chdir(a)
    paths.pin_config(load_config("config.json"))
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a]
    os.chdir(b)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [b]


def _link(link: Path, target: Path) -> None:
    if sys.platform == "win32":
        import _winapi  # noqa: PLC0415

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def test_a_project_reached_through_a_link_follows_the_link(tmp_path: Path) -> None:
    a, b = project(tmp_path / "a"), project(tmp_path / "b")
    link = tmp_path / "link"
    _link(link, a)
    config = load_config(str(link / "config.json"))
    paths.pin_config(config)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [a]
    link.rmdir() if sys.platform == "win32" else link.unlink()
    _link(link, b)
    assert paths.get_content_roots() == [b] and paths.resolve_path("a.txt").read_text(encoding="utf-8") == "b"


def test_a_project_folder_that_becomes_a_link_still_reads_the_same_files_and_holds_the_same(tmp_path: Path) -> None:
    """What is new: the roots keep the folder's own spelling (through the link, to the same files as before); what lies
    inside them is asked of the folders as they are."""
    game, other = project(tmp_path / "game"), project(tmp_path / "other")
    (tmp_path / "outside.txt").write_text("x", encoding="utf-8")
    pin(game)
    assert [paths.get_content_roots() for _ in range(3)][-1] == [game]
    shutil.move(str(game), str(tmp_path / "moved"))
    _link(game, other)
    found = paths.resolve_path("a.txt")
    assert found.read_text(encoding="utf-8") == "other"
    assert paths.is_path_under_content_roots(found) and paths.is_path_under_content_roots(other / "a.txt")
    assert not paths.is_path_under_content_roots(tmp_path / "moved" / "a.txt")
    assert not paths.is_path_under_content_roots(tmp_path / "outside.txt")
