"""TD2-S7 / C-04: a behaviour whose constructor fails is reported once and left out; never retried without its config.

``create_behaviour`` used to catch a ``TypeError`` from the constructor, print an INFO line blaming config kwargs and
build the behaviour again as ``cls(entity, window)``. In practice that caught bugs inside constructors: the behaviour
ran on defaults (the authored values ignored), and ``entity_factory`` then stamped the authored config onto its
``.config``, so inspectors, save and the AI saw values it never got. Now every constructor failure goes through the one
report (``behaviours.construction_failed``, S3), and the entity loads without that behaviour. A class whose
``__init__`` doesn't accept config is told the fix (add ``**config``), found from its signature before it is called.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from engine import diagnostics
from engine.behaviours import registry
from engine.behaviours.base import Behaviour
from engine.scene_controller_parts import entity_factory

pytestmark = pytest.mark.fast

SPEED = [{"name": "speed", "type": "float", "default": 1.0}]
GUARD = SimpleNamespace(mesh_name="Guard", mesh_id="guard")


def _register(monkeypatch: pytest.MonkeyPatch, cls: type, fields: list[dict[str, Any]] | None = None) -> str:
    """``cls`` as this test's behaviour (``S7Test``), with ``fields`` as its config schema."""
    name = "S7Test"
    monkeypatch.setitem(registry.BEHAVIOUR_REGISTRY, name, cls)
    monkeypatch.setitem(registry._NAME_ALIASES, name.lower(), name)
    monkeypatch.setitem(registry._BEHAVIOUR_INFO, name,
                        registry.BehaviourInfo(name=name, description="", config_fields=list(fields or [])))
    return name


def _reports(since: int) -> list[diagnostics.Diagnostic]:
    return [d for d in diagnostics.get_sink().since(since) if d.code == "behaviours.construction_failed"]


