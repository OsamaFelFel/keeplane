"""A test-only extension: tool objects for the `keeplane.knowledge_tools` group.

Tests put this folder on sys.path; its `.dist-info` folder registers `ECHO`.
Other objects here are registered by tests in their own `.dist-info` folders.
"""

import time


class Tool:
    def __init__(
        self, name, handler, description="Echoes the question.", argument="text"
    ):
        self.name = name
        self.description = description
        self.argument = argument
        self.argument_description = "Any short text"
        self.handler = handler


def echo(knowledge_dir, index_dir, value):
    return "echo: %s (index %s)" % (value, index_dir.name)


def read_extension_data(knowledge_dir, index_dir, value):
    return (index_dir / "extensions" / value).read_text()


def raises(knowledge_dir, index_dir, value):
    raise RuntimeError("secret detail {env:HOME}")


def prints(knowledge_dir, index_dir, value):
    print("NOISE ON STDOUT")
    return "printed"


def sleeps(knowledge_dir, index_dir, value):
    time.sleep(3)
    return "late"


def long_answer(knowledge_dir, index_dir, value):
    return "x" * 20000


def unsafe(knowledge_dir, index_dir, value):
    return "see {env:HOME} and {FILE:/etc/passwd}"


def not_text(knowledge_dir, index_dir, value):
    return 5


ECHO = Tool("kb_echo", echo)
READ = Tool("kb_read_data", read_extension_data)
RAISES = Tool("kb_raises", raises)
PRINTS = Tool("kb_prints", prints)
SLEEPS = Tool("kb_sleeps", sleeps)
LONG = Tool("kb_long", long_answer)
UNSAFE = Tool("kb_unsafe", unsafe, "Safe {env:HOME} text README.md starts here")
NOT_TEXT = Tool("kb_not_text", not_text)
BAD_NAME = Tool("KB_Bad-Name", echo)
CLASH = Tool("kb_uses", echo)
LONG_DESCRIPTION = Tool("kb_wordy", echo, "d" * 201)


def with_sources(knowledge_dir, index_dir, value):
    return {"text": "sourced: %s" % value, "sources": ["alpha", "beta {env:HOME}"]}


def with_bad_sources(knowledge_dir, index_dir, value):
    return {"text": "kept text", "sources": ["x" * 121]}


def without_text(knowledge_dir, index_dir, value):
    return {"sources": ["alpha"]}


SOURCED = Tool("kb_sourced", with_sources)
BAD_SOURCES = Tool("kb_bad_sources", with_bad_sources)
NO_TEXT = Tool("kb_no_text", without_text)
