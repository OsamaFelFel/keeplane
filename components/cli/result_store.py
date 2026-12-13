"""An installed result store that the tool-result cache can ask (ADR 034 section 8).

A package installed beside Keeplane may register one store under the
entry-point group `keeplane.result_stores`. The entry point loads an object with
`get(key, project_id)` and `put(key, project_id, answer_text, sources)`, or a
class or function that returns one. A factory that takes one argument is given a
``StoreContext``; one that takes none is called without it.

The context holds `server_url` and `token()`, so that a store can call the server's own
routes (for example an installed server app's, under `/api/ext/`). A store should not keep
the token. The program that owns the sign-in gives the context to ``configure``:

- Where the sign-in is held (outside a coding turn), `server_url` is the base address of the
  Keeplane server the developer is signed in to and `token()` returns a current bearer token
  for that sign-in (or None). The token is only returned by that call; it is not in the
  arguments, the environment or any log line.
- In a `keeplane code` turn, the tool server is a separate process the runtime starts, and it
  does not hold the sign-in's token. `server_url` is then the turn's own relay on 127.0.0.1
  (see ``configure_relay``) and `token()` is the turn's one-turn token. That token is in the
  runtime's environment, so a command the model runs can read it too. The relay accepts it
  for this turn only, passes on only GET and POST calls under `/api/ext/` (plain paths: no
  query, `%`, `..` or `//`; never with the header that admin changes carry), adds the
  sign-in itself, follows no redirect, returns only Content-Type and the body (at most 10
  MiB) and gives a call 5 seconds in all.

- `get` returns an entry, or None when it has nothing. An entry is the answer's
  text, or a dict `{"text": str, "sources": [str, ...]}`.
- `put` returns nothing.
- The cache calls ``fetch`` after a local miss and ``send`` after a local write,
  for `keeplane_read`, `keeplane_search` and question-tool answers only. The
  cache calls them from that path alone. ``fetch`` and ``send`` themselves check
  the tool name and the shape of the key, which keeps out the recall tool and a
  recall id; they cannot tell a stored answer for an exact repeat from another
  answer, so that is up to the caller (the cache never passes one).
- At most one store. When more than one is installed, none is used, with one
  warning (a choice between them would be a guess).
- Every call is limited to ``TIMEOUT`` seconds. A failure of any kind, a timeout
  or an answer of the wrong shape counts as a miss (or a skipped write) and
  gives one warning line on standard error. After the first timeout the store is
  not asked again in this process, since its call may still be running. The
  functions here catch what the store raises and do not raise themselves.
- A hit is made safe like any tool answer (`{env:` and `{file:` broken up) and cut
  at ``OUTPUT_LIMIT`` characters.
- `sources` is a list of at most ``MAX_SOURCES`` opaque labels of at most
  ``MAX_LABEL`` characters, single lines of text. Keeplane passes the list on
  unchanged and gives it no meaning. A list with a label that breaks a rule is not
  accepted as a whole (the answer is kept without sources, or the write is skipped).
  Keeplane's own answers have ``REPO_SOURCES``.

An installed store is trusted code. Keeplane only keeps a broken one from harming
the turn.

With no store installed nothing is asked and nothing is sent. ``fetch`` and
``send`` are the hooks for the tool-result cache; they do nothing by themselves.
"""

import re
import sys
import threading

import inspect

if __package__:
    from . import substitution
else:
    import substitution

GROUP = "keeplane.result_stores"
TIMEOUT = 2  # seconds one call to the store may take
MAX_SOURCES = 20
MAX_LABEL = 120
MAX_TEXT = 8 * 1024 * 1024  # characters of one answer written to a store
OUTPUT_LIMIT = 8000  # characters of an answer given back (the tool server's limit)
REPO_SOURCES = ["repo"]
KEY = re.compile(r"[0-9a-f]{64}")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
# The tools whose answers a store may hold. Only the tool name is checked here: the
# recall tool is not among them, and the cache passes no other kind of entry.
SEARCH_TOOLS = ("keeplane_read", "keeplane_search")
QUESTION_TOOL = re.compile(r"^(?:keeplane_)?kb_[a-z0-9_]{1,40}$")

