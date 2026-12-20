"""TD3-T3f: the content-integrity audit moved to engine.content_integrity; mesh_cli.content_integrity keeps the names
its callers use, as the same objects."""

from __future__ import annotations

import importlib

import pytest

pytestmark = [pytest.mark.fast]

NAMES = (
    "AuditIssue",
    "ContentAuditReport",
    "FileDigest",
    "content_audit_report_to_json",
    "format_content_audit_text",
    "has_required_content_roots",
    "run_content_audit",
    "scan_cutscenes",
    "scan_dialogues",
    "scan_events",
    "scan_prefabs",
    "scan_quests",
    "scan_scenes",
)


def test_mesh_cli_content_integrity_reexports_the_engine_audit_as_the_same_objects() -> None:
    cli = importlib.import_module("mesh_cli.content_integrity")
    owner = importlib.import_module("engine.content_integrity")
    for name in NAMES:
        assert getattr(owner, name).__module__ == "engine.content_integrity", name
        assert getattr(cli, name, None) is getattr(owner, name), f"mesh_cli.content_integrity.{name} drifted"
