"""An installed result store that the tool-result cache can ask (ADR 034 section 8).

A package installed beside Keeplane may register one store under the
entry-point group `keeplane.result_stores`. The entry point loads an object with
`get(key, project_id)` and `put(key, project_id, answer_text, sources)`, or a
class or function that returns one when called with no arguments.

- `get` returns an entry, or None when it has nothing. An entry is the answer's
  text, or a dict `{"text": str, "sources": [str, ...]}`.
- `put` returns nothing.
- The cache calls ``fetch`` after a local miss and ``send`` after a local write,
  for `keeplane_read`, `keeplane_search` and question-tool answers only. A
  recall entry, or a stored answer for an exact repeat, is never given to a
  store: ``fetch`` and ``send`` refuse them, whatever the caller passes.
- At most one store. When more than one is installed, none is used, with one
  warning (a choice between them would be a guess).
- Every call is limited to ``TIMEOUT`` seconds. A failure of any kind, a timeout
  or an answer of the wrong shape counts as a miss (or a skipped write) and
  gives one warning line on standard error. Nothing here raises.
- `sources` is a list of at most ``MAX_SOURCES`` opaque labels of at most
  ``MAX_LABEL`` characters. Keeplane passes the list on unchanged and gives it no
  meaning, apart from making each label safe text. Keeplane's own answers have
  ``REPO_SOURCES``.

An installed store is trusted code. Keeplane only keeps a broken one from harming
the turn.

With no store installed nothing is asked and nothing is sent.
"""

import re
import sys
import threading

if __package__:
    from . import knowledge_text
else:
    import knowledge_text

GROUP = "keeplane.result_stores"
TIMEOUT = 2  # seconds one call to the store may take
MAX_SOURCES = 20
MAX_LABEL = 120
MAX_TEXT = 8 * 1024 * 1024  # characters of one answer
REPO_SOURCES = ["repo"]
KEY = re.compile(r"[0-9a-f]{64}")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
# The answers a store may hold. Recall entries (keeplane_recall) and stored answers
# for exact repeats are never among them.
SEARCH_TOOLS = ("keeplane_read", "keeplane_search")
QUESTION_TOOL = re.compile(r"^(?:keeplane_)?kb_[a-z0-9_]{1,40}$")

_loaded = {}


def warn(reason):
    print("Keeplane: result store: %s" % reason, file=sys.stderr)


def allowed(tool):
    """Whether a store may be asked about this tool's answers."""
    return isinstance(tool, str) and (
        tool in SEARCH_TOOLS or bool(QUESTION_TOOL.match(tool))
    )


def entry_points():
    from importlib import metadata

    found = metadata.entry_points()
    if hasattr(found, "select"):
        chosen = found.select(group=GROUP)
    else:
        chosen = found.get(GROUP, ())
    return sorted(chosen, key=lambda point: (point.name, point.value))


def make(loaded):
    """The store object for what an entry point loaded."""
    if (
        hasattr(loaded, "get")
        and hasattr(loaded, "put")
        and not isinstance(loaded, type)
    ):
        return loaded
    if callable(loaded):
        return loaded()
    raise TypeError("neither a store nor a factory")


def load():
    """The one installed store, or None; never raises. The result is kept for the process."""
    if "store" in _loaded:
        return _loaded["store"]
    _loaded["store"] = find()
    return _loaded["store"]


def reset():
    """Forget the loaded store (for tests)."""
    _loaded.clear()


def find():
    try:
        points = entry_points()
    except Exception as error:
        warn("the entry points could not be read (%s)" % type(error).__name__)
        return None
    if not points:
        return None
    if len(points) > 1:
        warn(
            "%d stores are installed (%s); only one is used, so none is"
            % (len(points), ", ".join(point.name for point in points))
        )
        return None
    point = points[0]
    box = guarded(lambda: make(point.load()))
    if "value" not in box:
        warn("%s was not used (%s)" % (point.name, box["error"]))
        return None
    store = box["value"]
    if not callable(getattr(store, "get", None)) or not callable(
        getattr(store, "put", None)
    ):
        warn("%s was not used (it has no get and put)" % point.name)
        return None
    return store


