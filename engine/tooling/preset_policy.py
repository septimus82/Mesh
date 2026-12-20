import json
import os
import re
from typing import Any


def validate_preset_python_step(args: list[str]) -> None:
    if not args:
        raise ValueError("Python step args cannot be empty")

    # 1. Check start allowlist
    is_pytest = len(args) >= 2 and args[0] == "-m" and args[1] == "pytest"
    is_mesh_cli = len(args) >= 1 and args[0] == "mesh_cli.py"

    if not (is_pytest or is_mesh_cli):
        raise ValueError("Python step must start with ['-m', 'pytest', ...] or ['mesh_cli.py', ...]")

    # 2. Check disallowed flags
    if "-c" in args:
        raise ValueError("Python step cannot use '-c'")

    # 3. Check path safety
    for arg in args:
        if ".." in arg:
            raise ValueError(f"Arg '{arg}' contains disallowed '..'")
        if os.path.isabs(arg):
            raise ValueError(f"Arg '{arg}' is an absolute path")
        if "\\" in arg:
            raise ValueError(f"Arg '{arg}' contains disallowed backslash")

    # 4. Check recursion (no run-preset)
    if is_mesh_cli and "run-preset" in args:
        raise ValueError("Preset steps may not invoke run-preset (no recursion).")

    # 5. Check pytest flags
    if is_pytest:
        banned_flags = {
            "--lf", "--last-failed",
            "--ff", "--failed-first",
            "--co", "--collect-only",
            "--disable-warnings",
            "--tb=no", "--tb=none"
        }

        for arg in args:
            if arg in banned_flags:
                raise ValueError(f"Pytest step cannot use '{arg}'")
            if arg.startswith("-k"):
                raise ValueError("Pytest step cannot use '-k'")

            # Check targets (positional args that are not flags)
            if not arg.startswith("-"):
                # Skip the initial "-m" and "pytest"
                if arg in ["-m", "pytest"]:
                    continue

                # Must be in tests/
                if not arg.startswith("tests/"):
                    raise ValueError(f"Pytest target '{arg}' must be in 'tests/'")


def get_preset_policy_snapshot() -> dict:
    """Return a deterministic snapshot of the current preset policy."""
    return {
        "version": 1,
        "env": {
            "key_regex": "^[A-Z][A-Z0-9_]{0,63}$",
            "max_key_len": 64,
            "max_value_len": 128,
            "banned_substrings": [".."],
            "banned_chars": ["\\n", "\\r", "\\0", "/", "\\"],
        },
        "python": {
            "allowed_starts": [["-m", "pytest"], ["mesh_cli.py"]],
            "disallowed_flags": ["-c"],
            "disallow_run_preset": True,
            "disallow_backslashes": True,
            "disallow_absolute_paths": True,
            "disallow_parent_dir": True
        },
        "pytest": {
            "disallowed_flags": [
                "--lf", "--last-failed",
                "--ff", "--failed-first",
                "--co", "--collect-only",
                "--disable-warnings",
                "--tb=no", "--tb=none",
                "-k"
            ],
            "allowed_targets_root": "tests/"
        }
    }


def validate_preset_env(env: Any) -> list[dict]:
    """Validate preset env block and return structured issue dicts."""
    issues: list[dict] = []

    if env is None:
        return issues

    if not isinstance(env, dict):
        return [
            {
                "id": "preset_env_invalid",
                "step_index": None,
                "message": "Preset env must be a dict[str, str]",
                "detail": {"type": type(env).__name__},
            }
        ]

    key_re = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")

    def _add(*, key: Any, value: Any, message: str) -> None:
        issues.append(
            {
                "id": "preset_env_invalid",
                "step_index": None,
                "message": message,
                "detail": {"key": str(key), "value": str(value)},
            }
        )

    for key, value in env.items():
        if not isinstance(key, str):
            _add(key=key, value=value, message="Env key must be a string")
            continue

        if not key_re.fullmatch(key):
            _add(key=key, value=value, message="Env key must match ^[A-Z][A-Z0-9_]{0,63}$")

        if not isinstance(value, str):
            _add(key=key, value=value, message="Env value must be a string")
            continue

        if len(value) > 128:
            _add(key=key, value=value, message="Env value must be <= 128 chars")

        if "\n" in value or "\r" in value or "\x00" in value:
            _add(key=key, value=value, message="Env value may not contain newline, carriage return, or NUL")

        if "/" in value or "\\" in value:
            _add(key=key, value=value, message="Env value may not contain path separators")

        if ".." in value:
            _add(key=key, value=value, message="Env value may not contain '..'")

    issues.sort(key=lambda i: (str(i.get("detail", {}).get("key", "")), str(i.get("message", ""))))
    return issues


