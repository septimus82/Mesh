"""S12 item 5 (S2, P3): a pack whose manifest.json is JSON but not an object (``[]``, a string) stopped the window from
starting: ``load_pack`` read it with ``.get`` (AttributeError out of ``GameWindow.__init__``'s effect-preset build).
It is now read as an unreadable manifest, as a parse error is: said, naming the pack's manifest, and the folder is
the pack (its content still found)."""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.content_packs import discover_packs, load_pack

pytestmark = pytest.mark.fast


@pytest.mark.parametrize("text", ["[]", '"core"', "5", "null"])
def test_a_manifest_that_isnt_an_object_is_reported_and_the_folder_is_the_pack(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str) -> None:
    pack = tmp_path / "packs" / "broken"
    pack.mkdir(parents=True)
    (pack / "manifest.json").write_text(text, encoding="utf-8")
    good = tmp_path / "packs" / "good"
    good.mkdir()
    (good / "manifest.json").write_text('{"id": "good", "type": "core"}', encoding="utf-8")

    loaded = load_pack(pack)
    out = capsys.readouterr().out
    assert (loaded.id, loaded.is_implicit) == ("broken", True)
    assert "[Mesh][Packs] Error parsing manifest at" in out and str(pack / "manifest.json") in out
    assert "isn't a JSON object" in out

    assert {p.id for p in discover_packs([tmp_path])} == {tmp_path.name, "broken", "good"}


@pytest.mark.parametrize("text", ["[]", "{not json"])
def test_an_unreadable_manifest_is_recorded_for_studio_and_the_debug_snapshot(tmp_path: Path, text: str) -> None:
    """#904 review: the console line alone was the only report. Now it is a caught error at its site, naming the
    pack and its manifest (Studio's play-test counts and the debug snapshot read these)."""
    from engine.swallowed_exceptions import read_sites

    pack = tmp_path / "broken"
    pack.mkdir()
    (pack / "manifest.json").write_text(text, encoding="utf-8")
    before = read_sites().get("engine.content_packs.load_pack")
    assert load_pack(pack).is_implicit
    site = read_sites()["engine.content_packs.load_pack"]
    assert site.count == (before.count if before else 0) + 1
    assert "pack 'broken'" in site.last_message and str(pack / "manifest.json") in site.last_message
