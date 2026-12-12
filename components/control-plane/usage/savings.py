"""Savings by layer, provider and model, worked out when it is read (ADR 034 section 10).

Per hourly total the CLI records how often each layer was used. Reading
turns that into, for each provider kind and model, one entry per layer with:

- ``used``: how often the layer was used (null when not known),
- ``tokens_saved``: tokens it saved (null when there is no such number),
- ``cost_saved``: US dollars at the shipped list price (null when not worked out),
- ``cost_partial``: true when some of the usage came before Keeplane recorded the
  model's provider, so it is left out of ``cost_saved`` like it is from a model's cost,
- ``status``: why the other fields are what they are:
  ``priced`` (from list prices), ``estimate`` (a stated estimate), ``not_priced``
  (the price list has no rate for it), ``not_reported`` (the provider or the CLI
  did not report it), ``not_recorded`` (usage recorded before it was counted),
  ``not_measured`` (counted, but with no saving in tokens), ``none`` (not used).

A saving is never guessed: where a rate is missing the cost is null.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.db.models import F, Q, Sum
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
# Summed only over the rows that recorded the cache report count, so rows from
# before it was counted never count as reported requests.
CACHE_REPORTED = ("cache_reported_requests", "requests_cache_unreported")
# The counts a layer's cost is worked out from.
COST_FIELDS = {
    "provider_cache": ("cache_read_tokens",),
    "trimming": ("trimmed_chars",),
    "stored_answers": ("saved_input_tokens", "saved_output_tokens"),
}


def layer(
    used=None, tokens_saved=None, cost_saved=None, status="none", partial=False, **more
):
    return {
        "used": used,
        "tokens_saved": tokens_saved,
        "cost_saved": None if cost_saved is None else str(cost_saved),
        "status": status,
        "cost_partial": partial,
        **more,
    }


def money(amount):
    return (amount / MILLION).quantize(STEP, rounding=ROUND_HALF_UP)


def layers(sums, price, priced=None):
    """The six layers of one period of one provider and model.

    ``sums`` holds the period's summed counters, null where nothing was recorded.
    ``priced`` holds the same sums over the hours that may be priced (from the
    hour the model's provider was recorded, as for a model's cost); it is
    ``sums`` when omitted. ``price`` is the model's list price, or None.
    """
    priced = sums if priced is None else priced

    def partial(name):
        return any((sums[f] or 0) != (priced[f] or 0) for f in COST_FIELDS[name])

    def worked(name, amount, status):
        """(cost, status, partial): nothing priced at all is "not priced"."""
        if all(not priced[f] for f in COST_FIELDS[name]) and partial(name):
            return None, "not_priced", True
        return money(amount), status, partial(name)

    reads = sums["cache_read_tokens"] or 0
    unreported = sums["requests_cache_unreported"]
    reported = sums["cache_reported_requests"]
    result = {}

    # Provider cache: cache-read tokens priced at input rate minus cache-read rate.
    # "Used" is the requests whose answer carried a cache report (even at zero),
    # counted over the hours that recorded the report count.
    used = None if unreported is None or reported is None else reported - unreported
    if reads:
        if price is not None and price.cache_read_per_million is not None:
            rate = price.input_per_million - price.cache_read_per_million
            cost, status, part = worked(
                "provider_cache", Decimal(priced["cache_read_tokens"] or 0) * rate, "priced"
            )
            result["provider_cache"] = layer(used, reads, cost, status, part)
        else:
            result["provider_cache"] = layer(used, reads, None, "not_priced")
    elif unreported is None:
        result["provider_cache"] = layer(status="not_recorded")
    elif reported and unreported >= reported:
        result["provider_cache"] = layer(0, status="not_reported")
    else:
        result["provider_cache"] = layer(used, 0)

    # Trimming: characters at four per token, an estimate priced at the input rate.
    chars = sums["trimmed_chars"]
    if chars is None:
        result["trimming"] = layer(status="not_recorded")
    else:
        tokens = chars // CHARS_PER_TOKEN
        count = sums["trimmed_results"]
        if not chars:
            result["trimming"] = layer(count, 0)
        elif price is None:
            result["trimming"] = layer(count, tokens, None, "not_priced")
        else:
            cost, status, part = worked(
                "trimming",
                Decimal((priced["trimmed_chars"] or 0) // CHARS_PER_TOKEN)
                * price.input_per_million,
                "estimate",
            )
            result["trimming"] = layer(count, tokens, cost, status, part)

    # Recall and the tool-result cache are counted, but a count is not tokens saved.
    for name, field in (("recall", "recalls"), ("tool_result_cache", "tool_cache_hits")):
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

    # A stored answer saves the usage it first cost. A count with no saved tokens
    # recorded is not a saving of 0.
    hits = sums["stored_answer_hits"]
    saved_in, saved_out = sums["saved_input_tokens"], sums["saved_output_tokens"]
    if hits is None:
        result["stored_answers"] = layer(status="not_recorded")
    elif not hits:
        result["stored_answers"] = layer(0, 0)
    elif saved_in is None or saved_out is None:
        result["stored_answers"] = layer(hits, status="not_recorded")
    elif price is None:
        result["stored_answers"] = layer(hits, saved_in + saved_out, None, "not_priced")
    else:
        cost, status, part = worked(
            "stored_answers",
            Decimal(priced["saved_input_tokens"] or 0) * price.input_per_million
            + Decimal(priced["saved_output_tokens"] or 0) * price.output_per_million,
            "priced",
        )
        result["stored_answers"] = layer(hits, saved_in + saved_out, cost, status, part)

    # The knowledge layers' calls are not counted by the CLI yet.
    result["knowledge_layers"] = layer(status="not_reported")
    return result


def sums_for(queryset, first_hour, day_start, month_start):
    """Summed counters per provider kind and model, for today and this month."""
    today = Q(hour__gte=max(day_start, first_hour))
    reported = Q(requests_cache_unreported__isnull=False)
    sums = {}
    for name in NUMBERS + (CACHE_REPORTED[1],):
        sums["month_" + name] = Sum(name, filter=Q(hour__gte=first_hour))
        sums["today_" + name] = Sum(name, filter=today)
    expression = F("requests") - F("requests_without_usage")
    sums["month_cache_reported_requests"] = Sum(
        expression, filter=reported & Q(hour__gte=first_hour)
    )
    sums["today_cache_reported_requests"] = Sum(expression, filter=reported & today)
    return queryset.values("model_id", "provider_kind").annotate(**sums)


def period_sums(row, prefix):
    values = {name: row[prefix + name] for name in NUMBERS + CACHE_REPORTED}
    # Requests and token counts are always recorded: a sum is never null.
    for name in ("requests", "requests_without_usage", "cache_read_tokens"):
        values[name] = values[name] or 0
    return values


def by_provider_and_model(user_id, day_start, month_start):
    """Savings for today and this month, per provider kind and model.

    Cost leaves out usage from before Keeplane recorded the model's provider, as
    a model's own cost does (``costs.first_priced_hour``).
    """
    base = UsageTotal.objects.filter(user_id=user_id, hour__gte=month_start)
    rows = list(
        sums_for(base, month_start, day_start, month_start).order_by(
            "provider_kind", "model_id"
        )
    )
    listed = costs.price_list()
    origins = {
        row["model_id"]: row
        for row in ModelApproval.objects.filter(
            pk__in={row["model_id"] for row in rows}
        ).values(
            "model_id",
            "origin",
            "provider",
            "provider_model",
            "origin_recorded_at",
            "origin_hour_priced",
        )
    }
    entries = []
    for row in rows:
        origin = origins.get(row["model_id"], {})
        _, price = costs.pricing(origin, listed)
        later = None
        if price is not None:
            since = costs.first_priced_hour(
                origin["origin_recorded_at"], origin["origin_hour_priced"]
            )
            if since > month_start:
                later = {
                    (r["model_id"], r["provider_kind"]): r
                    for r in sums_for(
                        base.filter(model_id=row["model_id"]),
                        since,
                        day_start,
                        month_start,
                    )
                }.get((row["model_id"], row["provider_kind"]))
                if later is None:  # no usage at all from the priced hours
                    later = dict.fromkeys(
                        [p + n for p in ("today_", "month_") for n in NUMBERS + CACHE_REPORTED]
                    )
        entry = {"provider": row["provider_kind"], "model": row["model_id"]}
        for period, prefix in (("today", "today_"), ("this_month", "month_")):
            whole = period_sums(row, prefix)
            cut = whole if later is None else period_sums(later, prefix)
            entry[period] = layers(whole, price, cut)
        entries.append(entry)
    return entries
