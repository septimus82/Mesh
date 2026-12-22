"""Filter and rank a pick list of (value, label) options by a typed query: the scene lists (engine.scene_index) and the
legacy command palette use it."""

from __future__ import annotations

from typing import Iterable


def _normalize_query(query: str) -> str:
    """Normalize a search query for matching."""
    return " ".join(str(query or "").strip().lower().split())


def filter_options(options: Iterable[tuple[str, str]], query: str) -> list[tuple[str, str]]:
    """Filter and rank options by query match."""
    q = _normalize_query(query)
    scored: list[tuple[tuple[int, int, str, str], tuple[str, str]]] = []
    for value, label in options:
        v = str(value or "").strip()
        label_text = str(label or "").strip()
        if not v and not label_text:
            continue
        label_lower = label_text.lower()
        v_l = v.lower()
        if not q:
            scored.append(((0, 0, label_lower, v_l), (v, label_text or v)))
            continue

        rank = 999
        pos = 999
        if label_lower.startswith(q) or v_l.startswith(q):
            rank = 0
            pos = 0
        else:
            p = label_lower.find(q)
            if p >= 0:
                rank = 1
                pos = p
            else:
                p2 = v_l.find(q)
                if p2 >= 0:
                    rank = 1
                    pos = p2
        if rank != 999:
            scored.append(((int(rank), int(pos), label_lower, v_l), (v, label_text or v)))

    scored.sort(key=lambda pair: pair[0])
    return [opt for _score, opt in scored]
