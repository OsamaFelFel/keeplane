"""The numbers a benchmark task needs from the turn: how the gateway answered, and why it stopped.

A benchmark run names a file in ``KEEPLANE_BENCHMARK_ANSWERS_FILE``; ``keeplane code``
then writes one small JSON object of numbers there on every exit (a finished turn, a
timeout, an advisor that could not answer, an expired sign-in). Nothing is printed, and
no text from a provider is ever kept. Without the variable none of this runs.

The object: ``ok``, ``client`` and ``server`` (answers of class 2xx, 4xx and 5xx), ``last``
(the status of the last answer, or null), ``last_model`` (the model that answer was for) and
``cause`` (null, ``sign_in`` when Keeplane's own sign-in expired, or ``not_allowed`` when
Keeplane did not allow the model).
"""

import json
import os
import tempfile

ENV = "KEEPLANE_BENCHMARK_ANSWERS_FILE"
CAUSES = ("sign_in", "not_allowed")
MAX_BYTES = 2048
MAX_COUNT = 10**9


def _path():
    path = os.environ.get(ENV)
    return path if path and os.path.isabs(path) else None


def _load(path):
    try:
        with open(path, "rb") as stream:
            data = json.loads(stream.read(MAX_BYTES))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, data):
    """Replace the file whole; any problem is silent (the benchmark treats it as unknown)."""
    try:
        handle, name = tempfile.mkstemp(prefix=".answers-", dir=os.path.dirname(path))
        try:
            with os.fdopen(handle, "w") as stream:
                stream.write(json.dumps(data, separators=(",", ":")))
            os.replace(name, path)
        except BaseException:
            try:
                os.unlink(name)
            except OSError:
                pass
            raise
    except (OSError, ValueError):
        pass


def write(by_class, last, last_model=None):
    """Record the relay's numbers; a cause already recorded stays."""
    path = _path()
    if path is None:
        return
    data = _load(path)
    data.update(ok=by_class["2xx"], client=by_class["4xx"], server=by_class["5xx"],
                last=last, last_model=last_model)
    data.setdefault("cause", None)
    _save(path, data)


def mark(cause):
    """Record that Keeplane itself, not the provider, stopped the turn."""
    path = _path()
    if path is None or cause not in CAUSES:
        return
    data = _load(path)
    data["cause"] = cause
    for name in ("ok", "client", "server"):
        data.setdefault(name, 0)
    data.setdefault("last", None)
    data.setdefault("last_model", None)
    _save(path, data)


def read(path, models=()):
    """The file's numbers checked, or None when it is missing or not what ``write`` makes.

    Opened without following a link, only a small regular file, and nothing but numbers and
    the names of ``models`` is taken from it.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
        try:
            if not os.path.isfile(path) or os.fstat(descriptor).st_size > MAX_BYTES:
                return None
            raw = os.read(descriptor, MAX_BYTES + 1)
        finally:
            os.close(descriptor)
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    found = {}
    for name in ("ok", "client", "server"):
        value = data.get(name)
        if type(value) is not int or not 0 <= value <= MAX_COUNT:
            return None
        found[name] = value
    last = data.get("last")
    if last is not None and (type(last) is not int or not 100 <= last <= 599):
        return None
    found["last"] = last
    model = data.get("last_model")
    found["last_model"] = model if isinstance(model, str) and model in models else None
    cause = data.get("cause")
    if cause is not None and cause not in CAUSES:
        return None
    found["cause"] = cause
    return found
