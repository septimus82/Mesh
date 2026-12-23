from __future__ import annotations

import arcade


class _Console:
    active = False

    def toggle(self) -> None:  # pragma: no cover
        return

    def process_key(self, _key: int, _mod: int) -> bool:  # pragma: no cover
        return False


class _UI:
    input_blocked = False

    def on_key_press(self, _key: int, _mod: int) -> bool:  # pragma: no cover
        return False


class _Editor:
    active = False


class _Controller:
    def __init__(self, window, manager) -> None:
        self.window = window
        self.manager = manager
        self._keys: set[int] = set()

    def is_input_locked(self) -> bool:
        return False


def test_interact_uses_configured_keybind(monkeypatch) -> None:
    import engine.interaction
    from engine.input import InputManager
    from engine.input_runtime import capture_runtime as input_capture

    monkeypatch.setattr(
        engine.interaction,
        "perform_interaction",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("router must not execute interaction")),
    )

    class _Window:
        show_debug = False
        console_controller = _Console()
        ui_controller = _UI()
        editor_controller = _Editor()
        cutscene_controller = None

    manager = InputManager()
    manager.bind("interact", arcade.key.K)
    controller = _Controller(_Window(), manager)

    assert input_capture.handle_key_press(controller, arcade.key.K, 0) is False
    assert not hasattr(controller.window, "_mesh_interact_consumed")
    assert arcade.key.K in controller._keys
    assert arcade.key.K in controller.manager.get_keys_down()
