"""The cost sources installed beside the server (ADR 037 section 3.1).

Entry-point group ``keeplane.cost_sources``; the rules are in ``cost_source``. The
built-in sources go through the same loader as an installed one, ahead of it. A source
that is left out is logged by name and never stops the server.
"""

import logging

from common import cost_source

log = logging.getLogger(__name__)


def warn(message):
    log.warning("%s", message)


def built_in():
    from model_registry import cost_price_list

    return (("price-list", cost_price_list.PriceList),)


def installed(warn=warn):
    """Every usable cost source, built-in first. Never raises."""
    try:
        points = cost_source.entry_points()
    except Exception as error:
        warn("cost sources could not be read (%s)" % type(error).__name__)
        points = []
    shipped = [cost_source.Builtin(name, factory) for name, factory in built_in()]
    return cost_source.load(shipped + list(points), warn)


def get(ident, warn=warn):
    """The source with this id, or None."""
    return next((s for s in installed(warn) if s.id == ident), None)
