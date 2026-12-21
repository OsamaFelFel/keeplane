"""Test-only cost sources, registered by tests through `keeplane.cost_sources`.

`FLAT` is a working second source that lives outside `components/`. The others are
broken in one way each, to show that a bad source is left out and named.
"""

from datetime import date
from decimal import Decimal

DAY = date(2026, 1, 1)


class FlatRates:
    """Answers questions 0 and 4: tokens from `{"in": n, "out": n}` and one rate card."""

    id = "flat-rates"
    answers = frozenset({0, 4})

    def __init__(self):
        from importlib import import_module

        # The interface of whichever side asked: the server's or the command line's.
        self.module = None
        for name in ("common.cost_source", "components.cli.cost_source"):
            try:
                self.module = import_module(name)
                break
            except ImportError:
                continue

    def usage(self, answer):
        if not isinstance(answer, dict):
            return None
        used, out = answer.get("in"), answer.get("out")
        if type(used) is not int or type(out) is not int or used < 0 or out < 0:
            return None
        return self.module.Tokens(used, 0, 0, out, True, False)

    def charge_fields(self):
        return {}

    def charge(self, usage, headers):
        return None

    def reading(self, connection):
        return None

    def report(self, connection, start, end):
        return None

    def rates(self, connection, model, on):
        if model != "flat-model":
            return None
        return self.module.Rates(
            Decimal("1"), Decimal("2"), None, None, "flat card", DAY
        )


class SameId(FlatRates):
    """Takes an id that is already taken."""


class BadId(FlatRates):
    id = "Not A Valid Id"


class MissingMethod:
    id = "missing-method"
    answers = frozenset({4})


class RaisesOnBuild:
    id = "raises-on-build"
    answers = frozenset({4})

    def __init__(self):
        raise RuntimeError("secret text that a warning must not show")


class AnswersNothing(FlatRates):
    id = "answers-nothing"
    answers = frozenset()


class ExitsOnBuild:
    id = "exits-on-build"
    answers = frozenset({4})

    def __init__(self):
        raise SystemExit(3)


class _HashFails(str):
    def __hash__(self):
        raise RuntimeError("no hash")


class StrangeId(FlatRates):
    id = _HashFails("strange-id")


class ReservedId(FlatRates):
    id = "price-list"


class ReservedCli(FlatRates):
    id = "standard-usage"


class BoolAnswers(FlatRates):
    id = "bool-answers"
    answers = frozenset({True})


class LongId(FlatRates):
    id = "a" * 41


class FunctionMade:
    """Not a class: the entry point is a function that returns the source."""


def make_function_made():
    return FlatRates()


FUNCTION = make_function_made
