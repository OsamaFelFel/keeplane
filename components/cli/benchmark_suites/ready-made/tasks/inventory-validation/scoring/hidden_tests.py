import pytest
from inventory import Inventory


def test_valid_use_still_works():
    stock = Inventory()
    stock.add("bolt", 5)
    stock.add("bolt", 2)
    stock.remove("bolt", 3)
    assert stock.count("bolt") == 4
    assert stock.count("nut") == 0
    assert stock.items() == {"bolt": 4}


def test_names_ignore_case_and_surrounding_whitespace():
    stock = Inventory()
    stock.add(" Widget ", 2)
    stock.add("WIDGET", 3)
    assert stock.count("widget") == 5
    assert stock.count("  wIdGeT") == 5
    assert stock.items() == {"widget": 5}
    stock.remove("Widget  ", 1)
    assert stock.count("widget") == 4


@pytest.mark.parametrize("name", [None, 5, b"bolt", ["bolt"]])
def test_a_name_that_is_not_a_string_raises_type_error(name):
    stock = Inventory()
    for call in (stock.add, stock.remove):
        with pytest.raises(TypeError):
            call(name, 1)
    with pytest.raises(TypeError):
        stock.count(name)


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
def test_a_blank_name_raises_value_error(name):
    stock = Inventory()
    for call in (stock.add, stock.remove):
        with pytest.raises(ValueError):
            call(name, 1)
    with pytest.raises(ValueError):
        stock.count(name)
    assert stock.items() == {}


@pytest.mark.parametrize("quantity", [1.0, "3", None, True, False])
def test_a_quantity_that_is_not_an_int_raises_type_error(quantity):
    stock = Inventory()
    stock.add("bolt", 5)
    for call in (stock.add, stock.remove):
        with pytest.raises(TypeError):
            call("bolt", quantity)
    assert stock.items() == {"bolt": 5}


@pytest.mark.parametrize("quantity", [0, -1, -100])
def test_a_quantity_below_one_raises_value_error(quantity):
    stock = Inventory()
    stock.add("bolt", 5)
    for call in (stock.add, stock.remove):
        with pytest.raises(ValueError):
            call("bolt", quantity)
    assert stock.items() == {"bolt": 5}


def test_removing_too_much_or_an_unknown_item_changes_nothing():
    stock = Inventory()
    stock.add("bolt", 2)
    with pytest.raises(ValueError):
        stock.remove("bolt", 3)
    with pytest.raises(ValueError):
        stock.remove("nut", 1)
    assert stock.items() == {"bolt": 2}
    stock.remove("bolt", 2)
    assert stock.items() == {}
    assert stock.count("bolt") == 0
