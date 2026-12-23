"""The content-integrity audit moved to engine.content_integrity (TD3-T3f). These names are the same objects.

Mesh's own code imports the audit from engine.content_integrity: patch a name there, not here.
"""

from engine.content_integrity import AuditIssue as AuditIssue
from engine.content_integrity import ContentAuditReport as ContentAuditReport
from engine.content_integrity import FileDigest as FileDigest
from engine.content_integrity import content_audit_report_to_json as content_audit_report_to_json
from engine.content_integrity import format_content_audit_text as format_content_audit_text
from engine.content_integrity import has_required_content_roots as has_required_content_roots
from engine.content_integrity import run_content_audit as run_content_audit
from engine.content_integrity import scan_cutscenes as scan_cutscenes
from engine.content_integrity import scan_dialogues as scan_dialogues
from engine.content_integrity import scan_events as scan_events
from engine.content_integrity import scan_prefabs as scan_prefabs
from engine.content_integrity import scan_quests as scan_quests
from engine.content_integrity import scan_scenes as scan_scenes
