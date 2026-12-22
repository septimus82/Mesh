"""Clipboard utilities for the tooling runtime.

This module provides safe clipboard operations that never hang in
CI, test, web, or headless environments.
"""
from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

# Environment variable names that indicate clipboard should be skipped
_CI_ENV_VARS = frozenset({
    "CI",
    "GITHUB_ACTIONS",
    "GITLAB_CI",
    "JENKINS_URL",
    "TRAVIS",
    "CIRCLECI",
    "BUILDKITE",
    "TF_BUILD",  # Azure Pipelines
})

_TEST_ENV_VARS = frozenset({
    "PYTEST_CURRENT_TEST",
})


def should_attempt_clipboard(
    env: Mapping[str, str],
    *,
    is_web: bool = False,
    is_headless: bool = False,
) -> bool:
    """Determine if clipboard operations should be attempted.

    Args:
        env: Environment variables mapping (typically os.environ).
        is_web: True if running in web/pygbag context.
        is_headless: True if running without a display.

    Returns:
        True if clipboard operations are safe to attempt, False otherwise.

    This function is pure and has no side effects. It centralizes all the
    logic for detecting when clipboard operations would hang or fail:
    - Web environments (pygbag) have no clipboard access
    - CI environments typically run headless
    - Test environments should not touch system clipboard
    - Headless environments have no display for tkinter
    """
    # Web has no clipboard access
    if is_web:
        return False

    # Headless has no display for tkinter
    if is_headless:
        return False

    # Check for CI environment variables
    for var in _CI_ENV_VARS:
        if env.get(var):
            return False

    # Check for test environment variables
    for var in _TEST_ENV_VARS:
        if env.get(var):
            return False

    return True


def is_ci_environment(env: Mapping[str, str]) -> bool:
    """Check if running in a CI environment.

    Args:
        env: Environment variables mapping.

    Returns:
        True if any CI environment variable is set.
    """
    return any(env.get(var) for var in _CI_ENV_VARS)


def is_test_environment(env: Mapping[str, str]) -> bool:
    """Check if running in a test environment.

    Args:
        env: Environment variables mapping.

    Returns:
        True if any test environment variable is set.
    """
    return any(env.get(var) for var in _TEST_ENV_VARS)


def try_copy_to_clipboard(text: str, *, is_web: bool = False, is_headless: bool = False) -> bool:
    """
    Best-effort clipboard copy.

    Must be safe in headless/test environments: all errors are swallowed.
    Returns False immediately in CI, test, web, or headless environments
    to avoid tkinter hangs.

    Args:
        text: The text to copy to the clipboard.
        is_web: True if running in web/pygbag context.
        is_headless: True if running without a display.

    Returns:
        True if the copy succeeded, False otherwise.
    """
    value = str(text or "")
    if not value:
        return False

    # Check if clipboard operations are safe before importing tkinter
    if not should_attempt_clipboard(os.environ, is_web=is_web, is_headless=is_headless):
        return False

    # Only import tkinter when we're actually going to use it
    try:
        import tkinter  # noqa: PLC0415
        import warnings  # noqa: PLC0415

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            root = tkinter.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(value)
        root.update()
        root.destroy()
        return True
    except Exception:  # noqa: BLE001  # REASON: clipboard access depends on host GUI state and should degrade to a simple unavailable result across platform-specific failures
        return False
