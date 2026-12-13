"""A tiny stock keeper."""


def _name(name):
    if not isinstance(name, str):
        raise TypeError("name must be a string")
    cleaned = name.strip().lower()
    if not cleaned:
        raise ValueError("name must not be blank")
    return cleaned


def _quantity(quantity):
    if not isinstance(quantity, int) or isinstance(quantity, bool):
        raise TypeError("quantity must be an int")
    if quantity <= 0:
        raise ValueError("quantity must be at least 1")
    return quantity


class Inventory:
    """Stock levels by item name."""

    def __init__(self):
        self._stock = {}

    def add(self, name, quantity):
        """Add ``quantity`` units of the item called ``name``."""
        name, quantity = _name(name), _quantity(quantity)
        self._stock[name] = self._stock.get(name, 0) + quantity

    def remove(self, name, quantity):
        """Take ``quantity`` units of ``name`` out of stock."""
        name, quantity = _name(name), _quantity(quantity)
        if self._stock.get(name, 0) < quantity:
            raise ValueError("not enough stock")
        self._stock[name] -= quantity
        if not self._stock[name]:
            del self._stock[name]

    def count(self, name):
        """Units in stock of ``name``; 0 for an item never added."""
        return self._stock.get(_name(name), 0)

    def items(self):
        """A copy of all stock levels, as ``{name: units}``."""
        return dict(self._stock)
