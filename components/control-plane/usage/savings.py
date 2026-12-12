"""Savings by layer, provider and model, worked out when it is read (ADR 034 section 10).

Per hourly total the CLI records how often each layer was used. Reading
turns that into, for each provider kind and model, one entry per layer with:

- ``used``: how often the layer was used (null when not known),
- ``tokens_saved``: tokens it saved (null when there is no such number),
- ``cost_saved``: US dollars at the shipped list price (null when not worked out),
- ``status``: why the other fields are what they are:
  ``priced`` (from list prices), ``estimate`` (a stated estimate), ``not_priced``
  (the price list has no rate for it), ``not_reported`` (the provider or the CLI
  did not report it), ``not_recorded`` (usage recorded before it was counted),
  ``not_measured`` (counted, but with no saving in tokens), ``none`` (not used).

A saving is never guessed: where a rate is missing the cost is null.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q, Sum
from model_registry.models import ModelApproval

from . import costs
from .models import UsageTotal

LAYERS = (
    "provider_cache",
    "trimming",
    "recall",
    "tool_result_cache",
    "stored_answers",
    "knowledge_layers",
)
# Trimming's saving is counted as tokens at this many characters each (an estimate).
CHARS_PER_TOKEN = 4
MILLION = Decimal(1_000_000)
STEP = Decimal("0.000001")
NUMBERS = (
    "requests",
    "requests_without_usage",
    "requests_cache_unreported",
    "cache_read_tokens",
    "trimmed_chars",
    "trimmed_results",
    "recalls",
    "tool_cache_hits",
    "tool_cache_misses",
    "stored_answer_hits",
    "saved_input_tokens",
    "saved_output_tokens",
)


def layer(used=None, tokens_saved=None, cost_saved=None, status="none", **more):
    return {
        "used": used,
        "tokens_saved": tokens_saved,
        "cost_saved": None if cost_saved is None else str(cost_saved),
        "status": status,
        **more,
    }


def money(amount):
    return (amount / MILLION).quantize(STEP, rounding=ROUND_HALF_UP)


def layers(sums, price):
    """The six layers of one period of one provider and model.

    ``sums`` holds the period's summed counters, null where nothing was recorded.
    ``price`` is the model's list price, or None.
    """
    reporting = sums["requests"] - sums["requests_without_usage"]
    unreported = sums["requests_cache_unreported"]
    reads = sums["cache_read_tokens"]
    result = {}

    # Provider cache: cache-read tokens priced at input rate minus cache-read rate.
    if reads:
        used = None if unreported is None else max(reporting - unreported, 0)
        if price is not None and price.cache_read_per_million is not None:
            rate = price.input_per_million - price.cache_read_per_million
            result["provider_cache"] = layer(
                used, reads, money(Decimal(reads) * rate), "priced"
            )
        else:
            result["provider_cache"] = layer(used, reads, None, "not_priced")
    elif unreported is None:
        result["provider_cache"] = layer(status="not_recorded")
    elif reporting and unreported >= reporting:
        result["provider_cache"] = layer(0, status="not_reported")
    else:
        result["provider_cache"] = layer(0, 0, "0.000000", "none")

    # Trimming: characters at four per token, an estimate priced at the input rate.
    chars = sums["trimmed_chars"]
    if chars is None:
        result["trimming"] = layer(status="not_recorded")
    else:
        tokens = chars // CHARS_PER_TOKEN
        used = sums["trimmed_results"]
        if not chars:
            result["trimming"] = layer(used, 0, "0.000000", "none")
        elif price is None:
            result["trimming"] = layer(used, tokens, None, "not_priced")
        else:
            cost = money(Decimal(tokens) * price.input_per_million)
            result["trimming"] = layer(used, tokens, cost, "estimate")

    # Recall and the tool-result cache are counted, but a count is not tokens saved.
    for name, field in (
        ("recall", "recalls"),
        ("tool_result_cache", "tool_cache_hits"),
    ):
        count = sums[field]
        extra = {}
        if name == "tool_result_cache":
            extra["misses"] = sums["tool_cache_misses"]
        if count is None:
            result[name] = layer(status="not_recorded", **extra)
        else:
            result[name] = layer(
                count, status="not_measured" if count else "none", **extra
            )

    # A stored answer saves the usage it first cost.
    hits = sums["stored_answer_hits"]
    if hits is None:
        result["stored_answers"] = layer(status="not_recorded")
    else:
        saved_in = sums["saved_input_tokens"] or 0
        saved_out = sums["saved_output_tokens"] or 0
        if not hits:
            result["stored_answers"] = layer(0, 0, "0.000000", "none")
        elif price is None:
            result["stored_answers"] = layer(
                hits, saved_in + saved_out, None, "not_priced"
            )
        else:
            cost = money(
                Decimal(saved_in) * price.input_per_million
                + Decimal(saved_out) * price.output_per_million
            )
            result["stored_answers"] = layer(hits, saved_in + saved_out, cost, "priced")

    # The knowledge layers' calls are not counted by the CLI yet.
    result["knowledge_layers"] = layer(status="not_reported")
    return result


def by_provider_and_model(user_id, day_start, month_start):
    """Savings for today and this month, per provider kind and model."""
    today = Q(hour__gte=day_start)
    sums = {}
    for name in NUMBERS:
        sums["month_" + name] = Sum(name)
        sums["today_" + name] = Sum(name, filter=today)
    rows = list(
        UsageTotal.objects.filter(user_id=user_id, hour__gte=month_start)
        .values("model_id", "provider_kind")
        .annotate(**sums)
        .order_by("provider_kind", "model_id")
    )
    listed = costs.price_list()
    origins = {
        row["model_id"]: row
        for row in ModelApproval.objects.filter(
            pk__in={row["model_id"] for row in rows}
        ).values("model_id", "origin", "provider", "provider_model")
    }
    entries = []
    for row in rows:
        _, price = costs.pricing(origins.get(row["model_id"], {}), listed)
        entry = {"provider": row["provider_kind"], "model": row["model_id"]}
        for period, prefix in (("today", "today_"), ("this_month", "month_")):
            values = {name: row[prefix + name] for name in NUMBERS}
            # Requests and token counts are always recorded: a sum is never null.
            for name in ("requests", "requests_without_usage", "cache_read_tokens"):
                values[name] = values[name] or 0
            entry[period] = layers(values, price)
        entries.append(entry)
    return entries
