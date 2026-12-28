"""What a shop and a switch take from the facts a save carries: only sense, never a crash (a hand-edited or newer save)."""

from __future__ import annotations

import types
from typing import Any

import pytest

from engine.behaviours.toggle_switch import ToggleSwitch
from engine.behaviours.vendor import Vendor

pytestmark = pytest.mark.fast


def _shop(**settings: Any) -> Vendor:
    window = types.SimpleNamespace(event_bus=None, ui_controller=None)
    stock = [{"item_id": "a", "price": 1, "quantity": 3}, {"item_id": "a", "price": 1, "quantity": 2},
             {"item_id": "b", "price": 1, "quantity": -1}, {"item_id": "c", "price": 1, "quantity": 0}]
    return Vendor(types.SimpleNamespace(name="s", properties={}), window, stock=stock, **settings)


def _left(shop: Vendor) -> list[int]:
    return [e["quantity"] for e in shop.stock]


def test_what_was_bought_comes_off_the_first_entries_never_below_nothing() -> None:
    shop = _shop()
    shop.apply_facts({"bought": {"a": 4, "b": 9, "gone": 2}})
    assert _left(shop) == [0, 1, -1, 0] and shop.bought == {"a": 4, "b": 9, "gone": 2}
    shop.apply_facts({"bought": {"a": 99}})
    assert _left(shop) == [0, 0, -1, 0]


@pytest.mark.parametrize("junk", [None, "a", 3, [], {"a": "2"}, {"a": -1}, {"a": True}, {"a": 1.5}, {1: 1}])
def test_nothing_that_is_not_a_count_changes_the_stock(junk: Any) -> None:
    shop = _shop()
    shop.apply_facts({"bought": junk})
    assert _left(shop) == [3, 2, -1, 0]


def test_a_shop_that_restocks_takes_nothing() -> None:
    shop = _shop(restock=True)
    shop.apply_facts({"bought": {"a": 5}})
    assert _left(shop) == [3, 2, -1, 0] and shop.restock is True


def test_a_switch_takes_a_position_as_true_or_false() -> None:
    entity = types.SimpleNamespace(mesh_entity_data={}, mesh_name="lever")
    switch = ToggleSwitch(entity, types.SimpleNamespace(), initial_state=False)
    for value, expected in ((True, True), (0, False), ("yes", True), (None, False)):
        switch.apply_facts({"state": value})
        assert switch.state is expected
    switch.apply_facts({})
    assert switch.state is False
