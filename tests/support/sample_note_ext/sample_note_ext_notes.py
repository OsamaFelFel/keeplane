"""A test-only extension: handlers for the `keeplane.turn_notes` group.

Tests put this folder on sys.path; its `.dist-info` folder registers `report`.
Other handlers here are registered by tests in their own `.dist-info` folders.
"""

import time


def report(knowledge_dir, index_dir, task, calls):
    asked = ", ".join("%s(%s)" % (c["tool"], c["argument"]) for c in calls)
    return "task=%s; asked=%s; index=%s" % (task, asked or "nothing", index_dir.name)


def raises(knowledge_dir, index_dir, task, calls):
    raise RuntimeError("secret detail")


def prints(knowledge_dir, index_dir, task, calls):
    print("NOISE ON STDOUT")
    return "printed"


def sleeps(knowledge_dir, index_dir, task, calls):
    time.sleep(30)
    return "late"


def big(knowledge_dir, index_dir, task, calls):
    return "x" * 20000


def unsafe(knowledge_dir, index_dir, task, calls):
    return "see {env:HOME} and {file:/etc/passwd}"


def not_text(knowledge_dir, index_dir, task, calls):
    return 5


def empty(knowledge_dir, index_dir, task, calls):
    return "   "
