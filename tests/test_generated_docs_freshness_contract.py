from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import mesh_cli
from engine.tooling import docs_command, project_index
from engine.tooling.generate_docs import DOC_FILENAMES

pytestmark = pytest.mark.fast

REPO = Path(__file__).resolve().parents[1]
GENERATED = "docs/generated"
# what writes each set of committed pages; with --verify it compares instead (exit 1 when they differ)
WRITERS = {
    "python -m mesh_cli docs": lambda: mesh_cli.main(["docs", "--verify"]),
    "python -m mesh_cli.docs_pages": lambda: docs_command.main(["--verify"], mesh_cli.create_parser()),
    f"python -m mesh_cli cli-snapshot --out {GENERATED}/cli_snapshot.json":
        lambda: mesh_cli.main(["cli-snapshot", "--verify", "--out", f"{GENERATED}/cli_snapshot.json"]),
    f"python -m mesh_cli plan schema --out {GENERATED}/plan_schema.json":
        lambda: mesh_cli.main(["plan", "schema", "--verify", "--out", f"{GENERATED}/plan_schema.json"]),
}


@pytest.fixture
def only_scenes_git_tracks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """docs/scenes.md lists every scene in scenes/, so a person's own one there, not committed, made the committed page look
    stale: the comparison leaves those out. Returns them (none known without git)."""
    listed = subprocess.run(["git", "ls-files", "-z", "--", "scenes"], cwd=REPO, capture_output=True, encoding="utf-8")
    tracked = {REPO / name for name in listed.stdout.split("\0") if name}
    discover, own = project_index._discover_scene_files, []

    def committed(root: Path) -> list[Path]:
        found = discover(root)
        if listed.returncode == 0:
            own.extend(path.as_posix() for path in found if REPO / path not in tracked)
        return [path for path in found if path.as_posix() not in own]

    monkeypatch.setattr(project_index, "_discover_scene_files", committed)
    return own


@pytest.mark.parametrize("command", WRITERS)
def test_the_committed_pages_are_what_their_generator_writes(command: str, only_scenes_git_tracks: list[str],
                                                             monkeypatch: pytest.MonkeyPatch,
                                                             capsys: pytest.CaptureFixture[str]) -> None:
    """docs/generated/ (but mypy_island.md, a page written by hand) and docs/{behaviours,input,console,scenes}.md: nothing
    else compared them, and five had gone stale (TD4 H5). A page edited by hand differs from its generator too: change the
    generator's text."""
    monkeypatch.chdir(REPO)
    try:
        code = WRITERS[command]() or 0
    except SystemExit as exc:
        code = exc.code or 0
    own = f" (leave out of docs/scenes.md your scenes that git doesn't track: {only_scenes_git_tracks})" if only_scenes_git_tracks else ""
    assert code == 0, f"stale or edited by hand; change the source and run `{command}`{own}:\n{capsys.readouterr().out[-2000:]}"


def _headings(path: Path) -> list[str]:
    return [line[3:] for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("## ")]


def test_generated_docs_content_matches_live_sources(tmp_path: Path) -> None:
    docs_dir = tmp_path / "docs"

    assert mesh_cli.main(["docs", "--out-dir", str(docs_dir)]) == 0

    behaviours = _headings(docs_dir / "behaviours.md")
    assert len(behaviours) == 72
    assert {"AutoAttack", "PatternAttacker", "Effect"} <= set(behaviours)  # (combat prototype C1)
    assert "FloorRoute" in behaviours  # M16 Stage 3 (HD-2D floors)
    assert "BreedingShrineZone" in behaviours
    assert "Combat" in behaviours
    assert "EnemyAI" in behaviours
    assert "Vendor" in behaviours
    assert "PictureByFlags" in behaviours
    assert "WaterSurface" in behaviours  # M19A (puddles and ponds)
    assert "SoundEmitter" in behaviours  # M21B (sounds in the world)
    assert "SurfaceFX" in behaviours  # footstep effects
    assert "CoinPickup" in behaviours  # #806 E44 (coin drops)

    input_doc = (docs_dir / "input.md").read_text(encoding="utf-8")
    assert "KEY_" not in input_doc
    assert "| `attack` | `SPACE` |" in input_doc
    assert "| `show_character` | `C` |" in input_doc

    scenes = _headings(docs_dir / "scenes.md")
    assert "scenes/edited_scene.json" not in scenes
    assert "scenes/cellar.json" in scenes
    assert "scenes/test_scene.json" in scenes


def test_docs_verify_fails_on_each_stale_generated_doc_and_passes_when_fresh(tmp_path: Path) -> None:
    docs_dir = tmp_path / "docs"

    assert mesh_cli.main(["docs", "--out-dir", str(docs_dir)]) == 0
    assert mesh_cli.main(["docs", "--out-dir", str(docs_dir), "--verify"]) == 0

    # Each generated doc made stale alone fails the check, then is put back; once all are back it passes again.
    # (#422 F13-D: one final check, not one after every doc: each check regenerates every doc, and only the doc just
    # put back changed since the check before it.)
    for filename in DOC_FILENAMES.values():
        stale_path = docs_dir / filename
        original = stale_path.read_text(encoding="utf-8")
        stale_path.write_text("stale\n", encoding="utf-8")

        assert mesh_cli.main(["docs", "--out-dir", str(docs_dir), "--verify"]) == 1, filename

        stale_path.write_text(original, encoding="utf-8")
    assert mesh_cli.main(["docs", "--out-dir", str(docs_dir), "--verify"]) == 0
