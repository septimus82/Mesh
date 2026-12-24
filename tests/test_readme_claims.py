"""What the README, the user guide and the index of documents name exists: start room, save files, logs, commands, options,
files, docs (TD5 B1). The index, docs/README.md, holds every document, and says which are historical (TD5 B2).

The README is the public front page, and nothing checked it: it named a start room the game doesn't start in and save files
the game doesn't write, and one code block was never closed.

Checked, on each page: code blocks are closed; relative links and their headings; the files, folders and branch named in
code; a room named as the start room; the quick save's file, the log names and the log folder; `mesh` commands with their
options and templates; that the module of a `python -m` command exists; the extras and packages of `python -m pip install`.
In the README also Mesh's version and its packages. In the index: every document in the root and in docs/ is there once,
with its line, and the historical ones, and only those, say so on top.

Not checked: `git`, `py`, `cd`, `python3` and pip's own words, keys, web addresses, and what the sentences around them say, and whether a
document the index calls current is.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shlex
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from engine import user_dir_guard
from engine.project_templates import list_templates
from engine.save_manager import SaveManager
from engine.version import ENGINE_VERSION
from mesh_cli import create_parser

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[1]
INDEX = "docs/README.md"
PAGES = ("README.md", "docs/user_guide.md", INDEX)
PATH = re.compile(r"[\w.%-]+(?:/[\w.<>%-]+)+|[\w-]+\.(?:md|json|py|bat|toml|yml)\b")


def _split(page: str) -> tuple[list[str], str]:
    """The page's code blocks, and the rest of it. Fails on a block that is never closed."""
    blocks: list[str] = []
    prose: list[str] = []
    block: list[str] | None = None
    for number, line in enumerate((ROOT / page).read_text(encoding="utf-8").splitlines(), 1):
        fence = re.match(r"\s*```(.*)", line)
        if fence is None:
            (prose if block is None else block).append(line)
        elif block is None:
            block, opened = [], number
        else:
            assert not fence[1].strip(), f"{page}: the code block opened on line {opened} is still open on line {number}"
            blocks.append("\n".join(ln.strip() for ln in block))
            block = None
    assert block is None, f"{page}: the code block opened on line {opened} is never closed"
    return blocks, "\n".join(prose)


def _code(page: str) -> tuple[list[str], list[str]]:
    """The commands in the page's code blocks, a line each, and its inline `code`."""
    blocks, prose = _split(page)
    lines = [ln for b in blocks for ln in b.splitlines() if ln and not ln.startswith("#")]
    return lines, [" ".join(span.split()) for span in re.findall(r"`([^`]+)`", prose)]


def _slugs(page: Path) -> set[str]:
    """The anchors GitHub gives the page's headings."""
    headings = re.findall(r"^#+ (.+)$", page.read_text(encoding="utf-8"), re.M)
    return {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in headings}


@pytest.mark.parametrize("page", PAGES)
def test_code_blocks_are_closed(page: str) -> None:
    _split(page)


@pytest.mark.parametrize("page", PAGES)
def test_links_lead_somewhere(page: str) -> None:
    for link in re.findall(r"\]\(([^)]+)\)", _split(page)[1]):
        if link.startswith("https://"):
            continue
        name, _, anchor = link.partition("#")
        target = (ROOT / page).parent / name if name else ROOT / page
        assert target.exists(), f"{page} links to {link}, which doesn't exist"
        assert not anchor or anchor in _slugs(target), f"{page} links to {link}: no such heading"


@pytest.mark.parametrize("page", PAGES)
def test_named_files_exist(page: str) -> None:
    """In code, a path is in this repository, or a place the reader's own Mesh makes: checked where it is made."""
    lines, spans = _code(page)
    branches = re.search(r"push:\n(?:.*\n){0,4}?\s+branches: \[([^\]]+)\]", (ROOT / ".github/workflows/ci.yml").read_text("utf-8"))
    assert branches is not None
    export = create_parser().parse_args(["export", "build"]).out
    for text in lines + spans:
        if (ROOT / text).exists() or "://" in text:  # (a whole name, with its spaces)
            continue
        for path in PATH.findall(text.replace("\\", "/")):
            made = path.removeprefix("Mesh/")
            if made.startswith((".venv/", "saves/", "%APPDATA%/")) or path in (export, *branches[1].split(", ")):
                continue
            assert (ROOT / path).exists(), f"{page} names {path}, which doesn't exist: {text}"


@pytest.mark.parametrize("page", PAGES)
def test_a_named_start_room_is_the_one_the_game_starts_in(page: str) -> None:
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    for sentence in re.split(r"(?<=\.)\s", _split(page)[1]):
        if "start" in sentence:
            for room in re.findall(r"`([^`]*scenes/[^`]*\.json)`", sentence):
                assert room == config["start_scene"], f"{page} says the game starts in {room}: it starts in {config['start_scene']}"


