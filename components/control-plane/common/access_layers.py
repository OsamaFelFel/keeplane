"""Access layers that an installed package can add (ADR 035 section 7).

A package installed beside the server registers entry points under the group
`keeplane.access_layers`. Each loads a function, or an object with a `restrict`
function, called as `restrict(context, kind, offered)`:

- `context` is a dict with `project_id` and `user_id` (either may be None);
- `kind` is one of ``KINDS``;
- `offered` is the list the layer may narrow.

It returns the items it leaves in, as a list, or a pair of that list and a dict
that gives a short reason for items left out.

A layer can only narrow: anything it returns that was not offered is ignored, and the
order of what is left is the order it was offered in. Each layer is given what the one
before left, in the order of the entry-point names, at most ``MAX_LAYERS`` of them. A
layer that raises, returns something else, does not load or runs out of time fails
closed for that call: nothing is allowed. The failure is logged without the error's
text. All layers together have ``TIMEOUT`` seconds for one call. With no layer
installed, ``restrict`` gives back what it was given and starts no thread.
"""

import copy
import logging
import threading
import time
from importlib import metadata

GROUP = "keeplane.access_layers"
TIMEOUT = 2  # seconds for all layers together, for one call to ``restrict``
MAX_LAYERS = 3
MAX_REASON = 200
KINDS = ("models", "model_pairs", "role:executor", "role:advisor", "web_destinations")

log = logging.getLogger(__name__)
_cache = {}
FAILED = object()


def entry_points():
    found = metadata.entry_points()
    if hasattr(found, "select"):
        chosen = found.select(group=GROUP)
    else:
        chosen = found.get(GROUP, ())
    return sorted(chosen, key=lambda point: (point.name, point.value))


def failed_to_load(context, kind, offered):
    raise RuntimeError("the layer did not load")


def load():
    """The accepted layer functions with their names; never raises.

    When the entry points cannot be read it answers with one layer that always fails,
    so nothing is allowed."""
    layers = []
    try:
        points = entry_points()
    except Exception as error:
        log.warning("access layers could not be read (%s)", type(error).__name__)
        _cache["unreadable"] = True
        return [("entry points", failed_to_load)]
    for point in points:
        try:
            loaded = point.load()
            function = loaded if callable(loaded) else getattr(loaded, "restrict", None)
            if not callable(function):
                raise TypeError("not callable")
        except (Exception, SystemExit) as error:
            log.warning(
                "access layer %s did not load (%s)", point.name, type(error).__name__
            )
            function = failed_to_load
        if len(layers) >= MAX_LAYERS:
            log.warning(
                "access layer %s was not used (at most %d)", point.name, MAX_LAYERS
            )
            continue
        layers.append((point.name, function))
    return layers


def installed():
    if "layers" in _cache:
        return _cache["layers"]
    _cache.pop("unreadable", None)
    layers = load()
    if not _cache.pop("unreadable", False):
        _cache["layers"] = layers
    return layers


def reset():
    _cache.clear()


def startup():
    """Load the installed layers now, so that the first request does not."""
    installed()


def freeze(item):
    """A hashable form of an offered item (lists, as in a pair, become tuples)."""
    if isinstance(item, (list, tuple)):
        return tuple(freeze(part) for part in item)
    hash(item)
    return item


def clean_reason(value):
    if not isinstance(value, str):
        return None
    text = "".join(c if c.isprintable() else " " for c in value)
    return " ".join(text.split())[:MAX_REASON] or None


def call(name, function, context, kind, offered, deadline):
    """The layer's answer, or ``FAILED`` after a warning."""
    running = _cache.setdefault("running", {})
    earlier = running.get(name)
    if earlier is not None and earlier[0].is_alive() and time.monotonic() >= earlier[1]:
        log.warning("access layer %s failed (its earlier call is still running)", name)
        return FAILED
    box = {}

    def work():
        try:
            box["value"] = function(
                copy.deepcopy(context), kind, copy.deepcopy(offered)
            )
        except BaseException as error:
            box["error"] = type(error).__name__

    thread = threading.Thread(target=work, daemon=True)
    running[name] = (thread, deadline)
    thread.start()
    thread.join(max(deadline - time.monotonic(), 0))
    if thread.is_alive():
        log.warning("access layer %s failed (timed out)", name)
        return FAILED
    if "error" in box:
        log.warning("access layer %s failed (%s)", name, box["error"])
        return FAILED
    return box["value"]


def split(answer):
    """``(items, reasons)`` of a layer's answer, or None when it is the wrong type."""
    reasons = {}
    if (
        isinstance(answer, tuple)
        and len(answer) == 2
        and isinstance(answer[0], (list, tuple, set, frozenset))
        and isinstance(answer[1], dict)
    ):
        answer, reasons = answer
    if not isinstance(answer, (list, tuple, set, frozenset)):
        return None
    return answer, reasons


def restrict(context, kind, offered):
    """``(allowed, reasons)``: what the installed layers leave of ``offered``.

    ``allowed`` keeps the order of ``offered``; ``reasons`` maps an item that was left
    out to the short reason a layer gave for it. Nothing is allowed when a layer
    fails. A ``kind`` that is not in ``KINDS`` raises ``ValueError``.
    """
    if kind not in KINDS:
        raise ValueError("Unknown kind")
    offered = list(offered)
    layers = installed()
    if not layers:
        return offered, {}
    context = {
        "project_id": (context or {}).get("project_id"),
        "user_id": (context or {}).get("user_id"),
    }
    deadline = time.monotonic() + TIMEOUT
    current, reasons = offered, {}
    for name, function in layers:
        if not current:
            break
        if time.monotonic() >= deadline:
            log.warning("access layer %s failed (no time left)", name)
            return [], {}
        answer = call(name, function, context, kind, current, deadline)
        if answer is FAILED:
            return [], {}
        parts = split(answer)
        if parts is None:
            log.warning("access layer %s failed (wrong type)", name)
            return [], {}
        items, given = parts
        try:
            keep = {freeze(item) for item in items}
            given = {freeze(key): value for key, value in given.items()}
            left, dropped = [], []
            for item in current:
                (left if freeze(item) in keep else dropped).append(item)
        except TypeError:
            log.warning("access layer %s failed (wrong type)", name)
            return [], {}
        for item in dropped:
            text = clean_reason(given.get(freeze(item)))
            if text:
                reasons.setdefault(freeze(item), text)
        current = left
    return current, reasons
