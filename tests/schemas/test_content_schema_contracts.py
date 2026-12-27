from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from engine import schema_validation
from engine.schema_validation import SchemaValidationError, validate

pytestmark = [pytest.mark.fast]


def test_a_list_of_numbers_checked_at_once_gets_the_verdict_of_a_check_number_by_number() -> None:
    """A layer's tiles: thousands of whole numbers. Anything else among them is found as jsonschema finds it."""
    room = schema_validation._get_validator("scene.schema.json")
    layer = room.schema["$defs"]["tileLayer"]
    plain = Draft202012Validator(layer, registry=room._registry)
    good, bad = ([], [1, 2, 3], [1, 2.0], [10**30, -1]), ([1, True], [1, None, "x"], [1.5, 1], [[1]], (1, "x"), "12", None)
    for tiles in good + bad:
        found, expected = ([(list(e.absolute_path), list(e.absolute_schema_path), e.message)
                            for e in checks.iter_errors({"id": "ground", "z": 0, "tiles": tiles})]
                           for checks in (room.evolve(schema=layer), plain))
        assert found == expected and bool(found) == (tiles in bad), tiles


def test_cutscene_schema_accepts_start_dialogue_references() -> None:
    payload = {
        "cutscenes": [
            {
                "id": "intro",
                "steps": [
                    {"type": "wait", "duration": 0.1},
                    {
                        "type": "start_dialogue",
                        "dialogue_id": "ep01_dialogue_intro",
                        "target": "Episode01Mentor",
                    },
                ],
            }
        ]
    }

    assert validate(payload, "cutscene.schema.json", "cutscenes.json") is payload


def test_cutscene_schema_rejects_legacy_commands_and_schema_version() -> None:
    payload = {
        "cutscenes": [
            {
                "id": "intro",
                "schema_version": 1,
                "commands": [{"type": "wait", "duration": 0.1}],
                "steps": [],
            }
        ]
    }

    with pytest.raises(SchemaValidationError) as exc_info:
        validate(payload, "cutscene.schema.json", "cutscenes.json")

    message = str(exc_info.value)
    assert "schema_version" in message
    assert "commands" in message


def test_cutscene_schema_rejects_unknown_step_fields() -> None:
    payload = {
        "cutscenes": [
            {
                "id": "intro",
                "steps": [
                    {"type": "wait", "duration": 0.1, "unexpected": True},
                ],
            }
        ]
    }

    with pytest.raises(SchemaValidationError) as exc_info:
        validate(payload, "cutscene.schema.json", "cutscenes.json")

    assert "unexpected" in str(exc_info.value)


def test_prefab_schema_accepts_supported_sprite_sheet_keys() -> None:
    payload = [
        {
            "id": "hero",
            "display_name": "Hero",
            "tags": ["player"],
            "entity": {
                "sprite_sheet": {
                    "image": "assets/hero.png",
                    "path": "assets/hero.png",
                    "frame_w": 16,
                    "frame_h": 16,
                    "frames": 4,
                }
            },
        }
    ]

    assert validate(payload, "prefab.schema.json", "assets/prefabs.json") is payload


def test_prefab_schema_rejects_unknown_sprite_sheet_keys() -> None:
    payload = [
        {
            "id": "hero",
            "display_name": "Hero",
            "tags": ["player"],
            "entity": {
                "sprite_sheet": {
                    "image": "assets/hero.png",
                    "frame_width": 16,
                    "frame_height": 16,
                    "bogus": 1,
                }
            },
        }
    ]

    with pytest.raises(SchemaValidationError) as exc_info:
        validate(payload, "prefab.schema.json", "assets/prefabs.json")

    assert "bogus" in str(exc_info.value)


def test_scene_schema_accepts_inline_tile_layers_with_source_path() -> None:
    payload = {
        "name": "Start Scene",
        "layers": [{"name": "background"}, {"name": "entities"}],
        "entities": [],
        "tilemap": {
            "path": "assets/tilemaps/passability.json",
            "collision_layer_id": "blocked",
            "width": 2,
            "height": 2,
            "tilewidth": 48,
            "tileheight": 48,
            "tile_layers": [
                {
                    "id": "blocked",
                    "z": -200,
                    "collision": True,
                    "draw": False,
                    "tiles": [1, 0, 0, 1],
                }
            ],
        },
    }

    assert validate(payload, "scene.schema.json", "scenes/start.json") is payload


def test_a_validation_reads_no_schema_file_again(monkeypatch: pytest.MonkeyPatch) -> None:
    # A scene's entities and prefab names are checked by entity.schema.json, which scene.schema.json refers to. It was read
    # and indexed again in every validation: seven times the work of the validation itself.
    scene = {"name": "Once", "entities": [{"id": "a", "x": 0, "y": 0}]}
    validate(scene, "scene.schema.json", "once.json")

    def read_again(uri: str) -> None:
        raise AssertionError(f"{uri} read again")

    monkeypatch.setattr(schema_validation, "_schema_path_from_uri", read_again)  # (what reading one starts with)
    validate(scene, "scene.schema.json", "once.json")
    with pytest.raises(SchemaValidationError, match="/entities/0"):
        validate({**scene, "entities": [{"id": "a", "x": "left", "y": 0}]}, "scene.schema.json", "once.json")
