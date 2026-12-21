"""The provider's own charge beside Keeplane's estimate (ADR 035 section 9).

Where an answer carries the provider's per-request charge, Keeplane keeps it as
``provider_charge_usd``. It is the provider's figure; Keeplane's stays an estimate from
the price list. This module holds the two rules the reports share: which figure a limit
uses, and when the two differ enough to be flagged.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

FLOOR = Decimal("0.01")
SHARE = Decimal("0.05")


def amount(value):
    """A non-negative Decimal from a dollar text or number, or None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        found = Decimal(str(value))
    except InvalidOperation:
        return None
    return found if found.is_finite() and found >= 0 else None


def larger(ours, theirs):
    """The figure a limit counts: the larger of the two that are known, else the one."""
    ours, theirs = amount(ours), amount(theirs)
    known = [value for value in (ours, theirs) if value is not None]
    return max(known) if known else None


def differs(ours, theirs):
    """True when |ours - theirs| is more than max($0.01, 5% of the provider's figure)."""
    ours, theirs = amount(ours), amount(theirs)
    if ours is None or theirs is None:
        return False
    return abs(ours - theirs) > max(FLOOR, SHARE * theirs)


def money(value):
    return "$" + format(Decimal(value).quantize(Decimal("0.0001"), ROUND_HALF_UP), "f")


def flag(model, ours, theirs):
    """The one line naming a model whose two totals differ too much, or None."""
    if not differs(ours, theirs):
        return None
    ours, theirs = amount(ours), amount(theirs)
    return (
        "%s: Keeplane's estimate %s and the provider's charge %s differ by %s."
        % (str(model)[:80], money(ours), money(theirs), money(abs(ours - theirs)))
    )


def partial_text(shown, charged, counted):
    """A partial figure: ``$0.5000+ (3 of 5 requests charged)``."""
    charged, counted = int(charged or 0), int(counted or 0)
    return "%s+ (%d of %d requests charged)" % (shown, charged, max(counted, charged))


def counted_total(todays, movement):
    """The figure a run's total limit counts: today's figure, or the key's own movement
    when that is larger. ``todays`` is returned unchanged (same object, same type) when
    there is no movement to count, so a run with no reading keeps every output."""
    moved = amount(movement)
    if moved is None or todays is None:
        return todays
    return moved if moved > todays else todays
