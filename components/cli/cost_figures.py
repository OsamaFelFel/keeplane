"""A cost as two figures: the Estimate and, beside it, the Confirmed one (Spec 020, A1 and A2).

Every cost Keeplane shows or writes is an estimate: tokens at a price list. Confirmed is
the sum of the charges the provider's own answers stated, for the requests whose answer
stated one. The two are never made into one figure: the estimate covers every request,
Confirmed only the confirmed ones.

In data a cost is one object, ``cost``, with the same keys in ``keeplane usage --json``,
the benchmark report and the backtest results:

- ``estimate_usd``: the estimate in US dollars as a text, or null when there is none.
- ``price_list_date``: the date of the price list the estimate rests on, or null.
- ``confirmed_usd``: the sum of the confirmed charges as a text; null unless a provider's
  answer confirmed at least one request.
- ``confirmed_by``: what confirmed it, ``"provider_answer"``; null with no confirmed amount.
- ``confirmed_requests``: how many requests the confirmed amount covers; 0 when no request
  was confirmed; null when that is not known.
- ``requests``: how many requests the estimate covers; null when not known.

A value that is missing or malformed is never read as zero and never as confirmed: the
object then holds null. The module only reads numbers it is given; it prices nothing.
"""

from decimal import Decimal

if __package__:
    from . import provider_charge
else:
    import provider_charge

CONFIRMED_BY_ANSWER = "provider_answer"
NOT_CONFIRMED = "not confirmed"
ESTIMATE = "Estimate"
CONFIRMED = "Confirmed"
KEYS = (
    "estimate_usd", "price_list_date", "confirmed_usd", "confirmed_by",
    "confirmed_requests", "requests",
)
# Under the table. {date} is the price list's date.
PRICE_LINE = (
    "Estimate: your tokens at the price list of {date}. "
    "Confirmed: the provider's own charge, where it gives one."
)
NO_DATE_PRICE_LINE = (
    "Estimate: your tokens at the price list (its date is not recorded here). "
    "Confirmed: the provider's own charge, where it gives one."
)
MANY_DATES_PRICE_LINE = (
    "Estimate: your tokens at the price lists of {date}. "
    "Confirmed: the provider's own charge, where it gives one."
)


def whole(value):
    return type(value) is int and value >= 0


def date_text(value):
    """A price list date as shown, or None when it is not a plain text."""
    return value if isinstance(value, str) and 0 < len(value) <= 40 and value.isprintable() else None


def figures(estimate, charge, confirmed, requests, price_list_date=None):
    """The ``cost`` object from an estimate, the charges' sum, how many requests carried a
    charge and how many requests there were."""
    ours = provider_charge.amount(estimate)
    total = requests if whole(requests) else None
    carried = confirmed if whole(confirmed) else None
    amount = provider_charge.amount(charge)
    stated = amount is not None and total is not None and carried is not None \
        and 1 <= carried <= total
    if stated:
        count = carried
    elif charge is None and total is not None and carried in (None, 0):
        count = 0
    else:
        count = None
    return {
        "estimate_usd": None if ours is None else str(ours),
        "price_list_date": date_text(price_list_date) if ours is not None else None,
        "confirmed_usd": str(amount) if stated else None,
        "confirmed_by": CONFIRMED_BY_ANSWER if stated else None,
        "confirmed_requests": count,
        "requests": total,
    }


def combine(costs, price_list_date=None):
    """The ``cost`` over several ``cost`` objects: the estimate when every one has one,
    Confirmed when every one's counts are known."""
    try:
        costs = list(costs)
        if not costs:
            return figures(None, None, None, None, price_list_date)
        ours = [provider_charge.amount(c["estimate_usd"]) for c in costs]
        estimate = sum(ours, Decimal(0)) if all(v is not None for v in ours) else None
        counts = [(c["confirmed_requests"], c["requests"]) for c in costs]
        if not all(whole(k) and whole(n) for k, n in counts):
            return figures(estimate, None, None, None, price_list_date)
        paid = [provider_charge.amount(c["confirmed_usd"]) for c in costs if c["confirmed_requests"]]
        if any(v is None for v in paid):
            return figures(estimate, None, None, None, price_list_date)
        return figures(estimate, sum(paid, Decimal(0)) if paid else None,
                       sum(k for k, _ in counts), sum(n for _, n in counts), price_list_date)
    except (KeyError, TypeError, ArithmeticError, AttributeError):
        return figures(None, None, None, None, price_list_date)


def confirmed_text(cost, dollars):
    """The Confirmed cell: the figure, with "(k of n requests)" when not every request is
    confirmed, or "not confirmed" when no figure is held."""
    try:
        amount = cost.get("confirmed_usd")
        if provider_charge.amount(amount) is None:
            return NOT_CONFIRMED
        k, n = cost["confirmed_requests"], cost["requests"]
        if not (whole(k) and whole(n)) or not 1 <= k <= n:
            return NOT_CONFIRMED
        text = dollars(amount)
        return text if k == n else "%s (%d of %d requests)" % (text, k, n)
    except (KeyError, TypeError, ValueError, ArithmeticError, AttributeError):
        return NOT_CONFIRMED


def every_request_confirmed(cost):
    """True when the confirmed amount covers every request of the estimate."""
    try:
        return (provider_charge.amount(cost.get("confirmed_usd")) is not None
                and whole(cost["requests"]) and cost["requests"] > 0
                and cost["confirmed_requests"] == cost["requests"])
    except (KeyError, TypeError, AttributeError):
        return False


def price_line(dates):
    """The line that says what the Estimate rests on; ``dates`` are the price list dates seen."""
    found = sorted({d for d in (date_text(v) for v in dates) if d})
    if not found:
        return NO_DATE_PRICE_LINE
    if len(found) == 1:
        return PRICE_LINE.format(date=found[0])
    return MANY_DATES_PRICE_LINE.format(date=", ".join(found))


def difference_text(name, estimate, confirmed, dollars):
    """"[Model]: confirmed is $X more than the estimate of the same requests." when the two
    differ by more than a cent and more than 5%, else None."""
    ours, theirs = provider_charge.amount(estimate), provider_charge.amount(confirmed)
    if ours is None or theirs is None or not provider_charge.differs(ours, theirs):
        return None
    return "%s: confirmed is %s %s than the estimate of the same requests." % (
        str(name)[:80], dollars(abs(theirs - ours)), "more" if theirs > ours else "less")


def difference_line(name, cost, dollars):
    """``difference_text`` for a ``cost`` object, only where every request is confirmed: the
    estimate of the same requests is then the whole estimate. Which requests were charged at
    another price is not known from sums, so no count of them is given."""
    if not every_request_confirmed(cost):
        return None
    return difference_text(name, cost.get("estimate_usd"), cost["confirmed_usd"], dollars)


def ranking_basis(costs):
    """``"Confirmed"`` when every one of ``costs`` has a confirmed figure for every request,
    else ``"Estimate"``. Nothing to rank is ``"Estimate"``."""
    costs = list(costs)
    return CONFIRMED if costs and all(every_request_confirmed(c) for c in costs) else ESTIMATE


def ranking_value(cost, basis):
    """The Decimal of ``cost`` on ``basis``, or None."""
    key = "confirmed_usd" if basis == CONFIRMED else "estimate_usd"
    try:
        return provider_charge.amount(cost[key])
    except (KeyError, TypeError):
        return None
