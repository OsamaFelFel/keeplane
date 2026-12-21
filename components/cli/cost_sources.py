"""The cost sources installed beside the command line program (ADR 037 section 3.1).

Entry-point group ``keeplane.cost_sources``; the rules are in ``cost_source``. The
built-in sources go through the same loader as an installed one, ahead of it. The
answer is kept for the life of the process; ``reset`` forgets it.
"""

import sys
import threading

if __package__:
    from . import cost_source, cost_standard_usage, cost_usage_cost_field
else:
    import cost_source
    import cost_standard_usage
    import cost_usage_cost_field

BUILT_IN = (
    ("standard-usage", cost_standard_usage.StandardUsage),
    ("usage-cost-field", cost_usage_cost_field.UsageCostField),
)
_kept = []
_shipped = []
_lock = threading.Lock()


def warn(message):
    print("Keeplane: " + message, file=sys.stderr)


def reset():
    del _kept[:]
    del _shipped[:]


def shipped():
    """The built-in sources only, through the same loader as an installed one.

    No entry point is read and nothing is printed, so a turn that asks for these
    imports no installed package and writes nothing to its streams. The answer is kept
    for the life of the process; the first call is safe from two threads.
    """
    with _lock:
        if not _shipped:
            built_in = [cost_source.Builtin(n, f) for n, f in BUILT_IN]
            _shipped.append(cost_source.load(built_in, lambda message: None))
        return list(_shipped[0])


def installed(warn=warn):
    """Every usable cost source, built-in first. Never raises; warns once per process."""
    if _kept:
        return list(_kept[0])
    try:
        points = cost_source.entry_points()
    except Exception:
        warn("cost sources could not be read")
        points = []
    built_in = [cost_source.Builtin(name, factory) for name, factory in BUILT_IN]
    found = cost_source.load(built_in + list(points), warn)
    _kept.append(found)
    return list(found)


def get(ident, warn=warn):
    """The source with this id, or None."""
    return next((s for s in installed(warn) if s.id == ident), None)
