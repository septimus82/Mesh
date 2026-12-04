"""E20 (#806): an export bundles every model an HD-2D room names, wherever it is in the project, and refuses (naming
it) when one is missing, rather than shipping a game whose room silently falls back to 2D."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = [pytest.mark.integration]  # (projects and exports in tmp_path)

GLB = b"glTF-not-really"  # (the exporter copies files; it doesn't parse models)


def _game(root: Path, models: list[str], *, keep: tuple[str, ...], hd2d: dict | None = None,
          content_roots: list[str] | None = None) -> Path:
    from engine.project_scaffold import create_project

    create_project(root, "Hd2d", "starter")
    for rel in keep:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(GLB)
    scene_path = root / "packs" / "core_regions" / "scenes" / "start.json"
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    scene.setdefault("settings", {})["hd2d"] = hd2d if hd2d is not None else {
        "structures": [{"id": f"s{i}", "model": m, "x": 0, "y": 0} for i, m in enumerate(models)]}
    if content_roots:
        config = json.loads((root / "config.json").read_text(encoding="utf-8"))
        config.update(content_roots=content_roots, start_scene="scenes/start.json", world_file="worlds/main.json")
        (root / "config.json").write_text(json.dumps(config), encoding="utf-8")
        world_path = root / "packs" / "core_regions" / "worlds" / "main.json"  # (its rooms, named from the root)
        world_path.write_text(world_path.read_text(encoding="utf-8").replace("packs/core_regions/", ""), encoding="utf-8")
    scene_path.write_text(json.dumps(scene), encoding="utf-8")
    return root


def _export(game: Path, out: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    import mesh_cli

    capsys.readouterr()
    code = mesh_cli.main(["export", "build", "--repo-root", str(game), "--out", str(out)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_models_outside_assets_packs_are_bundled(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    models = ["assets/models/mygame/hut.glb", "models/elsewhere/tower.glb"]
    game = _game(tmp_path / "game", models, keep=tuple(models))
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    for rel in models:
        assert (tmp_path / "bundle" / rel).read_bytes() == GLB


def test_a_missing_model_refuses_the_export_naming_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", ["models/gone.glb", "assets/models/ok.glb"], keep=("assets/models/ok.glb",))
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0
    assert "models/gone.glb" in said
    assert not (tmp_path / "bundle").exists()


def test_a_missing_ground_texture_refuses_the_export(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", [], keep=(), hd2d={"ground": {"texture": "textures/gone.png"}})
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0
    assert "textures/gone.png" in said


def test_models_follow_the_games_content_roots(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    roots = ["packs/core_regions", "game"]
    game = _game(tmp_path / "game", ["assets/models/hut.glb"], keep=("game/assets/models/hut.glb",),
                 content_roots=roots)
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    assert (tmp_path / "bundle" / "game" / "assets" / "models" / "hut.glb").read_bytes() == GLB


def test_a_model_outside_the_content_roots_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    game = _game(tmp_path / "game", ["models/tower.glb"], keep=("models/tower.glb",),
                 content_roots=["packs/core_regions", "game"])
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0
    assert "models/tower.glb" in said


@pytest.mark.parametrize("hd2d", [
    {"structures": 5},
    {"structures": [{"id": "a", "model": "../up.glb"}]},
    {"structures": [{"id": "a", "model": "models/a.png"}]},
    {"bogus": 1},
])
def test_hd2d_settings_the_game_cannot_read_refuse_the_export(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], hd2d: dict) -> None:
    game = _game(tmp_path / "game", [], keep=(), hd2d=hd2d)
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code != 0
    assert "HD-2D" in said and "start.json" in said


def test_a_structure_hidden_by_its_flags_still_ships_its_model(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """#802: ``show_when`` hides a structure until its flags allow (a raided village's burned models): the export keeps
    every model of every structure, shown at the start or not."""
    models = ["assets/models/mygame/hut.glb", "assets/models/mygame/hut_burned.glb"]
    hd2d = {"structures": [
        {"id": "hut", "model": models[0], "x": 0, "y": 0, "show_when": {"forbid_flags": ["raid"]}},
        {"id": "ruin_hut", "model": models[1], "x": 0, "y": 0, "show_when": {"require_flags": ["raid"]}}]}
    game = _game(tmp_path / "game", models, keep=tuple(models), hd2d=hd2d)
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    for rel in models:
        assert (tmp_path / "bundle" / rel).read_bytes() == GLB


def test_a_room_s_backdrop_image_ships_and_a_missing_or_unreadable_one_refuses(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """E42: the picture ``settings.hd2d.backdrop`` names ships with the game; one that is missing, or a block the game
    can't read (it would draw the sky colour alone), stops the export naming it."""
    image = "assets/backdrops/coast.png"
    game = _game(tmp_path / "game", [], keep=(image,), hd2d={"backdrop": {"image": image, "horizon": 0.6}})
    code, said = _export(game, tmp_path / "bundle", capsys)
    assert code == 0, said
    assert (tmp_path / "bundle" / image).read_bytes() == GLB  # (the file as it is: the exporter copies, never reads)
    for n, (hd2d, named) in enumerate(((
            {"backdrop": {"image": "assets/backdrops/gone.png"}}, "assets/backdrops/gone.png"),
            ({"backdrop": {"image": image, "repeat": 0}}, "backdrop.repeat"))):
        game = _game(tmp_path / f"game{n}", [], keep=(image,), hd2d=hd2d)
        code, said = _export(game, tmp_path / f"bundle{n}", capsys)
        assert code != 0 and named in said and "start.json" in said, said
        assert not (tmp_path / f"bundle{n}").exists()
