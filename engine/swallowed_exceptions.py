from __future__ import annotations

import sys
import threading
import time
import traceback
from dataclasses import dataclass

from engine.logging_tools import get_logger

_LOCK = threading.Lock()


@dataclass(frozen=True)
class SwallowedSiteStats:
    count: int
    first_seen_ts: float
    last_seen_ts: float
    last_type: str = ""  # the newest exception's class name
    last_message: str = ""  # and its message, at most MESSAGE_MAX characters


_SITES: dict[str, SwallowedSiteStats] = {}
_LAST_LOG_TS: dict[str, float] = {}
_LOG_SAMPLE_SECONDS = 60.0
_SWALLOW_ONCE_TAGS: set[str] = set()  # the tags already logged (their first occurrence went out at WARNING)
MESSAGE_MAX = 200
_LOGGER = get_logger(__name__)


def _log_swallow(tag: str, context: str, *, once: bool = True) -> None:
    """A caught error at ``tag``: counted (``record_swallowed``), its first occurrence per tag logged at WARNING in
    one line (tag, context, exception type and message), its traceback at DEBUG (every time with ``once=False``)."""
    # Bridge: record every call inside an active except into the telemetry
    # counter. This runs before the once-gate so count tracking is not
    # suppressed by log-once behavior.
    exc = sys.exc_info()[1]
    if exc is not None:
        record_swallowed(tag, exc)
    with _LOCK:
        first = tag not in _SWALLOW_ONCE_TAGS
        _SWALLOW_ONCE_TAGS.add(tag)
    if first:
        if exc is None:
            _LOGGER.warning("SWALLOW[%s] %s", tag, context)
        else:
            _LOGGER.warning("SWALLOW[%s] %s: %s: %s", tag, context, type(exc).__name__, _message(exc))
    elif once:
        return
    _LOGGER.debug("SWALLOW[%s] %s", tag, context, exc_info=True)


def _message(exc: BaseException) -> str:
    """``exc``'s message, one line. Never ``str(exc)``: an exception whose ``__str__`` raises (a KeyError of a key whose
    ``repr`` raises) would escape the except block swallowing it; traceback writes "<exception str() failed>"."""
    lines = traceback.format_exception_only(exc)
    kind, module = type(exc).__qualname__, type(exc).__module__
    kind = kind if module in ("__main__", "builtins") else f"{module}.{kind}"  # (as traceback names it)
    line = next((ln for ln in lines if ln.startswith(kind)), lines[-1])
    text = " ".join(line.removeprefix(kind).removeprefix(":").split())  # (one line)
    text += f" ({exc.filename}, line {exc.lineno})" if isinstance(exc, SyntaxError) and exc.filename else ""  # (as str)
    return text if len(text) <= MESSAGE_MAX else text[: MESSAGE_MAX - 3] + "..."


def record_swallowed(site: str, exc: BaseException) -> None:
    """Record a swallowed exception site for diagnostics/guard rails: its count, when, and the newest exception."""
    key = str(site or "<unknown>")
    now = time.time()
    kind, message = type(exc).__name__, _message(exc)
    with _LOCK:
        previous = _SITES.get(key)
        _SITES[key] = SwallowedSiteStats(
            count=1 if previous is None else previous.count + 1,
            first_seen_ts=now if previous is None else previous.first_seen_ts,
            last_seen_ts=now,
            last_type=kind,
            last_message=message,
        )


def should_log(site: str, sample_seconds: float = _LOG_SAMPLE_SECONDS) -> bool:
    key = str(site or "<unknown>")
    now = time.time()
    with _LOCK:
        last = _LAST_LOG_TS.get(key)
        if last is None or now - last >= sample_seconds:
            _LAST_LOG_TS[key] = now
            return True
        return False


def read_counts() -> dict[str, int]:
    with _LOCK:
        return {site: stats.count for site, stats in _SITES.items()}


def read_sites() -> dict[str, SwallowedSiteStats]:
    with _LOCK:
        return dict(_SITES)


def get_and_reset_counts() -> dict[str, int]:
    with _LOCK:
        snapshot = {site: stats.count for site, stats in _SITES.items()}
        _SITES.clear()
        _LAST_LOG_TS.clear()
    return snapshot


def reset() -> None:
    with _LOCK:
        _SITES.clear()
        _LAST_LOG_TS.clear()
        _SWALLOW_ONCE_TAGS.clear()


def format_swallowed_summary(limit: int = 20) -> str:
    with _LOCK:
        rows = sorted(_SITES.items(), key=lambda item: (-item[1].count, item[0]))
    if limit >= 0:
        rows = rows[:limit]
    if not rows:
        return "no swallowed exceptions recorded"
    lines = ["swallowed_exceptions summary:"]
    for site, stats in rows:
        lines.append(
            f"{site}: count={stats.count} first={stats.first_seen_ts:.3f} last={stats.last_seen_ts:.3f}"
        )
    return "\n".join(lines)
