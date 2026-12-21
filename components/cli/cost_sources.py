"""The cost sources installed beside the command line program (ADR 037 section 3.1).

Entry-point group ``keeplane.cost_sources``; the rules are in ``cost_source``. The
built-in sources go through the same loader as an installed one, ahead of it.
"""

import sys

if __package__:
    from . import cost_source, cost_standard_usage
else:
    import cost_source
    import cost_standard_usage

BUILT_IN = (("standard-usage", cost_standard_usage.StandardUsage),)


def warn(message):
    print("Keeplane: " + message, file=sys.stderr)


def installed(warn=warn):
    """Every usable cost source, built-in first. Never raises."""
    try:
        points = cost_source.entry_points()
    except Exception as error:
        warn("cost sources could not be read (%s)" % type(error).__name__)
        points = []
    built_in = [cost_source.Builtin(name, factory) for name, factory in BUILT_IN]
    return cost_source.load(built_in + list(points), warn)


def get(ident, warn=warn):
    """The source with this id, or None."""
    return next((s for s in installed(warn) if s.id == ident), None)