@pytest.mark.parametrize("page", PAGES)
def test_named_saves_and_logs_are_the_ones_mesh_writes(page: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    lines, spans = _code(page)
    window: Any = SimpleNamespace()  # (only its paths are asked for)
    quick = SaveManager(window, tmp_path / "saves").get_save_path("quicksave").relative_to(tmp_path).as_posix()
    logs = "".join((ROOT / "engine" / name).read_text(encoding="utf-8") for name in ("launcher.py", "startup_errors.py"))
    monkeypatch.setattr(user_dir_guard, "require_override", lambda *_: None)
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.delenv("MESH_USER_DIR", raising=False)
    monkeypatch.setenv("APPDATA", "%APPDATA%")
    log_folder = (user_dir_guard.user_data_dir() / "logs").as_posix()
    for text in lines + spans:
        for path in PATH.findall(text.replace("\\", "/")):
            assert not path.startswith("saves/") or path == quick, f"{page} names {path}: a quick save is {quick}"
            assert not path.startswith("%APPDATA%/") or path == log_folder, f"{page} names {path}: the logs are in {log_folder}"
        if text.endswith(".log"):
            assert text in logs, f"{page} names the log {text}: Mesh writes none called that"


@pytest.mark.parametrize("page", PAGES)
def test_commands_and_their_options_exist(page: str, capsys: pytest.CaptureFixture[str]) -> None:
    lines, spans = _code(page)
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    packages = {re.split(r"[<>=]", d)[0] for d in project["dependencies"]}
    parser = create_parser()
    commands = lines + [s for s in spans if s.split(" ")[0] in ("mesh", "python")]
    # (`--template adventure` on its own: an option of `mesh new`, or a part of a command shown in a block)
    commands += [f"mesh new my_game {s}" for s in spans if s.startswith("--") and not any(s in ln for ln in lines)]
    for command in commands:
        words = shlex.split(command.partition("  #")[0].replace("\\", "/"))
        words = ["mesh", *words[3:]] if words[:3] == ["python", "-m", "mesh_cli"] else words
        words = ["mesh", *words[2:]] if words[:2] == ["python", "mesh_cli.py"] else words
        if words[0] == "mesh" and len(words) > 1:
            try:
                args = parser.parse_args(words[1:])
            except SystemExit as stop:  # (0: --help, --help-all)
                assert not stop.code, f"{page}: `{command}` is refused: {capsys.readouterr().err}"
                continue
            if words[1] == "new":
                assert args.template in {t.id for t in list_templates()}, f"{page}: `{command}`: no such template"
        elif words[:2] == ["python", "-m"]:
            assert importlib.util.find_spec(words[2]), f"{page}: `{command}`: no module {words[2]}"
            if words[2:4] == ["pip", "install"]:
                extras = re.findall(r"\.\[(\w+)\]", command)
                assert set(extras) <= set(project["optional-dependencies"]), f"{page}: `{command}`: no such extra"
                assert "-e" in words or packages <= set(words), f"{page}: `{command}` doesn't install all of {packages}"


def test_the_readme_says_which_version_and_packages() -> None:
    text = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
    assert f"The version is {ENGINE_VERSION} " in text, "the README's version isn't engine/version.py's"
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    for dependency in project["dependencies"]:
        assert f"`{re.split(r'[<>=]', dependency)[0]}`" in text, f"the README doesn't name {dependency}"


def _indexed() -> list[tuple[str, str, str]]:
    """The index's entries: the group (its heading), the path from the root (a folder's ends in "/"), and what it is for."""
    entries = []
    for part in re.split(r"^## ", (ROOT / INDEX).read_text(encoding="utf-8"), flags=re.M)[1:]:
        for link, purpose in re.findall(r"^- \[[^\]]+\]\(([^)#]+)\)(.*)", part, re.M):
            path = (ROOT / "docs" / link).resolve().relative_to(ROOT).as_posix()
            entries.append((part.split("\n")[0].strip(), path + "/" * link.endswith("/"), purpose))
    return entries


def _documents() -> set[str]:
    """The root's .md files, and docs/'s own files and folders. Only what git tracks, where there is git: people keep notes of
    their own beside them."""
    listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, encoding="utf-8")
    names = listed.stdout.split("\0") if listed.returncode == 0 else [
        p.relative_to(ROOT).as_posix() for p in [*ROOT.glob("*.md"), *(ROOT / "docs").rglob("*")] if p.is_file()]
    return {n for n in names if "/" not in n and n.endswith(".md")} | {
        "/".join(n.split("/")[:2]) + "/" * (n.count("/") > 1) for n in names if n.startswith("docs/") and n != INDEX}


def test_the_index_lists_every_document_once() -> None:  # (that a listed one exists: test_links_lead_somewhere)
    paths = [path for _group, path, _purpose in _indexed()]
    assert sorted(paths) == sorted(set(paths)), f"{INDEX} lists a document twice"
    assert not (missing := _documents() - set(paths)), f"{INDEX} has no line for {sorted(missing)}: add it to the group it belongs to"
    assert not (bare := [path for _group, path, purpose in _indexed() if len(purpose) < 10]), f"{INDEX} doesn't say what {bare} are for"


def test_the_historical_documents_say_so_on_top_and_no_other_does() -> None:
    historical = {path for group, path, _purpose in _indexed() if group == "Historical"}
    assert historical, f"{INDEX} has no historical documents: its groups were renamed?"
    for path in sorted(p for p in _documents() if p.endswith(".md")):
        first = (ROOT / path).read_text(encoding="utf-8-sig").split("\n")[0]
        marked = re.match(r"> \*\*Historical since \d{4}-\d\d-\d\d\.\*\* \S", first) is not None
        assert marked == (path in historical), (
            f"{path} starts with {first!r}; {INDEX} {'calls' if path in historical else 'does not call'} it historical. "
            "A historical document's first line is `> **Historical since YYYY-MM-DD.** ` and what to read instead")