def guarded(function):
    """``{"value": x}`` or ``{"error": reason}``: the call, in a thread, ``TIMEOUT`` seconds
    at most, with standard output kept off the tool server's channel."""
    box = {}

    def work():
        try:
            box["value"] = function()
        except BaseException as error:  # whatever it raises is a miss
            box["error"] = type(error).__name__

    thread = threading.Thread(target=work, daemon=True)
    saved = sys.stdout
    sys.stdout = sys.stderr
    try:
        thread.start()
        thread.join(TIMEOUT)
    finally:
        # A call that is still running keeps standard output redirected.
        if not thread.is_alive():
            sys.stdout = saved
    if thread.is_alive():
        return {"error": "timed out after %d seconds" % TIMEOUT}
    return box


def sources_of(value):
    """The list of labels, made safe, or None when it is not a valid list."""
    if not isinstance(value, (list, tuple)) or len(value) > MAX_SOURCES:
        return None
    labels = []
    for label in value:
        if not isinstance(label, str):
            return None
        text = knowledge_text.neutral(" ".join(label.split()), 10 * MAX_LABEL)
        if not text or len(text) > MAX_LABEL:
            return None
        labels.append(text)
    return labels


def split_answer(value):
    """``(text, sources)`` for what a question tool's handler returned.

    A handler returns text, or ``{"text": str, "sources": [str, ...]}``. Sources
    that break the rules (too many, too long, not text) are dropped with a warning
    and the text is kept. Returns ``(None, [])`` when there is no text.
    """
    if isinstance(value, str):
        return value, []
    if isinstance(value, dict) and isinstance(value.get("text"), str):
        extra = value.get("sources", [])
        labels = sources_of(extra)
        if labels is None:
            warn(
                "an answer's sources were ignored (at most %d labels of at most %d characters)"
                % (MAX_SOURCES, MAX_LABEL)
            )
            labels = []
        return value["text"], labels
    return None, []


def entry_of(value):
    """``{"text", "sources"}`` for what the store's get returned, or None."""
    text, labels = split_answer(value)
    if text is None or not text or len(text) > MAX_TEXT:
        return None
    return {"text": text, "sources": labels}


def valid_request(tool, key, project_id):
    return (
        allowed(tool)
        and isinstance(key, str)
        and bool(KEY.fullmatch(key))
        and isinstance(project_id, str)
        and bool(PROJECT.fullmatch(project_id))
    )


def fetch(tool, key, project_id):
    """The hook the cache calls after a local miss: an entry, or None (a miss).

    ``key`` is the 64-hex key of the answer. A recall id (16 hex), a tool that is
    not allowed or an invalid project id is never sent to the store.
    """
    if not valid_request(tool, key, project_id):
        return None
    store = load()
    if store is None:
        return None
    box = guarded(lambda: store.get(key, project_id))
    if "error" in box:
        warn("a read was treated as a miss (%s)" % box["error"])
        return None
    if box["value"] is None:
        return None
    entry = entry_of(box["value"])
    if entry is None:
        warn("a read was treated as a miss (the entry was not valid)")
    return entry


def send(tool, key, project_id, text, sources):
    """The hook the cache calls after a local write. Returns True when the store took it."""
    if not valid_request(tool, key, project_id) or not isinstance(text, str):
        return False
    if len(text) > MAX_TEXT:
        return False
    store = load()
    if store is None:
        return False
    labels = sources_of(sources)
    if labels is None:
        warn("a write was skipped (the sources are not valid)")
        return False
    box = guarded(lambda: store.put(key, project_id, text, labels))
    if "error" in box:
        warn("a write was skipped (%s)" % box["error"])
        return False
    return True
