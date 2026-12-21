"""The cost of record: one figure for a set of requests, and what it rests on.

A request may carry a provider's charge, an estimate from the price list, both or
neither. ``cost`` turns a list of requests into one ``Cost``: the figure to keep
(``record_usd``) and its ``basis``, which says how far the provider's own charges
reach.

- ``"charged"``: every request has a charge. The record is their sum.
- ``"partly charged"``: some have a charge and some do not. The record is the
  charges plus, for each request without one (answered or not), the dearest charge
  among the charged requests of the same task. A task with no charged request counts
  each of its uncharged requests at its own estimate; one with no estimate either is
  counted in ``unpriced_requests`` and adds nothing. No request is priced at zero
  without being counted as unpriced.
- ``"estimated"``: no request has a charge. The record is the sum of the estimates.

Money is ``Decimal``, never rounded here. A value that is not a non-negative finite
number, or is a bool or a float, is refused.

This module imports only its sibling ``cost_source`` (and only to keep the pair of
files together), so that the command line program and the server can each carry it.
The two copies, ``components/cli/cost_ledger.py`` and
``components/control-plane/common/cost_ledger.py``, are the same file; a test fails
when they differ.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Hashable, Iterable, Optional

try:
    from . import cost_source  # noqa: F401
except ImportError:
    import cost_source  # noqa: F401

CHARGED = "charged"
PARTLY = "partly charged"
ESTIMATED = "estimated"
BASES = (CHARGED, PARTLY, ESTIMATED)

ZERO = Decimal(0)


def money(value, name="amount"):
    """``value`` as a Decimal, or None; refuses NaN, infinite, negative, bool and float."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise TypeError("%s must be a Decimal or an int" % name)
    found = Decimal(value)
    if not found.is_finite() or found < 0:
        raise ValueError("%s must be a finite amount that is not negative" % name)
    return found


def whole_count(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("%s must be a whole number that is not negative" % name)
    return value


@dataclass(frozen=True)
class Request:
    """One request that was sent. ``answered`` is False when it never got an answer."""

    task: Hashable
    estimate_usd: Optional[Decimal]
    charge_usd: Optional[Decimal]
    answered: bool

    def __post_init__(self):
        hash(self.task)
        money(self.estimate_usd, "estimate_usd")
        money(self.charge_usd, "charge_usd")
        if not isinstance(self.answered, bool):
            raise TypeError("answered must be a bool")


@dataclass(frozen=True)
class Cost:
    record_usd: Optional[Decimal]
    basis: str
    estimate_usd: Optional[Decimal]
    charged_usd: Decimal
    charged_requests: int
    requests: int
    unpriced_requests: int
    unexplained_usd: Optional[Decimal]


def difference(before, after):
    """``after - before`` for two readings, None when either is missing."""
    before, after = money(before, "reading_before"), money(after, "reading_after")
    if before is None or after is None:
        return None
    if after < before:
        raise ValueError("a reading does not go down")
    return after - before


def cost(requests: Iterable[Request], reading_before=None, reading_after=None) -> Cost:
    """The cost of record of ``requests``, and what it rests on."""
    given = list(requests)
    for request in given:
        if not isinstance(request, Request):
            raise TypeError("requests must be Request values")
    moved = difference(reading_before, reading_after)
    charged = [r for r in given if r.charge_usd is not None]
    estimates = [r.estimate_usd for r in given if r.estimate_usd is not None]
    charged_usd = sum((r.charge_usd for r in charged), ZERO)
    estimate_usd = sum(estimates, ZERO) if estimates else None
    unpriced = 0
    if not given:
        record, basis, estimate_usd = ZERO, ESTIMATED, ZERO
    elif len(charged) == len(given):
        record, basis = charged_usd, CHARGED
    elif not charged:
        record, basis = estimate_usd, ESTIMATED
        unpriced = len(given) - len(estimates)
    else:
        basis = PARTLY
        dearest = {}
        for r in charged:
            if r.task not in dearest or r.charge_usd > dearest[r.task]:
                dearest[r.task] = r.charge_usd
        record = charged_usd
        for r in given:
            if r.charge_usd is not None:
                continue
            if r.task in dearest:
                record += dearest[r.task]
            elif r.estimate_usd is not None:
                record += r.estimate_usd
            else:
                unpriced += 1
    unexplained = None if moved is None or record is None else moved - record
    return Cost(
        record_usd=record,
        basis=basis,
        estimate_usd=estimate_usd,
        charged_usd=charged_usd,
        charged_requests=len(charged),
        requests=len(given),
        unpriced_requests=unpriced,
        unexplained_usd=unexplained,
    )


def from_totals(estimate_usd, charged_usd, charged_requests, requests) -> Cost:
    """The cost of record from sums only, where single requests are not kept.

    In the partly charged case the dearest-request rule cannot apply, so the record is
    the larger of the charges and the estimate: never below what was charged.
    """
    estimate = money(estimate_usd, "estimate_usd")
    charged = money(charged_usd, "charged_usd")
    count = whole_count(requests, "requests")
    paid = 0 if charged_requests is None else whole_count(charged_requests, "charged_requests")
    if paid > count:
        raise ValueError("charged_requests is more than requests")
    if paid and charged is None:
        raise ValueError("charged_usd is missing")
    if paid == 0:
        charged = ZERO
        record, basis = estimate, ESTIMATED
    elif paid == count:
        record, basis = charged, CHARGED
    else:
        basis = PARTLY
        record = charged if estimate is None else max(charged, estimate)
    return Cost(
        record_usd=record,
        basis=basis,
        estimate_usd=estimate,
        charged_usd=charged if charged is not None else ZERO,
        charged_requests=paid,
        requests=count,
        unpriced_requests=0,
        unexplained_usd=None,
    )


def basis_text(value: Cost) -> str:
    """The short label a report prints after a figure."""
    if value.basis == CHARGED:
        return "charged by the provider"
    if value.basis == PARTLY:
        return "partly charged by the provider (%d of %d requests)" % (
            value.charged_requests,
            value.requests,
        )
    if value.basis == ESTIMATED:
        return "an estimate from the price list"
    raise ValueError("unknown basis")
