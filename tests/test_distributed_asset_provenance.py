"""Nothing Mesh distributes is AI-generated, and nothing ships without a provenance entry (owner decision D6,
2026-11-22; docs/asset_licensing.md).

The records are the existing ones: assets/NOTICE.md's table (one row per bundled file or pattern: files, what and
where from, licence), the starter kit's PROVENANCE.md table and its catalog.json. A generated file names its generator
in its provenance record; this check refuses any such record among the distributed files, any allow-listed file
(pyproject.toml's [tool.setuptools.data-files]) without a NOTICE row, and any starter-kit file not on the allow-list.
Development assets made with PixelLab live in a separate private project, never here.

TD5 D1: the same holds for every picture, model, font, music and sound file in the repository, not only the
distributed ones, except docs/ (assets/NOTICE.md says what its pictures are) and test data. tooling/'s own files are
recorded in tooling/hd2d_assets/PROVENANCE.md. A record names a file, not its content: another picture saved under a
recorded name passes here, except for the ones tooling/make_sample_sprites.py draws, which are compared with it.
"""

from __future__ import annotations

import fnmatch
import io
import json
import posixpath
import random
import re
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from tooling import make_sample_sprites
from tooling.installed_product_check import allow_list

pytestmark = [pytest.mark.fast]

REPO = Path(__file__).resolve().parents[1]
KIT = "assets/hd2d_starter"
AI_GENERATOR = re.compile(
    r"pixel\s*lab|\bai[- ]generated|generated (?:by|with|using) (?:an? )?(?:ai|generative)\b|generative ai"
    r"|stable[- ]diffusion|midjourney|dall[- ]?e\b|open ?rail",
    re.IGNORECASE,
)
TOOLING_RECORD = "tooling/hd2d_assets/PROVENANCE.md"
# The formats that can be plain text, which git doesn't call binary.
TEXT_FORMATS = {".svg", ".gltf", ".obj", ".dae", ".stl", ".ply", ".fbx", ".bdf", ".ppm", ".xpm"}
# The records name each file, so a new one needs a record of its own. Only these rows speak for a folder: the starter
# kit (its files are named in the allow-list, which ``refusals`` checks) and the 108 icons (``stray_icons``).
FOLDER_ROWS = {"assets/hd2d_starter/**", "assets/icons/*.png", "assets/icons/lucide/*.svg"}
ICONS = "assets/icons/"


def notice_rows(text: str) -> list[tuple[list[str], str]]:
    """(file patterns, the row's other cells) for each table row of a NOTICE.md. A bare name in the files cell is in
    the folder of the path before it (``assets/sprites/a.png``, ``b.png``)."""
    rows = []
    for line in text.splitlines():
        if not line.startswith("| `"):
            continue
        files, _, rest = line.strip().strip("|").partition("|")
        folder, patterns = "", []
        for token in re.findall(r"`([^`]+)`", files):
            if "/" in token:
                folder = token.rsplit("/", 1)[0] + "/"
                patterns.append(token)
            else:
                patterns.append(folder + token)
        rows.append((patterns, rest))
    return rows


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def refusals(notice: str, allowed: list[str], kit_files: Iterable[str], kit_provenance: str,
             catalog: Any) -> list[str]:
    """Why these distributed files and records may not ship; empty when they may."""
    rows = notice_rows(notice)
    found = [f"{f}: bundled without a row in assets/NOTICE.md" for f in allowed
             if not any(fnmatch.fnmatchcase(f, p) for patterns, _ in rows for p in patterns)]
    found += [f"{f}: in the starter kit but not on the allow-list" for f in sorted(set(kit_files) - set(allowed))]
    found += [f"assets/NOTICE.md row {patterns}: names an AI generator" for patterns, rest in rows
              if AI_GENERATOR.search(rest)]
    found += [f"{KIT}/PROVENANCE.md: names an AI generator: {line.strip()[:80]}"
              for line in kit_provenance.splitlines() if line.startswith("|") and AI_GENERATOR.search(line)]
    found += [f"{KIT}/catalog.json: names an AI generator: {s[:80]}" for s in _strings(catalog) if AI_GENERATOR.search(s)]
    return found


def _tree() -> tuple[str, list[str], list[str], str, Any]:
    kit_files = [p.relative_to(REPO).as_posix() for p in (REPO / KIT).rglob("*") if p.is_file()]
    return ((REPO / "assets/NOTICE.md").read_text(encoding="utf-8"), allow_list(), kit_files,
            (REPO / KIT / "PROVENANCE.md").read_text(encoding="utf-8"),
            json.loads((REPO / KIT / "catalog.json").read_text(encoding="utf-8")))


def test_nothing_distributed_is_ai_generated_or_without_provenance() -> None:
    notice, allowed, kit_files, kit_provenance, catalog = _tree()
    assert allowed and kit_files and notice_rows(notice)
    assert refusals(notice, allowed, kit_files, kit_provenance, catalog) == []


