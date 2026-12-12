"""A test-only result store, registered under `keeplane.result_stores`.

Tests put this folder on sys.path. `FACTORY` builds a store that keeps entries in
a dict and records every call; other objects here are registered by tests in
their own `.dist-info` folders.
"""

import time

CALLS = []


class Store:
    def __init__(self):
        self.rows = {}

    def get(self, key, project_id):
        CALLS.append(("get", key, project_id))
        return self.rows.get((key, project_id))

    def put(self, key, project_id, answer_text, sources):
        CALLS.append(("put", key, project_id, answer_text, sources))
        self.rows[(key, project_id)] = {"text": answer_text, "sources": sources}


class Failing(Store):
    def get(self, key, project_id):
        raise RuntimeError("secret detail")

    def put(self, key, project_id, answer_text, sources):
        raise RuntimeError("secret detail")


class Slow(Store):
    def get(self, key, project_id):
        time.sleep(3)
        return {"text": "late", "sources": []}

    def put(self, key, project_id, answer_text, sources):
        time.sleep(3)


class Printing(Store):
    def get(self, key, project_id):
        print("NOISE ON STDOUT")
        return "printed"


class Odd(Store):
    def get(self, key, project_id):
        return 5


CONTEXTS = []


def context_factory(context):
    CONTEXTS.append(context)
    return Store()


class Hostile(Store):
    def get(self, key, project_id):
        return {
            "text": "see {env:HOME} and {file:/etc/passwd} " + "x" * 20000,
            "sources": [],
        }


def factory():
    return Store()


def broken_factory():
    raise ValueError("no")


FACTORY = factory
CONTEXT_FACTORY = context_factory
HOSTILE = Hostile
CLASS = Store
INSTANCE = Store()
FAILING = Failing
SLOW = Slow
PRINTING = Printing
ODD = Odd
BROKEN = broken_factory
NOT_A_STORE = 7