def validate_presets(config) -> dict:
    """Validate presets in config and return result dict."""
    presets = getattr(config, "presets", {})

    issues: list[dict] = []
    presets_checked = 0

    def _add_issue(
        *,
        issue_id: str,
        preset: str,
        step_index: int | None,
        message: str,
        detail: dict | None = None,
    ) -> None:
        issue: dict[str, Any] = {
            "id": issue_id,
            "preset": preset,
            "step_index": int(step_index) if step_index is not None else None,
            "message": str(message),
        }
        if detail is not None:
            issue["detail"] = detail
        issues.append(issue)

    for preset_name, preset in presets.items():
        presets_checked += 1

        # Schema Validation
        if not isinstance(preset, dict):
            _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=-1, message="Preset must be a dictionary")
            continue

        if "env" in preset:
            env_issues = validate_preset_env(preset.get("env"))
            for env_issue in env_issues:
                _add_issue(
                    issue_id="preset_env_invalid",
                    preset=preset_name,
                    step_index=None,
                    message=str(env_issue.get("message", "Invalid preset env")),
                    detail=dict(env_issue.get("detail") or {}),
                )

        if "description" not in preset:
            _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=-1, message="Missing 'description'")
        elif not isinstance(preset["description"], str) or not preset["description"].strip():
            _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=-1, message="Description must be a non-empty string")

        has_steps = "steps" in preset
        has_action = "action" in preset

        if not (has_steps or has_action):
            _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=-1, message="Must have 'steps' or 'action'")

        if has_steps:
            steps = preset["steps"]
            if not isinstance(steps, list):
                _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=-1, message="'steps' must be a list")
                continue

            if not steps:
                _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=-1, message="'steps' cannot be empty")
                continue

            for i, step in enumerate(steps):
                if not isinstance(step, dict):
                    _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=i, message="Step must be a dictionary")
                    continue

                if "cmd" not in step:
                    _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=i, message="Step missing 'cmd'")
                    continue

                cmd = step["cmd"]
                if not isinstance(cmd, str):
                    _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=i, message="'cmd' must be a string")
                    continue

                if "args" in step:
                    if not isinstance(step["args"], list):
                        _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=i, message="'args' must be a list")
                        continue
                    for arg in step["args"]:
                        if not isinstance(arg, str):
                            _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=i, message="Step args must be strings")

                # Python Step Validation
                if cmd == "python":
                    try:
                        validate_preset_python_step(step.get("args", []))
                    except ValueError as e:
                        _add_issue(
                            issue_id="preset_step_invalid",
                            preset=preset_name,
                            step_index=i,
                            message=str(e),
                            detail={"cmd": "python", "args": list(step.get("args", []))},
                        )

        if has_action:
            if not isinstance(preset["action"], str):
                _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=-1, message="'action' must be a string")
            if "args" in preset and not isinstance(preset["args"], dict):
                _add_issue(issue_id="preset_step_invalid", preset=preset_name, step_index=-1, message="Action 'args' must be a dictionary")

    if issues:
        # Sort errors deterministically
        def _sort_key(item: dict) -> tuple:
            detail = item.get("detail") or {}
            key = str(detail.get("key") or "")
            step_index = item.get("step_index")
            step_sort = int(step_index) if isinstance(step_index, int) else 10**9
            return (
                str(item.get("preset") or ""),
                str(item.get("id") or ""),
                key,
                step_sort,
                str(item.get("message") or ""),
                json.dumps(detail, sort_keys=True),
            )

        issues.sort(key=_sort_key)

        return {
            "version": 1,
            "ok": False,
            "presets_checked": presets_checked,
            "issues": issues,
            "policy": get_preset_policy_snapshot()
        }
    else:
        return {
            "version": 1,
            "ok": True,
            "presets_checked": presets_checked,
            "issues": [],
            "policy": get_preset_policy_snapshot()
        }


def build_preset_lint_stage_result(config) -> dict:
    """Return a preset-lint stage result with a stable schema."""
    result = validate_presets(config)
    stage_result = dict(result)
    stage_result["stage"] = "preset_lint"

    stage_result.setdefault("version", 1)
    stage_result.setdefault("ok", True)
    stage_result.setdefault("presets_checked", 0)
    stage_result.setdefault("issues", [])
    stage_result.setdefault("policy", get_preset_policy_snapshot())

    return stage_result
