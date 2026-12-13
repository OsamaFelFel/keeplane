"""A tiny stock keeper."""


class Inventory:
    """Stock levels by item name."""

    def __init__(self):
        self._stock = {}

    def add(self, name, quantity):
        """Add ``quantity`` units of the item called ``name``."""
        self._stock[name] = self._stock.get(name, 0) + quantity

    def remove(self, name, quantity):
        """Take ``quantity`` units of ``name`` out of stock."""
        self._stock[name] -= quantity

    def count(self, name):
        """Units in stock of ``name``; 0 for an item never added."""
        return self._stock.get(name, 0)

    def items(self):
        """A copy of all stock levels, as ``{name: units}``."""
        return dict(self._stock)
