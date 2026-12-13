"""Test-only access layers, registered under `keeplane.access_layers` by the tests."""

import time

SEEN = []


def only_a(context, kind, offered):
    SEEN.append((dict(context), kind, list(offered)))
    return [item for item in offered if str(item).startswith("a")]


def with_reasons(context, kind, offered):
    kept = [item for item in offered if item != "blocked"]
    return kept, {
        "blocked": "not on the list\x1b[31m\n" + "x" * 300,
        "ghost": "never offered",
    }


def adds_unoffered(context, kind, offered):
    return list(reversed(offered)) + ["invented"]


def raising(context, kind, offered):
    raise RuntimeError("secret detail")


def slow(context, kind, offered):
    time.sleep(3)
    return list(offered)


def not_a_list(context, kind, offered):
    return "everything"


def returns_none(context, kind, offered):
    return None


def drop_b(context, kind, offered):
    SEEN.append(("drop_b", list(offered)))
    return [item for item in offered if item != "b-model"]


def drop_c(context, kind, offered):
    SEEN.append(("drop_c", list(offered)))
    return [item for item in offered if item != "c-model"]


def keep_all(context, kind, offered):
    SEEN.append(("keep_all", list(offered)))
    return list(offered)


def drop_pair(context, kind, offered):
    return [pair for pair in offered if list(pair)[1] != "bad"]


class Object:
    def restrict(self, context, kind, offered):
        return [item for item in offered if item != "x"]


ONLY_A = only_a
WITH_REASONS = with_reasons
ADDS_UNOFFERED = adds_unoffered
RAISING = raising
SLOW = slow
NOT_A_LIST = not_a_list
RETURNS_NONE = returns_none
DROP_B = drop_b
DROP_C = drop_c
KEEP_ALL = keep_all
DROP_PAIR = drop_pair
OBJECT = Object()
NOT_CALLABLE = 5


def sleepy(context, kind, offered):
    time.sleep(0.4)
    return list(offered)


def sleepy_too(context, kind, offered):
    time.sleep(0.4)
    return list(offered)


STARTS = []


def stuck(context, kind, offered):
    STARTS.append(1)
    time.sleep(2)
    return list(offered)


SLEEPY = sleepy
SLEEPY_TOO = sleepy_too
STUCK = stuck
