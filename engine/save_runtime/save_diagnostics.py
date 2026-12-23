from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from engine.diagnostics import (
    Diagnostic,
    DiagnosticLevel,
    diagnostics_to_json,
    diagnostics_to_text,
    sort_diagnostics,
)
from engine.log_utils import normalize_path
from engine.save_runtime.errors import single_line_error
from engine.save_runtime.ux_codes import SAVE_IO_PERMISSION, SAVE_SERIALIZE_FAILED, SAVE_WRITE_FAILED

_SLOT_RE = re.compile(r"(\d+)")


def save_error_code(exc: Exception) -> str:
    """Why a save couldn't be written: no permission, a payload that can't be serialized, or the write failed."""
    if isinstance(exc, PermissionError):
        return SAVE_IO_PERMISSION
    return SAVE_SERIALIZE_FAILED if isinstance(exc, (TypeError, ValueError)) else SAVE_WRITE_FAILED


def save_context(
    *,
    operation: str,
    save_path: Path | str | None,
    pointer: str = "$",
    slot: int | str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A save or load diagnostic's context. Its ``slot`` is the number given, the first number in the slot name given, or
    with neither the first in the file's name; a slot without a number has none."""
    context: dict[str, Any] = {
        "operation": str(operation),
        "pointer": str(pointer),
        "save_path": save_path.as_posix() if isinstance(save_path, Path) else str(save_path or "").replace("\\", "/"),
    }
    if not isinstance(slot, int):
        found = _SLOT_RE.search(Path(str(save_path or "")).stem if slot is None else slot)
        slot = int(found.group(1)) if found is not None else None
    if slot is not None:
        context["slot"] = slot
    if extra:
        context.update((str(key), extra[key]) for key in sorted(extra))
    return context


def save_diagnostic(
    *,
    level: DiagnosticLevel,
    code: str,
    message: str,
    source: str = "",
    file_label: str | None = None,
    pointer: str = "$",
    hint: str | None = None,
    context_extra: dict[str, Any] | None = None,
) -> Diagnostic:
    """One finding about a save's contents: where it was found (the ``source``, or the ``file_label`` of a file being read)
    and at which ``pointer``."""
    context: dict[str, Any] = {"source": normalize_path(source)} if file_label is None else {"file": file_label}
    context["pointer"] = pointer
    if context_extra:
        context.update((str(key), context_extra[key]) for key in sorted(context_extra))
    return Diagnostic(level=level, code=code, message=single_line_error(message), context=context, hint=hint)


class SaveDiagnosticsAggregator:
    """Deterministic collection/formatting for save and restore diagnostics."""

    def __init__(self) -> None:
        self._items: list[Diagnostic] = []
        self._sorted_cache: tuple[Diagnostic, ...] | None = None

    def add(self, diags: Iterable[Diagnostic]) -> None:
        for item in diags:
            if isinstance(item, Diagnostic):
                self._items.append(item)
                self._sorted_cache = None

    def add_exception(
        self,
        code: str,
        exc: Exception,
        *,
        source: str,
        pointer: str | None = None,
        hint: str | None = None,
    ) -> None:
        context: dict[str, Any] = {
            "source": normalize_path(str(source or "<unknown>")),
            "pointer": str(pointer or "$"),
        }
        self.add(
            (
                Diagnostic(
                    level=DiagnosticLevel.ERROR,
                    code=str(code or "save.restore.exception"),
                    message=single_line_error(f"{type(exc).__name__}: {exc}"),
                    context=context,
                    hint=(None if hint is None else single_line_error(hint)),
                ),
            )
        )

    def extend(self, other: "SaveDiagnosticsAggregator") -> None:
        if isinstance(other, SaveDiagnosticsAggregator):
            self.add(other.finalize_sorted())

    def has_errors(self) -> bool:
        return any(item.level == DiagnosticLevel.ERROR for item in self.finalize_sorted())

    def finalize_sorted(self) -> list[Diagnostic]:
        if self._sorted_cache is None:
            self._sorted_cache = sort_diagnostics(self._items)
        return list(self._sorted_cache)

    def counts(self) -> dict[str, int]:
        ordered = self.finalize_sorted()
        return {
            "total": len(ordered),
            "errors": sum(1 for item in ordered if item.level == DiagnosticLevel.ERROR),
            "warnings": sum(1 for item in ordered if item.level == DiagnosticLevel.WARN),
            "infos": sum(1 for item in ordered if item.level == DiagnosticLevel.INFO),
        }

    def to_json(self) -> dict[str, Any]:
        ordered = self.finalize_sorted()
        return {
            "counts": self.counts(),
            "diagnostics": [item.to_dict() for item in ordered],
            "diagnostics_json": diagnostics_to_json(ordered),
        }

    def to_text(self, max_lines: int = 50) -> str:
        ordered = self.finalize_sorted()
        raw_text = diagnostics_to_text(ordered)
        if max_lines <= 0:
            return ""
        lines = raw_text.splitlines()
        if len(lines) <= max_lines:
            return raw_text
        head = lines[:max_lines]
        omitted = len(lines) - max_lines
        head.append(f"... ({omitted} more line(s) omitted)")
        return "\n".join(head) + "\n"

    def primary(self) -> Diagnostic | None:
        ordered = self.finalize_sorted()
        if not ordered:
            return None
        return ordered[0]