def test_a_type_error_inside_the_constructor_is_reported_once_and_never_retried(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[dict[str, Any]] = []

    class Broken(Behaviour):
        def __init__(self, entity: Any, window: Any, **config: Any) -> None:
            calls.append(config)
            raise TypeError("unsupported operand type(s) for +: 'int' and 'str'")

    name = _register(monkeypatch, Broken, SPEED)
    seq = diagnostics.get_sink().seq

    assert registry.create_behaviour(name, GUARD, None, config={"speed": 3}) is None

    assert calls == [{"speed": 3.0}], "built once, with its config: never again without it"
    [report] = _reports(seq)
    assert report.message == ("Behaviour 'S7Test' on 'Guard' failed to start: "
                              "TypeError: unsupported operand type(s) for +: 'int' and 'str'")
    assert dict(report.context) == {"behaviour": "S7Test", "entity": "Guard", "exception": "TypeError"}
    assert "add `**config`" not in report.message, "the signature takes config: the hint would be wrong"
    assert "does not accept config kwargs" not in capsys.readouterr().out


def test_a_constructor_that_fails_only_with_its_config_is_not_built_on_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """The old retry succeeded here: the behaviour ran on its defaults, the authored speed ignored."""
    built: list[float] = []

    class Picky(Behaviour):
        def __init__(self, entity: Any, window: Any, **config: Any) -> None:
            if config:
                raise TypeError("speed must be a whole number")
            built.append(1.0)

    name = _register(monkeypatch, Picky, SPEED)
    seq = diagnostics.get_sink().seq

    assert registry.create_behaviour(name, GUARD, None, config={"speed": 3}) is None
    assert built == [] and len(_reports(seq)) == 1


def test_a_signature_without_config_is_told_the_fix_and_never_called(monkeypatch: pytest.MonkeyPatch,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    called: list[bool] = []

    class Legacy:
        def __init__(self, entity: Any, window: Any) -> None:
            called.append(True)

    name = _register(monkeypatch, Legacy, SPEED)
    seq = diagnostics.get_sink().seq

    assert registry.create_behaviour(name, GUARD, None, config={"speed": 3}) is None

    assert called == [], "not built without its config (its speed would be lost)"
    [report] = _reports(seq)
    assert report.message.startswith("Behaviour 'S7Test' on 'Guard' failed to start: TypeError: ")
    assert "add `**config` to its `__init__`" in report.message and report.hint and "**config" in report.hint
    assert dict(report.context)["exception"] == "TypeError"
    assert "does not accept config kwargs" not in capsys.readouterr().out


def test_a_class_without_config_and_with_nothing_to_configure_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    class Plain:
        def __init__(self, entity: Any, window: Any) -> None:
            self.entity = entity

    name = _register(monkeypatch, Plain)
    seq = diagnostics.get_sink().seq
    made = registry.create_behaviour(name, GUARD, None)
    assert isinstance(made, Plain) and made.entity is GUARD and made.config == {} and _reports(seq) == []


def test_a_type_error_in_the_body_of_a_class_without_config_gets_no_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its signature takes what it is given (its one parameter by name): the error is the body's own."""

    class Named:
        def __init__(self, entity: Any, window: Any, speed: float = 1.0) -> None:
            raise TypeError("'NoneType' object is not subscriptable")

    name = _register(monkeypatch, Named, SPEED)
    seq = diagnostics.get_sink().seq
    assert registry.create_behaviour(name, GUARD, None, config={"speed": 2}) is None
    [report] = _reports(seq)
    assert report.message.endswith("TypeError: 'NoneType' object is not subscriptable") and not report.hint


def test_a_behaviours_config_is_what_it_was_built_with(monkeypatch: pytest.MonkeyPatch) -> None:
    """Inspectors, save and the AI read ``behaviour.config``: the values the constructor got (coerced to the schema),
    never the authored text laid over them."""
    got: list[dict[str, Any]] = []

    class Mover(Behaviour):
        def __init__(self, entity: Any, window: Any, **config: Any) -> None:
            super().__init__(entity, window, **config)
            got.append(dict(config))

    name = _register(monkeypatch, Mover, SPEED)
    sprite = SimpleNamespace(mesh_name="Guard", mesh_id="guard")
    host = SimpleNamespace(window=None)

    [made] = entity_factory._create_behaviour_instances(host, sprite, [name], {name: {"type": name, "speed": "3"}})

    assert got == [{"speed": 3.0}]
    assert made.config == {"speed": 3.0}, "the coerced value it was built with, not the authored '3' (nor 'type')"


# ---------------------------------------------------------------- S12: the signature is read only after a TypeError

def test_a_behaviour_that_builds_never_has_its_signature_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """S12 (S7 follow-up): the signature check left the normal path (~32 µs a behaviour, on every room load)."""

    class Mover(Behaviour):
        def __init__(self, entity: Any, window: Any, **config: Any) -> None:
            super().__init__(entity, window, **config)

    name = _register(monkeypatch, Mover, SPEED)
    monkeypatch.setattr(registry.inspect, "signature", lambda *_a, **_k: pytest.fail("signature read"))
    assert isinstance(registry.create_behaviour(name, GUARD, None, config={"speed": 3}), Mover)


def _takes_config(init: Any) -> Any:
    """A decorator whose wrapper takes the config itself (``functools.wraps``: the signature says ``init``'s)."""
    import functools

    @functools.wraps(init)
    def wrapper(self: Any, entity: Any, window: Any, **config: Any) -> None:
        self.speed = config.get("speed")
        init(self, entity, window)

    return wrapper


def test_a_decorated_init_whose_signature_says_less_than_it_takes_is_built(monkeypatch: pytest.MonkeyPatch) -> None:
    """S7's pre-check read ``(entity, window)`` from ``__wrapped__`` and refused it, never calling it."""

    class Decorated:
        @_takes_config
        def __init__(self, entity: Any, window: Any) -> None:
            self.entity = entity

    class Lying:
        __signature__ = __import__("inspect").Signature()  # (says it takes nothing)

        def __init__(self, entity: Any, window: Any, **config: Any) -> None:
            self.speed = config["speed"]

    for cls in (Decorated, Lying):
        name = _register(monkeypatch, cls, SPEED)
        seq = diagnostics.get_sink().seq
        made = registry.create_behaviour(name, GUARD, None, config={"speed": 3})
        assert isinstance(made, cls) and made.speed == 3.0 and _reports(seq) == [], cls.__name__


@pytest.mark.parametrize("key", ["entity", "window"])
def test_a_config_key_named_like_an_argument_gets_the_real_error(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    """Not the ``**config`` hint: the class does take config; the key clashes with the argument."""

    class Mover(Behaviour):
        def __init__(self, entity: Any, window: Any, **config: Any) -> None:
            super().__init__(entity, window, **config)

    class Legacy:
        def __init__(self, entity: Any, window: Any) -> None:
            pass

    for cls in (Mover, Legacy):
        name = _register(monkeypatch, cls, [{"name": key, "type": "string", "default": "x"}])
        seq = diagnostics.get_sink().seq
        assert registry.create_behaviour(name, GUARD, None, config={key: "x"}) is None
        [report] = _reports(seq)
        assert f"got multiple values for argument '{key}'" in report.message and not report.hint, cls.__name__


def test_a_class_that_doesnt_take_entity_and_window_is_reported_without_the_config_hint(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """(S7 review, mutant C) Its own TypeError is said, once: adding ``**config`` wouldn't fix it."""
    called: list[bool] = []

    class Wrong:
        def __init__(self, entity: Any) -> None:
            called.append(True)

    name = _register(monkeypatch, Wrong, SPEED)
    seq = diagnostics.get_sink().seq
    assert registry.create_behaviour(name, GUARD, None, config={"speed": 3}) is None
    [report] = _reports(seq)
    assert called == [] and "TypeError: " in report.message and not report.hint
    assert "add `**config`" not in report.message
