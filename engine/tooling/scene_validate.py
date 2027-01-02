"""Command-line scene validator for Mesh Engine."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ..scene_loader import SceneLoader, ValidationReport

PREFIX = "[Mesh][SceneValidate]"


def _print_report(report: ValidationReport, path: str) -> int:
    if report.ok:
        print(f"{PREFIX} OK: {path}")
    else:
        print(f"{PREFIX} FAILED: {path}")

    for message in report.errors:
        print(f"{PREFIX} ERROR: {message}")
    for message in report.warnings:
        print(f"{PREFIX} WARN: {message}")

    if report.behaviour_details:
        print(f"{PREFIX} Behaviour parameter report:")
        for entity, behaviours in report.behaviour_details.items():
            print(f"{PREFIX}   entity: {entity}")
            for behaviour, messages in behaviours.items():
                print(f"{PREFIX}     behaviour: {behaviour}")
                for detail in messages:
                    print(f"{PREFIX}       {detail}")

    return 0 if report.ok else 1


def item_warnings(scene_path: str) -> list[str]:
    """What looks wrong about the items this scene names, by the check Studio and AI answers use
    (``project_ops_data.item_warnings``) against the items of the project the scene is in. Warnings only: a scene or an
    items file it can't read here is for the validator itself to report, so none is said."""
    from .. import project_context, project_data, project_ops_data  # noqa: PLC0415

    path = Path(scene_path).resolve()
    root = project_context.config_project_of(path)
    if root is None:
        return []
    try:
        scene = json.loads(path.read_text(encoding="utf-8"))
        doc, _existed = project_data.read(root, project_data.DATA_FILES[project_data.ITEMS])
    except (OSError, ValueError):
        return []
    spec = project_data.DATA_FILES[project_data.ITEMS]
    uses = project_ops_data.item_uses({"scene": scene}, {"scene": str(scene.get("name") or path.stem)}) if isinstance(scene, dict) else []
    return project_ops_data.item_warnings(project_data.entries(doc, spec), uses)


def quest_warnings(scene_path: str) -> list[str]:
    """The quests this scene's behaviours name that the project doesn't have (``project_ops_quests.missing_quest_warnings``)."""
    from .. import project_context, project_ops_quests  # noqa: PLC0415

    path = Path(scene_path).resolve()
    root = project_context.config_project_of(path)
    try:
        scene = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if root is None or not isinstance(scene, dict):
        return []
    return project_ops_quests.missing_quest_warnings(root, scene, str(scene.get("name") or path.stem))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a Mesh scene JSON file.")
    parser.add_argument("scene_path", help="Path to the scene JSON file to validate")
    args = parser.parse_args(argv)

    loader = SceneLoader()
    report = loader.validate_scene_file(args.scene_path)
    report.warnings.extend(item_warnings(args.scene_path))
    report.warnings.extend(quest_warnings(args.scene_path))
    return _print_report(report, args.scene_path)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
