"""Settings layers that an installed package can add (ADR 034 section 8).

A package installed beside the server registers entry points under the group
`keeplane.settings_layers`. Each loads a function, or an object with a `layer`
function, called as `layer(context, use_case)`:

- `context` is a dict about the project asking, with `project_id`;
- `use_case` is `coding`, `ci` or `chat`;
- it returns `{"ceilings": {switch: bool}, "choices": {switch: bool}}`, either
  part optional.

A layer can only narrow. A ceiling it gives can turn a switch's allowance off,
never on; a choice it gives is clamped to what is allowed, so a switch that is
not allowed is off whatever the choice. Unknown switches, and values that are not
true or false, are ignored. A layer that raises or returns something else
fails closed for that call: its last good answer for the same project and use
case is applied again if there is one, otherwise every ceiling is turned off (a
layer is there to restrict, so one that cannot answer must not leave things
open). The failure is logged, and the layer is asked again on the next call. All
layers together have ``TIMEOUT`` seconds for one call; a layer still running when
the time is up has failed, and an earlier call of it that has run past its time is
not started again. A route that asks for every use case in one answer gives them one
shared time limit, and a layer that fails is not asked again for that answer. At most ``MAX_LAYERS`` layers are used, in the order of their
entry-point names, each seeing what the one before left.

``apply`` is the function for the route that gives a project its caching
settings to call, between the built-in defaults and the project's own levels.
``startup`` loads the layers when the server starts. With no layer
installed it returns what it was given.
"""

import copy
import logging
import threading
import time
from importlib import metadata

GROUP = "keeplane.settings_layers"
TIMEOUT = 2  # seconds for all layers together, for one call to ``apply``
MAX_LAYERS = 3
USE_CASES = ("coding", "ci", "chat")
SWITCHES = (
    "provider_caching",
    "trimming",
    "tool_result_cache",
    "stored_answers",
    "similar_answers",
    "knowledge_layers",
)

log = logging.getLogger(__name__)
_cache = {}


def entry_points():
    found = metadata.entry_points()
    if hasattr(found, "select"):
        chosen = found.select(group=GROUP)
    else:
        chosen = found.get(GROUP, ())
    return sorted(chosen, key=lambda point: (point.name, point.value))


def failed_to_load(context, use_case):
    raise RuntimeError("the layer did not load")


def load():
    """The accepted layer functions with their names; never raises.

    When the entry points cannot be read it answers with one layer that always fails,
    so every ceiling is turned off."""
    layers = []
    try:
        points = entry_points()
    except Exception as error:
        log.warning("settings layers could not be read (%s)", type(error).__name__)
        # Which layers are installed is not known, so none can be trusted to be absent:
        # fail closed, and look again next time.
        _cache["unreadable"] = True
        return [("entry points", failed_to_load)]
    for point in points:
        try:
            loaded = point.load()
            function = loaded if callable(loaded) else getattr(loaded, "layer", None)
            if not callable(function):
                raise TypeError("not callable")
        except (Exception, SystemExit) as error:
            # An installed layer that cannot load counts as one that cannot
            # answer: every call fails closed.
            log.warning(
                "settings layer %s did not load (%s)", point.name, type(error).__name__
            )
            function = failed_to_load
        if len(layers) >= MAX_LAYERS:
            log.warning(
                "settings layer %s was not used (at most %d)", point.name, MAX_LAYERS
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


def call(name, function, context, use_case, deadline):
    """The layer's answer, or None after a warning."""
    running = _cache.setdefault("running", {})
    earlier = running.get(name)
    # An earlier call that is still inside its own time is another request's healthy
    # call; only one that has run past its time is stuck, and is not started again.
    if earlier is not None and earlier[0].is_alive() and time.monotonic() >= earlier[1]:
        log.warning("settings layer %s failed (its earlier call is still running)", name)
        return None
    box = {}

    def work():
        try:
            box["value"] = function(copy.deepcopy(context), use_case)
        except BaseException as error:
            box["error"] = type(error).__name__

    thread = threading.Thread(target=work, daemon=True)
    running[name] = (thread, deadline)
    thread.start()
    thread.join(max(deadline - time.monotonic(), 0))
    if thread.is_alive():
        log.warning("settings layer %s failed (timed out)", name)
        return None
    if "error" in box:
        log.warning("settings layer %s failed (%s)", name, box["error"])
        return None
    if not isinstance(box["value"], dict):
        log.warning("settings layer %s failed (not a dict)", name)
        return None
    return box["value"]


def closed(current):
    """``current`` with every ceiling off: nothing allowed, so nothing on."""
    return narrow(current, {"ceilings": {switch: False for switch in SWITCHES}})


def narrow(current, answer):
    """``current`` with the layer's answer applied, so that nothing widens."""
    ceilings = dict(current["ceilings"])
    choices = dict(current["choices"])
    given = answer.get("ceilings")
    if isinstance(given, dict):
        for switch in SWITCHES:
            if isinstance(given.get(switch), bool):
                ceilings[switch] = ceilings.get(switch, False) and given[switch]
    given = answer.get("choices")
    if isinstance(given, dict):
        for switch in SWITCHES:
            if isinstance(given.get(switch), bool):
                choices[switch] = given[switch]
    for switch in SWITCHES:
        # Only what is allowed can be on.
        choices[switch] = bool(choices.get(switch, False)) and bool(
            ceilings.get(switch, False)
        )
    return {"ceilings": ceilings, "choices": choices}


def apply(settings, context, use_case, chosen=None, deadline=None, failed=None):
    """The settings after every installed layer, for one project and use case.

    ``settings`` is ``{"ceilings": {switch: bool}, "choices": {switch: bool}}``
    and is not changed; it holds every switch (a switch it lacks counts as not
    allowed and off once a layer is installed). The result never allows or turns
    on more than it was given.

    ``chosen``, when given, is a dict that gets the choices the layers made
    themselves (as against ones the switch had already), the last one winning,
    so that a caller can tell "turned off" from "not said".

    A caller that asks about several use cases for one answer gives all the calls one
    ``deadline`` (``time.monotonic() + TIMEOUT``) and one ``failed`` set. A layer that
    fails is added to it and is not asked again for that answer, so it costs one
    time limit and one warning in all.
    """
    current = {
        "ceilings": dict(settings.get("ceilings", {})),
        "choices": dict(settings.get("choices", {})),
    }
    if use_case not in USE_CASES:
        return current
    if deadline is None:
        deadline = time.monotonic() + TIMEOUT
    failed = set() if failed is None else failed
    last = _cache.setdefault("last", {})
    where = (str(context.get("project_id")), use_case)
    for name, function in installed():
        if name in failed:
            answer = None  # already failed (and warned about) in this answer
        elif time.monotonic() >= deadline:
            log.warning("settings layer %s failed (no time left)", name)
            answer = None
        else:
            answer = call(name, function, context, use_case, deadline)
        if answer is None:
            failed.add(name)
        if answer is not None:
            last[(name, *where)] = copy.deepcopy(answer)
        else:
            answer = last.get((name, *where))
            if answer is None:
                current = closed(current)
                continue
        current = narrow(current, answer)
        given = answer.get("choices")
        if chosen is not None and isinstance(given, dict):
            for switch in SWITCHES:
                if isinstance(given.get(switch), bool):
                    chosen[switch] = given[switch]
    return current
