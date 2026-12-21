"""The cost sources installed beside the server (ADR 037 section 3.1).

Entry-point group ``keeplane.cost_sources``; the rules are in ``cost_source``. The
built-in sources go through the same loader as an installed one, ahead of it. A source
that is left out is logged by name and never stops the server. The answer is kept for
the life of the process; ``reset`` forgets it.
"""

import logging

from common import cost_source

log = logging.getLogger(__name__)
_kept = []


def warn(message):
    log.warning("%s", message)


def built_in():
    from model_registry import cost_key_usage, cost_price_list, cost_report_file

    return (
        ("price-list", cost_price_list.PriceList),
        ("key-usage-endpoint", cost_key_usage.KeyUsageEndpoint),
        ("report-file", cost_report_file.ReportFile),
    )


def reset():
    del _kept[:]


def installed(warn=warn):
    """Every usable cost source, built-in first. Never raises; warns once per process."""
    if _kept:
        return list(_kept[0])
    try:
        points = cost_source.entry_points()
    except Exception:
        warn("cost sources could not be read")
        points = []
    shipped = [cost_source.Builtin(name, factory) for name, factory in built_in()]
    found = cost_source.load(shipped + list(points), warn)
    _kept.append(found)
    return list(found)


def get(ident, warn=warn):
    """The source with this id, or None."""
    return next((s for s in installed(warn) if s.id == ident), None)
