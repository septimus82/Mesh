"""First-run guidance describes Mesh Studio (what `mesh edit` opens), not the legacy editor's Creator Mode."""

from __future__ import annotations

from pathlib import Path

import pytest

from mesh_cli.blank_project import create_blank_project

pytestmark = pytest.mark.integration  # both read files, as the repo's other doc tests do
ROOT = Path(__file__).resolve().parents[1]


def test_new_project_next_steps_describe_studio(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert create_blank_project("onb_game", tmp_path) == 0
    out = capsys.readouterr().out
    assert "Mesh Studio" in out and "F4" in out
    assert "Shift+F5" not in out and "Creator Mode" not in out


def test_readme_and_hd2d_preview_do_not_send_studio_users_to_creator_mode() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    line = next(ln for ln in readme.splitlines() if ln.startswith("4. **Edit it:**"))
    assert "Mesh Studio" in line and "Shift+F5" not in line and "Creator Mode" not in line
    preview = (ROOT / "docs" / "hd2d_preview.md").read_text(encoding="utf-8")
    assert "Studio has no controls for the gameplay camera" not in preview
    assert "Camera and sun..." in preview
    assert "height, follow" in preview  # the stored camera keys include the two Studio's panel also sets


def test_collision_paint_guide_says_it_is_the_legacy_editor() -> None:
    guide = " ".join((ROOT / "docs" / "map_collision_paint.md").read_text(encoding="utf-8").replace("> ", "").split())
    assert "In Mesh Studio" in guide and "**Walls** layer" in guide  # Studio paints blocking tiles on Walls
    assert "legacy-editor workflow" in guide and "MESH_LEGACY_EDITOR=1" in guide
    assert "not Mesh Studio" not in guide
