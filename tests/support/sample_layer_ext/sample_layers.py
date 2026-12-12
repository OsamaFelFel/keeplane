"""Test-only settings layers, registered under `keeplane.settings_layers` by the tests."""

import time

SEEN = []


def narrowing(context, use_case):
    SEEN.append((dict(context), use_case))
    return {
        "ceilings": {"stored_answers": False, "trimming": True},
        "choices": {"tool_result_cache": False},
    }


def widening(context, use_case):
    return {
        "ceilings": {"similar_answers": True, "stored_answers": True},
        "choices": {"similar_answers": True, "stored_answers": True},
    }


def raising(context, use_case):
    raise RuntimeError("secret detail")


def slow(context, use_case):
    time.sleep(3)
    return {"ceilings": {"trimming": False}}


def slow_too(context, use_case):
    time.sleep(3)
    return {}


def not_a_dict(context, use_case):
    return ["trimming"]


def junk(context, use_case):
    return {
        "ceilings": {"made_up": False, "trimming": "no", "provider_caching": 0},
        "choices": "all",
    }


def mutating(context, use_case):
    context["project_id"] = "changed"
    return {}


class Object:
    def layer(self, context, use_case):
        return {"ceilings": {"knowledge_layers": False}}


NARROWING = narrowing
WIDENING = widening
RAISING = raising
SLOW = slow
SLOW_TOO = slow_too
NOT_A_DICT = not_a_dict
JUNK = junk
MUTATING = mutating
OBJECT = Object()
NOT_CALLABLE = 5
