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
