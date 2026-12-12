from __future__ import annotations

import sys

import pytest


@pytest.mark.fast
def test_set_process_dpi_unaware_imports_and_noops_without_raising() -> None:
    from engine.dpi_bootstrap import set_process_dpi_unaware

    set_process_dpi_unaware()
    set_process_dpi_unaware()


@pytest.mark.fast
def test_set_process_dpi_unaware_skips_win32_apis_off_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    from engine import dpi_bootstrap

    monkeypatch.setattr(dpi_bootstrap, "_applied", False)
    monkeypatch.setattr(sys, "platform", "linux")

    dpi_bootstrap.set_process_dpi_unaware()

    monkeypatch.setattr(dpi_bootstrap, "_applied", False)


# ------------------------------------------------------------------------------------------------ native pixels (C1)
# A game may opt in to native pixels (engine.dpi_bootstrap): per-monitor DPI aware with pyglet "real" scaling. The Win32
# calls are faked here; tests/test_native_pixels_gpu.py checks a real hidden window in a real process.


@pytest.fixture
def fresh_bootstrap(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    """dpi_bootstrap as a new process has it (Windows, nothing set, pyglet not loaded), its Win32 calls recorded."""
    from engine import dpi_bootstrap

    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(dpi_bootstrap, "_applied", False)
    monkeypatch.setattr(dpi_bootstrap, "_native", False)
    monkeypatch.setattr(dpi_bootstrap, "_win32_set_awareness", lambda *pair: calls.append(pair) or True)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delitem(sys.modules, "pyglet", raising=False)
    monkeypatch.delenv(dpi_bootstrap.NATIVE_PIXELS_ENV, raising=False)
    return calls


def _config(tmp_path, text: str):
    path = tmp_path / "config.json"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.fast
@pytest.mark.parametrize(("env", "config", "expected"), [
    (None, None, False),
    (None, '{"native_pixels": true}', True),
    (None, '{"native_pixels": false}', False),
    (None, '{"native_pixels": "yes"}', False),
    (None, "{not json", False),
    ("1", None, True),
    ("1", '{"native_pixels": false}', True),
    ("0", '{"native_pixels": true}', False),
])
def test_native_pixels_is_asked_for_by_the_environment_or_the_games_config(
        tmp_path, monkeypatch: pytest.MonkeyPatch, env, config, expected) -> None:
    from engine import dpi_bootstrap

    monkeypatch.delenv(dpi_bootstrap.NATIVE_PIXELS_ENV, raising=False)
    if env is not None:
        monkeypatch.setenv(dpi_bootstrap.NATIVE_PIXELS_ENV, env)
    path = _config(tmp_path, config) if config is not None else tmp_path / "config.json"
    assert dpi_bootstrap.native_pixels_requested(path) is expected


@pytest.mark.fast
def test_a_game_that_asks_for_native_pixels_is_per_monitor_aware_and_stays_so(
        tmp_path, fresh_bootstrap: list[tuple[int, int]]) -> None:
    from engine import dpi_bootstrap

    assert dpi_bootstrap.set_game_dpi_mode(_config(tmp_path, '{"native_pixels": true}')) is True
    assert fresh_bootstrap == [(-4, 2)]  # PER_MONITOR_AWARE_V2, else PROCESS_PER_MONITOR_DPI_AWARE
    assert dpi_bootstrap.native_pixels_active()
    dpi_bootstrap.set_process_dpi_unaware()  # (engine.optional_arcade's, when the engine loads)
    assert fresh_bootstrap == [(-4, 2)], "the engine's import doesn't take it back"


@pytest.mark.fast
def test_a_game_that_doesnt_ask_is_dpi_unaware_as_always(tmp_path, fresh_bootstrap: list[tuple[int, int]]) -> None:
    from engine import dpi_bootstrap

    assert dpi_bootstrap.set_game_dpi_mode(_config(tmp_path, "{}")) is False
    assert fresh_bootstrap == [(-1, 0)]
    assert not dpi_bootstrap.native_pixels_active()


@pytest.mark.fast
def test_native_pixels_is_reported_only_when_windows_took_it(tmp_path, monkeypatch: pytest.MonkeyPatch,
                                                            fresh_bootstrap: list[tuple[int, int]]) -> None:
    from engine import dpi_bootstrap

    monkeypatch.setattr(dpi_bootstrap, "_win32_set_awareness",
                        lambda *pair: fresh_bootstrap.append(pair) or pair == (-1, 0))  # (refuses per-monitor)
    assert dpi_bootstrap.set_game_dpi_mode(_config(tmp_path, '{"native_pixels": true}')) is False
    assert not dpi_bootstrap.native_pixels_active(), "pyglet stays at arcade's stretch: the process isn't aware"
    assert fresh_bootstrap == [(-4, 2), (-1, 0)], "it runs DPI-unaware, as always"


@pytest.mark.fast
def test_a_win32_call_that_rejects_its_argument_is_logged_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every game runs this first, older main.py files too: a Windows that rejects the call never stops the game."""
    import ctypes
    from types import SimpleNamespace

    from engine import dpi_bootstrap, swallowed_exceptions

    def refuse(_value: object) -> int:
        raise ctypes.ArgumentError("argument 1: wrong type")

    fake = SimpleNamespace(ArgumentError=ctypes.ArgumentError, c_void_p=lambda value: value,
                           windll=SimpleNamespace(user32=SimpleNamespace(SetProcessDpiAwarenessContext=refuse)))
    logged: list[str] = []
    monkeypatch.setitem(sys.modules, "ctypes", fake)  # (imported where it is used)
    monkeypatch.setattr(swallowed_exceptions, "_log_swallow", lambda tag, *_a, **_k: logged.append(tag))
    assert dpi_bootstrap._win32_set_awareness(-4, 2) is False
    assert logged == ["DPI-001"]


@pytest.mark.integration
def test_the_engine_imports_on_a_python_without_ctypes() -> None:
    """dpi_bootstrap is on every engine import path (engine.optional_arcade), a web build's too (CPython-wasm may
    have no ctypes): it imports, and its Win32 call just reports that nothing was set."""
    import os
    import subprocess
    from pathlib import Path

    probe = ("import sys; sys.modules['ctypes'] = None; from engine import dpi_bootstrap; "
             "assert dpi_bootstrap._win32_set_awareness(-1, 0) is False; "
             "dpi_bootstrap.set_process_dpi_unaware(); print('ok')")
    repo = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, "-c", probe], cwd=repo, capture_output=True, text=True, timeout=60,
                         env={**os.environ, "PYTHONPATH": str(repo)})
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr


@pytest.mark.fast
def test_native_pixels_never_comes_too_late_or_off_windows(
        tmp_path, monkeypatch: pytest.MonkeyPatch, fresh_bootstrap: list[tuple[int, int]]) -> None:
    from engine import dpi_bootstrap

    config = _config(tmp_path, '{"native_pixels": true}')
    monkeypatch.setitem(sys.modules, "pyglet", object())  # (pyglet already chose: asking now would be half-done)
    assert dpi_bootstrap.set_game_dpi_mode(config) is False
    assert fresh_bootstrap == [(-1, 0)]

    monkeypatch.setattr(dpi_bootstrap, "_applied", False)
    monkeypatch.delitem(sys.modules, "pyglet")
    monkeypatch.setattr(sys, "platform", "linux")
    assert dpi_bootstrap.set_game_dpi_mode(config) is False
    assert not dpi_bootstrap.native_pixels_active()


@pytest.mark.fast
def test_pyglet_scaling_is_real_only_in_a_native_pixels_game(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from engine import dpi_bootstrap

    pyglet = SimpleNamespace(options=SimpleNamespace(dpi_scaling="stretch"))  # (as arcade's import leaves it)
    monkeypatch.setattr(dpi_bootstrap, "_native", False)
    dpi_bootstrap.apply_pyglet_dpi_scaling(pyglet)
    assert pyglet.options.dpi_scaling == "stretch"
    monkeypatch.setattr(dpi_bootstrap, "_native", True)
    dpi_bootstrap.apply_pyglet_dpi_scaling(pyglet)
    assert pyglet.options.dpi_scaling == "real"


@pytest.mark.fast
def test_the_editor_and_studio_refuse_a_native_pixels_process(tmp_path, monkeypatch: pytest.MonkeyPatch,
                                                              capsys: pytest.CaptureFixture[str]) -> None:
    from engine import dpi_bootstrap
    from engine.game_launch import launch_editor

    monkeypatch.setattr(dpi_bootstrap, "_native", True)
    assert launch_editor(project_root=tmp_path) == 1
    assert "native-pixels" in capsys.readouterr().out


@pytest.mark.fast
def test_the_legacy_editor_never_opens_in_a_native_pixels_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """F4 (every route lands on legacy_editor_allowed and then _enable_editor_mode), even with MESH_LEGACY_EDITOR=1."""
    from types import SimpleNamespace

    from engine import dpi_bootstrap
    from engine.action_runtime.registry import legacy_editor_allowed
    from engine.editor.overlays_modals import _enable_editor_mode

    window = SimpleNamespace(engine_config=SimpleNamespace(_mesh_launch_mode=None), paused=False)
    monkeypatch.setenv("MESH_LEGACY_EDITOR", "1")
    monkeypatch.setattr(dpi_bootstrap, "_native", False)
    assert legacy_editor_allowed(window) is True
    monkeypatch.setattr(dpi_bootstrap, "_native", True)
    assert legacy_editor_allowed(window) is False
    editor = SimpleNamespace(active=False, window=window)
    _enable_editor_mode(editor)
    assert editor.active is False and window.paused is False


@pytest.mark.fast
def test_studio_never_opens_in_a_native_pixels_process(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from engine import dpi_bootstrap
    from engine.studio import open_studio

    monkeypatch.setattr(dpi_bootstrap, "_native", True)
    with pytest.raises(RuntimeError, match="native-pixels"):
        open_studio(SimpleNamespace(), "nowhere", None)


@pytest.mark.fast
def test_main_py_keeps_the_editor_dpi_unaware_and_lets_the_game_choose() -> None:
    """main.py decides before pyglet loads: ``--edit`` (the editor) is always unaware; the game may opt in."""
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "main.py").read_text(encoding="utf-8")
    head = source[:source.index("import argparse")]
    assert 'if "--edit" in sys.argv[1:]:\n    set_process_dpi_unaware()\nelse:\n    set_game_dpi_mode()' in head
    assert "import pyglet" not in head and "engine.game" not in head
    assert "argparse.ArgumentParser(add_help=False, allow_abbrev=False)" in source, "--ed is not --edit"
    assert "player_window=True" in source


@pytest.mark.integration
def test_a_new_games_main_py_lets_the_game_choose(tmp_path) -> None:
    from engine.project_scaffold import create_project

    create_project(tmp_path / "game", "Game", "blank")
    source = (tmp_path / "game" / "main.py").read_text(encoding="utf-8")
    assert "set_game_dpi_mode()" in source and "set_process_dpi_unaware" not in source
    assert source.index("set_game_dpi_mode()") < source.index("from engine.game import")
    assert "player_window=True" in source, "the player's window settings: a game's own window"