_loaded = {}
_context = {}


class StoreContext:
    """What a store may use to reach the developer's Keeplane server."""

    def __init__(self, server_url, token):
        self.server_url = server_url
        self._token = token

    def token(self):
        """A bearer token for the server, or None. Where the sign-in is held, it is the
        sign-in's current token. In a coding turn it is the one-turn token of the turn's
        relay (see the module docstring), which is in the runtime's environment."""
        try:
            value = self._token()
        except Exception:  # a failed refresh is no token, never an error here
            return None
        return value if isinstance(value, str) and value else None

    def __repr__(self):
        return "StoreContext(%r)" % self.server_url


def configure(server_url, token):
    """Give stores their context: the server's base URL and a callable returning a
    current bearer token. Forgets a store loaded earlier."""
    _loaded.clear()
    if isinstance(server_url, str) and callable(token):
        _context["value"] = StoreContext(server_url.rstrip("/"), token)
    else:
        _context.pop("value", None)


def relay_context():
    """The ``StoreContext`` of this turn's relay, or None. For Keeplane's own tools that
    call the server through it (web access); a store gets the context from its factory."""
    return _context.get("value")


def configure_relay(url, token):
    """Give stores a context from the address of the turn's loopback relay and the one-turn
    token the runtime was started with. Anything else (another address, no token) configures
    nothing."""
    head, tail = "http://127.0.0.1:", "/keeplane-server"
    port = url[len(head) : -len(tail)] if isinstance(url, str) else ""
    if (
        isinstance(token, str)
        and token
        and port.isdigit()
        and len(port) <= 5
        and url == head + port + tail
    ):
        configure(url, lambda: token)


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


def takes_context(factory):
    try:
        parameters = inspect.signature(factory).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD, p.VAR_POSITIONAL)
        for p in parameters
    )


def make(loaded):
    """The store object for what an entry point loaded."""
    if (
        hasattr(loaded, "get")
        and hasattr(loaded, "put")
        and not isinstance(loaded, type)
    ):
        return loaded
    if callable(loaded):
        if takes_context(loaded):
            return loaded(_context.get("value"))
        return loaded()
    raise TypeError("neither a store nor a factory")


def load():
    """The one installed store, or None; never raises. The result is kept for the process,
    and is None for the rest of it once a call has timed out."""
    if _loaded.get("timed_out"):
        return None
    if "store" in _loaded:
        return _loaded["store"]
    _loaded["store"] = find()
    return _loaded["store"]


def reset():
    """Forget the loaded store, its context and any timeout (for tests)."""
    _loaded.clear()
    _context.clear()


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
        _loaded["timed_out"] = True  # its call may still be running: ask no more
        return {"error": "timed out after %d seconds" % TIMEOUT}
    return box


def sources_of(value):
    """The labels as given (a new list), or None when any label breaks a rule.

    A label is text of 1 to ``MAX_LABEL`` characters on one line (no control
    characters) that is not blank. Labels are never rewritten.
    """
    if not isinstance(value, (list, tuple)) or len(value) > MAX_SOURCES:
        return None
    for label in value:
        if (
            not isinstance(label, str)
            or not label.strip()
            or len(label) > MAX_LABEL
            or any(ord(c) < 32 or ord(c) == 127 for c in label)
        ):
            return None
    return list(value)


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
        return None
    # A hit is an answer like any other: expansion sequences broken up, then cut.
    text = substitution.neutralise(entry["text"])
    if len(text) > OUTPUT_LIMIT:
        text = (
            text[:OUTPUT_LIMIT].rstrip()
            + "\n[answer cut at %d characters]" % OUTPUT_LIMIT
        )
    entry["text"] = text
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