def test_the_guard_refuses_generated_unlisted_and_stray_files() -> None:
    notice, allowed, kit_files, kit_provenance, catalog = _tree()
    generated = notice + "\n| `assets/sprites/knight.png` | Generated with PixelLab (create-image-pixflux) | Owner's |\n"
    assert refusals(generated, allowed + ["assets/sprites/knight.png"], kit_files, kit_provenance, catalog) == [
        "assets/NOTICE.md row ['assets/sprites/knight.png']: names an AI generator"]
    assert refusals(notice, allowed + ["assets/sprites/knight.png"], kit_files, kit_provenance, catalog) == [
        "assets/sprites/knight.png: bundled without a row in assets/NOTICE.md"]
    assert refusals(notice, allowed, [*kit_files, f"{KIT}/textures/moss.png"], kit_provenance, catalog) == [
        f"{KIT}/textures/moss.png: in the starter kit but not on the allow-list"]
    row = "| `textures/moss.png` | AI-generated texture, hand-edited |"
    assert refusals(notice, allowed, kit_files, kit_provenance + row + "\n", catalog) == [
        f"{KIT}/PROVENANCE.md: names an AI generator: {row}"]
    marked = {**catalog, "models": [{**catalog["models"][0], "generator": "PixelLab v2 API"}]}
    assert refusals(notice, allowed, kit_files, kit_provenance, marked) == [
        f"{KIT}/catalog.json: names an AI generator: PixelLab v2 API"]
    assert not AI_GENERATOR.search("drawn in code with PIL; made by Mesh's own scripts; pixel textures; detail")


def media_files() -> list[str]:
    """Every tracked binary, picture and model outside docs/ and tests/."""
    listing = subprocess.run(["git", "ls-files", "--eol", "-z"], cwd=REPO, capture_output=True, encoding="utf-8",
                             check=True).stdout
    found = []
    for entry in filter(None, listing.split("\0")):
        info, _, path = entry.partition("\t")
        binary = info.startswith("i/-text")
        if (binary or Path(path).suffix.lower() in TEXT_FORMATS) and not path.startswith(("docs/", "tests/")):
            found.append(path)
    return found


def repository_rows() -> list[tuple[list[str], str]]:
    """The rows of both records, their file patterns written from the repository's root."""
    rows = notice_rows((REPO / "assets/NOTICE.md").read_text(encoding="utf-8"))
    folder = posixpath.dirname(TOOLING_RECORD)
    for patterns, rest in notice_rows((REPO / TOOLING_RECORD).read_text(encoding="utf-8")):
        rows.append(([posixpath.normpath(posixpath.join(folder, p)) for p in patterns], rest))
    return rows


def unrecorded(files: Iterable[str], rows: list[tuple[list[str], str]]) -> list[str]:
    return [f for f in files if not any(fnmatch.fnmatchcase(f, p) for patterns, _ in rows for p in patterns)]


def stray_icons(files: Iterable[str], texts: Mapping[str, str]) -> list[str]:
    """The files in the icons' folder that aren't Lucide's: an SVG without Lucide's own licence line, or a picture that
    isn't one of those SVGs at 16 or 32 px (tooling/make_icons.py). ``texts``: each SVG's content."""
    lucide = [Path(f).stem for f, text in texts.items() if "@license lucide-static" in text]
    theirs = {ICONS + name for n in lucide for name in (f"lucide/{n}.svg", f"{n}_16.png", f"{n}_32.png")}
    return [f for f in files if f.startswith(ICONS) and f not in theirs]


def _icon_texts(files: Iterable[str]) -> dict[str, str]:
    return {f: (REPO / f).read_text(encoding="utf-8") for f in files if f.startswith(ICONS) and f.endswith(".svg")}


def test_every_picture_model_and_sound_in_the_repository_has_a_recorded_origin() -> None:
    files, rows = media_files(), repository_rows()
    assert {".png", ".glb", ".wav", ".svg"} <= {Path(f).suffix for f in files}
    assert unrecorded(files, rows) == []
    folders = {p for patterns, _ in rows for p in patterns if "*" in p and any(fnmatch.fnmatchcase(f, p) for f in files)}
    assert folders == FOLDER_ROWS, "name the files in the record"
    assert stray_icons(files, _icon_texts(files)) == []
    generated = [patterns for patterns, rest in rows if AI_GENERATOR.search(rest)]
    assert generated == [], "no generated file is in this public repository (D6)"


def test_a_file_nobody_recorded_is_named() -> None:
    rows = repository_rows()
    strays = ["assets/sprites/knight.png", "assets/sounds/bell.wav", "assets/music/tavern.ogg", "assets/fonts/title.ttf",
              "packs/core_regions/assets/tree.glb", "tooling/hd2d_assets/barn.glb", "tooling/hd2d_lab/assets/moss.png",
              "assets/templates/puzzle.png", "assets/branding/logo.png", "tooling/hd2d_assets/textures/moss.png"]
    assert unrecorded(["assets/sprites/goblin.png", *strays], rows) == strays
    svgs = {"assets/icons/lucide/box.svg": "<!-- @license lucide-static v1 -->", "assets/icons/lucide/mine.svg": "<svg/>"}
    icons = [*svgs, "assets/icons/box_16.png", "assets/icons/box.png", "assets/icons/box_64.png", "assets/icons/logo_16.png"]
    assert stray_icons(icons, svgs) == ["assets/icons/lucide/mine.svg", "assets/icons/box.png", "assets/icons/box_64.png",
                                        "assets/icons/logo_16.png"]


def test_the_sample_pictures_are_what_their_script_draws() -> None:
    """Byte for byte, on every system: the script packs its PNGs itself."""
    drawn = make_sample_sprites.pictures()
    assert len(drawn) == 6
    for name, data in drawn.items():
        assert (REPO / "assets" / name).read_bytes() == data, f"{name}: run tooling/make_sample_sprites.py"
    noise = random.Random(5)
    pixels = b"".join(bytes([noise.randrange(256)]) * noise.randrange(1, 600) for _ in range(200))
    picture = Image.frombytes("RGBA", (64, 128), pixels[:64 * 128 * 4])
    with Image.open(io.BytesIO(make_sample_sprites.png_bytes(picture))) as read:
        assert (read.mode, read.size, read.tobytes()) == ("RGBA", picture.size, picture.tobytes())
