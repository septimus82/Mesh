"""Old names for when clipboard access is safe, which engine.tooling_runtime.clipboard decides (TD4-L-b3)."""
from __future__ import annotations

from engine.tooling_runtime.clipboard import is_ci_environment as is_ci_environment
from engine.tooling_runtime.clipboard import is_test_environment as is_test_environment
from engine.tooling_runtime.clipboard import should_attempt_clipboard as should_attempt_clipboard
