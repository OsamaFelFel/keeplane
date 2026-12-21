"""Estimated cost of a developer's usage, worked out when it is read (ADR 029).

Cost is tokens times the shipped list price of the provider's model, by kind
(ADR 031): new input at the input price, cache write at the row's cache write
rate, cache read at its cache read rate, and output at the output price. A
price row without cache rates prices both cache kinds at its input price. It
is an estimate in US dollars: discounts, negotiated, batch and regional prices
are never applied, the cache write rate is the provider's 5-minute one, and
reasoning tokens count as ordinary output tokens. ``input_tokens`` is all
input, so new input is what is left after the two cache kinds. Each model gets
one ``cost_status``:

- ``estimate``: a cloud model Keeplane added with its own rates, or with a row
  in the price list;
- ``local``: a model Keeplane added from a local runner, never priced;
- ``no_list_price``: any other model, including a cloud model with no row and a
  model whose provider Keeplane didn't record.

Each period also gets ``cost_partial``: true when an ``estimate`` leaves out
some of that period's tokens because they were counted before Keeplane recorded
the model's provider. A model name with no usage yet in the UTC hour its
provider was recorded is priced from that hour; otherwise from the next one.
"""

import logging
from datetime import timedelta
from datetime import timezone as dt_timezone

from django.db.models import Q, Sum
from model_registry import prices
from model_registry.models import ModelApproval, ModelOrigin

from .models import UsageTotal

ESTIMATE = "estimate"
LOCAL = "local"
NO_LIST_PRICE = "no_list_price"
# A period's cache reads are priced at the input rate because the price list
# has no cache rate for the model; their saving is "not priced" (ADR 034).
NOT_PRICED = "cache_read_not_priced"

# The token counts that are priced: all input, its two cache parts, and output.
KINDS = ("input_tokens", "cache_write_tokens", "cache_read_tokens", "output_tokens")

log = logging.getLogger(__name__)


def price_list():
    try:
        return prices.shipped()
    except prices.PriceListError as error:
        # A broken list is a release bug; usage still shows, with no costs.
        log.error("The shipped price list was refused: %s", error)
        return None


def first_priced_hour(recorded, hour_priced=False):
    """The first hourly total that holds only usage from after ``recorded``.

    A total covers its whole UTC hour, so the hour the origin was recorded in
    may hold earlier usage under the same name. It is priced when no usage
    held the name in that hour when the origin was recorded (``hour_priced``),
    or when the origin was recorded exactly on the hour.
    """
    recorded = recorded.astimezone(dt_timezone.utc)
    hour = recorded.replace(minute=0, second=0, microsecond=0)
    return hour if hour_priced or hour == recorded else hour + timedelta(hours=1)


def priced_tokens(user_id, model_id, since, day_start, month_start):
    """Tokens counted from ``since`` on, for today and this month.

    Usage from before Keeplane recorded the model's provider is never priced,
    so a name reused after a local model was removed can't price its tokens.
    """
    today = Q(hour__gte=max(day_start, since))
    sums = UsageTotal.objects.filter(
        user_id=user_id, model_id=model_id, hour__gte=max(month_start, since)
    ).aggregate(
        **{f"today_{name}": Sum(name, filter=today, default=0) for name in KINDS},
        **{f"month_{name}": Sum(name, default=0) for name in KINDS},
    )
    return tuple(
        tuple(sums[f"{period}_{name}"] for name in KINDS)
        for period in ("today", "month")
    )


ORIGIN_FIELDS = (
    "model_id",
    "origin",
    "provider",
    "provider_model",
    "origin_recorded_at",
    "origin_hour_priced",
    "rate_input",
    "rate_output",
    "rate_cache_read",
    "rate_cache_write",
)


def own_price(origin):
    """The model's own rates, set when the admin added it, or None."""
    if origin.get("rate_input") is None or origin.get("rate_output") is None:
        return None
    return prices.ListPrice(
        origin["rate_input"],
        origin["rate_output"],
        origin.get("rate_cache_write"),
        origin.get("rate_cache_read"),
    )


def pricing(origin, listed):
    """The cost status and list price for a model's recorded origin.

    ``origin`` is the model's approval row, or empty when there is none (a
    model removed since). Only a cloud model with an exact provider and model
    name row is priced, unless the model carries its own rates, which are used
    first, even for a keyless connection's model, and need no list; a local model never is, whatever its name.
    """
    if own_price(origin):
        return ESTIMATE, own_price(origin)
    if origin.get("origin") == ModelOrigin.LOCAL:
        return LOCAL, None
    if origin.get("origin") == ModelOrigin.CLOUD and listed:
        price = listed.price(origin["provider"], origin["provider_model"])
        if price is not None:
            return ESTIMATE, price
    return NO_LIST_PRICE, None


def tokens_cost(price, tokens):
    """The estimated cost of ``tokens`` (all input, cache write, cache read, output)."""
    input_tokens, write, read, output_tokens = tokens
    return price.cost(input_tokens - write - read, output_tokens, write, read)


def add_estimates(user_id, usage, day_start, month_start):
    """Add the price list's date and each model's estimated cost to ``usage``."""
    listed = price_list()
    usage["price_list"] = (
        {"date": listed.date.isoformat(), "currency": listed.currency}
        if listed
        else None
    )
    origins = {
        row["model_id"]: row
        for row in ModelApproval.objects.filter(
            pk__in=[item["model"] for item in usage["models"]]
        ).values(*ORIGIN_FIELDS)
    }
    for item in usage["models"]:
        origin = origins.get(item["model"], {})
        status, price = pricing(origin, listed)
        item["cost_status"] = status
        if price is None:
            for period in ("today", "this_month"):
                item[period]["estimated_cost"] = None
                item[period]["cost_partial"] = False
                item[period][NOT_PRICED] = False
            continue
        priced = priced_tokens(
            user_id,
            item["model"],
            first_priced_hour(
                origin["origin_recorded_at"], origin["origin_hour_priced"]
            ),
            day_start,
            month_start,
        )
        for period, tokens in zip(("today", "this_month"), priced, strict=True):
            counts = item[period]
            read = tokens[2]
            counts["estimated_cost"] = str(tokens_cost(price, tokens))
            # Some of this period's tokens predate the recorded origin, so the
            # cost leaves them out.
            counts["cost_partial"] = tokens != tuple(counts[name] for name in KINDS)
            counts[NOT_PRICED] = read > 0 and price.cache_read_per_million is None
    return usage
