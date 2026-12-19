"""TD3-T3a PR2 ratchet: code outside the scene controller does not reach its private members.

The five members have public homes (``loaded_scene_data``, ``apply_entity_mutation``, ``create_sprite`` on the
controller; ``controller.entities.ensure_entity_data_dict`` and ``engine.behaviours.utils.ensure_behaviour_config_root``
for the two that only forwarded). The old private names stay on ``SceneController`` as aliases for tests. Every use
left in source files (``x._create_sprite``, ``getattr(x, "_loaded_scene_data")``) is listed here with its reason. The
table may only shrink: fix a use, then remove its entry.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast]

_ROOT = Path(__file__).resolve().parents[1]
_PRIVATE = (
    "_ensure_entity_data_dict",
    "_apply_entity_mutation",
    "_loaded_scene_data",
    "_ensure_behaviour_config_root",
    "_create_sprite",
)
_TD2 = "a TD2-S5 test stubs the private name, and TD2 tests stay unmodified"
KNOWN_USES = {
    "engine/console_runtime/handlers_entity.py": (1, _TD2 + " (tests/test_player_identity_memo.py: console spawn)"),
    "engine/scene_runtime/authoring/selection_ops.py": (1, _TD2 + " (tests/test_player_identity_memo.py: paste)"),
    "engine/scene_runtime/authoring/entity_ops_parts/selection_ops.py": (1, _TD2 + " (tests/test_player_identity_memo.py: palette/paint)"),
    "engine/scene_runtime/authoring/entity_ops_parts/_shared.py": (1, _TD2 + " (tests/test_player_identity_memo.py: palette/paint reads the room's payload)"),
    "engine/behaviours/combat.py": (1, _TD2 + " (tests/test_player_identity_runtime.py spies on the controller's _create_sprite for the swing's hitbox)"),
    "engine/scene_lifecycle_controller.py": (1, _TD2 + " (tests/test_room_entry_transactional.py and test_studio_reload_guard.py inject the room-build fault at _create_sprite)"),
    "mesh_net/scene_client.py": (1, _TD2 + " (tests/test_mesh_net_own_avatar.py)"),
    "engine/particles.py": (1, "the particle system's own method of that name: unrelated to SceneController"),
}


def _uses(source: str) -> int:
    """``x.<private>`` attribute reads/writes and the exact strings ``"<private>"`` (getattr / hasattr / setattr)."""
    count = 0
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in _PRIVATE:
            count += 1
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in _PRIVATE:
            count += 1
    return count


def test_counter_sees_every_form() -> None:
    assert _uses("sc._create_sprite(e)") == 1
    assert _uses('getattr(sc, "_loaded_scene_data", None)') == 1
    assert _uses('setattr(sc, "_apply_entity_mutation", f)') == 1
    assert _uses("sc.window.scene_controller._ensure_entity_data_dict(s)") == 1
    assert _uses("sc.create_sprite(e); sc.loaded_scene_data; sc.entities.ensure_entity_data_dict(s)") == 0
    assert _uses('log("_create_sprite call")') == 0  # (a label that merely contains the name)


def test_private_scene_controller_members_are_not_reached_from_outside() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", "engine", "mesh_cli", "mesh_net", "tooling"], cwd=_ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    actual: dict[str, int] = {}
    for rel in tracked:
        if not rel.endswith(".py") or rel.startswith("engine/scene_controller"):
            continue
        raw = (_ROOT / rel).read_bytes()
        if not any(name.encode() in raw for name in _PRIVATE):  # (decode and parse only the files that mention one)
            continue
        found = _uses(raw.decode("utf-8-sig"))
        if found:
            actual[rel] = found
    expected = {rel: count for rel, (count, _why) in KNOWN_USES.items()}
    assert actual == expected, (
        "private scene-controller members reached from outside (use the public names; a use that went away must "
        f"leave KNOWN_USES): actual {actual}, listed {expected}"
    )


def test_the_old_private_names_are_aliases_of_the_public_members() -> None:
    from engine.scene_controller_core import SceneController

    assert SceneController._create_sprite is SceneController.create_sprite
    assert SceneController._apply_entity_mutation is SceneController.apply_entity_mutation
    controller = SceneController.__new__(SceneController)
    first: dict[str, object] = {"a": 1}
    controller.loaded_scene_data = first
    assert controller._loaded_scene_data is first  # (get)
    second: dict[str, object] = {"b": 2}
    controller._loaded_scene_data = second  # (set)
    assert controller.loaded_scene_data is second
