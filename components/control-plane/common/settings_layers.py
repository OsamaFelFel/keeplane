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
true or false, are ignored. A layer that raises, takes longer than ``TIMEOUT``
seconds or returns something else changes nothing and gives one warning in the
server's log. At most ``MAX_LAYERS`` layers are used, in the order of their
entry-point names, each seeing what the one before left.

``apply`` is what the route that gives a project its caching settings calls,
between the built-in defaults and the project's own levels. With no layer
installed it returns what it was given.
"""

import copy
import logging
import threading
from importlib import metadata

GROUP = "keeplane.settings_layers"
TIMEOUT = 2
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


def load():
    """The accepted layer functions with their names; never raises."""
    layers = []
    try:
        points = entry_points()
    except Exception as error:
        log.warning("settings layers could not be read (%s)", type(error).__name__)
        return layers
    for point in points:
        try:
            loaded = point.load()
            function = loaded if callable(loaded) else getattr(loaded, "layer", None)
            if not callable(function):
                raise TypeError("not callable")
        except (Exception, SystemExit) as error:
            log.warning(
                "settings layer %s was not used (%s)", point.name, type(error).__name__
            )
            continue
        if len(layers) >= MAX_LAYERS:
            log.warning(
                "settings layer %s was not used (at most %d)", point.name, MAX_LAYERS
            )
            continue
        layers.append((point.name, function))
    return layers


def installed():
    if "layers" not in _cache:
        _cache["layers"] = load()
    return _cache["layers"]


def reset():
    _cache.clear()


def call(name, function, context, use_case):
    """The layer's answer, or None after a warning."""
    box = {}

    def work():
        try:
            box["value"] = function(copy.deepcopy(context), use_case)
        except BaseException as error:
            box["error"] = type(error).__name__

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(TIMEOUT)
    if thread.is_alive():
        log.warning("settings layer %s was ignored (timed out)", name)
        return None
    if "error" in box:
        log.warning("settings layer %s was ignored (%s)", name, box["error"])
        return None
    if not isinstance(box["value"], dict):
        log.warning("settings layer %s was ignored (not a dict)", name)
        return None
    return box["value"]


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


def apply(settings, context, use_case):
    """The settings after every installed layer, for one project and use case.

    ``settings`` is ``{"ceilings": {switch: bool}, "choices": {switch: bool}}``
    and is not changed; it holds every switch (a switch it lacks counts as not
    allowed and off once a layer is installed). The result never allows or turns
    on more than it was given.
    """
    current = {
        "ceilings": dict(settings.get("ceilings", {})),
        "choices": dict(settings.get("choices", {})),
    }
    if use_case not in USE_CASES:
        return current
    for name, function in installed():
        answer = call(name, function, context, use_case)
        if answer is not None:
            current = narrow(current, answer)
    return current
