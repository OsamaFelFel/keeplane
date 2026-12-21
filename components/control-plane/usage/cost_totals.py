"""Keeplane's estimate against what confirms it, per connection, provider model and day.

Worked out when it is read, from the hourly usage totals and the uploaded report days
already stored: no table, no job and no call to a provider. Developers' usage is summed
over everyone; no developer's figure, name or ID leaves this module (ADR 029).

For a day, the figure that confirms is, in this order: the provider's report for that
connection and model, when the day is final (all of the day's requests); else the charge
that answers stated (only the requests that carried one); else nothing. A report day that
is not final stays an estimate. The two are never added into one figure: a period row
holds the estimate of every request, the confirmed figure of the confirmed days and
requests, and the estimate of exactly those days and requests for the difference.

Limits: past days are priced with today's list (a list kept per day is a later change),
and an hourly row that only some requests have a charge for is left out of the
difference, because the estimate of part of a row is not stored.
"""

from collections import defaultdict
from datetime import datetime, time, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal

from django.db.models import F, Max, Min, Q, Sum
from django.utils import timezone
from model_registry.models import ModelApproval, ProviderConnection

from . import costs
from .models import ProviderReportDay, UsageTotal

PERIODS = ("today", "this_month", "last_month")
UTC = dt_timezone.utc
CENT = Decimal("0.01")
SHARE = Decimal("0.05")
EIGHT = Decimal("0.00000001")
ZERO = Decimal(0)
EARLIEST = datetime.min.replace(tzinfo=UTC)

ANSWER = "provider_answer"
REPORT = "provider_report"

CONFIRMED_BY_ANSWERS = "confirmed_by_answers"
CONFIRMED_BY_REPORT = "confirmed_by_report"
PARTLY = "partly_confirmed"
DIFFERS = "differs"
ESTIMATE_ONLY = "estimate_only"


def money(value):
    return None if value is None else format(value.quantize(EIGHT), "f")


def bounds(period, now):
    """The first and last UTC day of ``period`` (``today``, ``this_month``, ``last_month``)."""
    today = now.astimezone(UTC).date()
    first = today.replace(day=1)
    if period == "today":
        return today, today
    if period == "last_month":
        last = first - timedelta(days=1)
        return last.replace(day=1), last
    following = (first + timedelta(days=32)).replace(day=1)
    return first, following - timedelta(days=1)


def midnight(day):
    return datetime.combine(day, time.min, tzinfo=UTC)


def differs(confirmed, estimate):
    """More than a cent and more than 5% of the estimate of the same days."""
    gap = abs(confirmed - estimate)
    return gap > CENT and gap > SHARE * estimate


class Group:
    """One result row's figures, worked out day by day."""

    def __init__(self, connection_id, provider_model):
        self.connection_id = connection_id
        self.provider_model = provider_model
        self.models = set()
        self.priced = set()
        self.unpriced_with_usage = False
        self.partial = False
        self.requests = 0
        # Priced tokens per Keeplane model, for the period and for each day.
        self.period_tokens = defaultdict(lambda: [0, 0, 0, 0])
        self.day_tokens = defaultdict(lambda: [0, 0, 0, 0])
        self.complete_tokens = defaultdict(lambda: [0, 0, 0, 0])
        self.days = defaultdict(
            lambda: {
                "requests": 0,
                "charge": ZERO,
                "charge_requests": 0,
                "complete_charge": ZERO,
                "complete_requests": 0,
                "unmatched": False,
            }
        )
        # Days that hold usage this module cannot price: no price, or hours from
        # before the model's origin was recorded. They are left out of the difference.
        self.not_comparable = set()
        self.reports = {}


def add(target, tokens):
    for index, value in enumerate(tokens):
        target[index] += value


def estimate_of(group, prices, tokens_by):
    """Sum of each model's cost over ``tokens_by`` (keys are model or (model, day))."""
    total = ZERO
    for key, tokens in tokens_by.items():
        model = key[0] if isinstance(key, tuple) else key
        total += costs.tokens_cost(prices[model], tokens)
    return total


def gather(start, end):
    """The usage of every developer, grouped by model and hour, in one query."""
    complete = Q(provider_charge_requests__gte=F("requests"), requests__gt=0)
    sums = {"t_" + name: Sum(name, default=0) for name in costs.KINDS}
    sums |= {
        "c_" + name: Sum(name, filter=complete, default=0) for name in costs.KINDS
    }
    sums |= {
        "n_requests": Sum("requests", default=0),
        "n_charge": Sum("provider_charge_usd"),
        "n_charge_requests": Sum("provider_charge_requests", default=0),
        "c_charge": Sum("provider_charge_usd", filter=complete),
        "c_requests": Sum("requests", filter=complete, default=0),
    }
    return list(
        UsageTotal.objects.filter(hour__gte=start, hour__lt=end)
        .values("model_id", "hour")
        .annotate(**sums)
        .order_by()
    )


def build(period, now=None):
    now = now or timezone.now()
    first, last = bounds(period, now)
    start, end = midnight(first), midnight(last + timedelta(days=1))
    listed = costs.price_list()
    rows = gather(start, end)
    origins = {
        row["model_id"]: row
        for row in ModelApproval.objects.filter(connection__isnull=False).values(
            *costs.ORIGIN_FIELDS, "connection_id"
        )
    }
    groups = {}
    members = defaultdict(set)

    def group_for(key):
        if key not in groups:
            groups[key] = Group(*key)
            groups[key].models = members[key]
        return groups[key]

    prices = {}
    since = {}
    for model, origin in origins.items():
        status, price = costs.pricing(origin, listed)
        if price is not None:
            prices[model] = price
            recorded = origin["origin_recorded_at"]
            since[model] = (
                EARLIEST
                if recorded is None
                else costs.first_priced_hour(recorded, origin["origin_hour_priced"])
            )
        # A model with no recorded provider model is in a row of its own, never
        # matched to a report line.
        members[(origin["connection_id"], origin["provider_model"])].add(model)
    for row in rows:
        origin = origins.get(row["model_id"])
        if origin is None:
            continue  # a model with no connection: nothing is paid for it
        model = row["model_id"]
        group = group_for((origin["connection_id"], origin["provider_model"]))
        day = row["hour"].astimezone(UTC).date()
        figures = group.days[day]
        figures["requests"] += row["n_requests"]
        group.requests += row["n_requests"]
        charged = min(row["n_charge_requests"], row["n_requests"])
        if charged:
            figures["charge"] += row["n_charge"] or ZERO
            figures["charge_requests"] += charged
        if model not in prices:
            group.unpriced_with_usage = True
            group.not_comparable.add(day)
            continue
        if row["hour"] < since[model]:
            group.partial = True
            group.not_comparable.add(day)
            continue
        group.priced.add(model)
        tokens = [row["t_" + name] for name in costs.KINDS]
        add(group.period_tokens[model], tokens)
        add(group.day_tokens[(model, day)], tokens)
        if row["c_requests"]:
            figures["complete_charge"] += row["c_charge"] or ZERO
            figures["complete_requests"] += row["c_requests"]
            add(
                group.complete_tokens[(model, day)],
                [row["c_" + name] for name in costs.KINDS],
            )
    covered = {
        row["connection_id"]: row
        for row in ProviderReportDay.objects.filter(connection__isnull=False)
        .values("connection_id")
        .annotate(first=Min("day"), last=Max("day"), received=Max("received_at"))
    }
    for found in (
        ProviderReportDay.objects.filter(day__gte=first, day__lte=last)
        .values("connection_id", "model", "day", "usd", "final", "received_at")
        .order_by("connection_id", "model", "day")
    ):
        key = (found["connection_id"], found["model"])
        group = group_for(key)
        group.reports[found["day"]] = found
    # How a connection is confirmed describes the connection, not the period: any
    # stored usage of its models that carried a charge, in the whole retained window.
    charged = set(
        UsageTotal.objects.filter(provider_charge_requests__gt=0)
        .values_list("model_id", flat=True)
        .distinct()
    )
    charged_connections = {
        origin["connection_id"] for model, origin in origins.items() if model in charged
    }
    connections = {
        record.pk: record for record in ProviderConnection.objects.order_by("name")
    }
    result = []
    for group in groups.values():
        record = connections.get(group.connection_id)
        if record is not None:
            result.append(row_of(group, record, prices))
    result.sort(key=lambda item: (item["connection"]["name"], item["provider_model"]))
    return {
        "period": {"first": first.isoformat(), "last": last.isoformat()},
        "price_list_date": listed.date.isoformat() if listed else None,
        "rows": result,
        "connections": [
            connection_of(record, covered.get(record.pk), record.pk in charged_connections)
            for record in connections.values()
        ],
    }


def connection_of(record, report, answered):
    return {
        "id": str(record.pk),
        "name": record.name,
        "kind": record.kind,
        "confirmed_by": (
            "uploaded_reports" if report else "answers" if answered else "none"
        ),
        "covers": (
            {"first": report["first"].isoformat(), "last": report["last"].isoformat()}
            if report
            else None
        ),
        "received_at": report["received"].isoformat() if report else None,
    }


def row_of(group, record, prices):
    has_price = bool(group.models & prices.keys())
    no_price = bool(group.models) and not has_price
    estimate = None
    if not no_price:
        estimate = estimate_of(group, prices, group.period_tokens)
    partial = group.partial or (group.unpriced_with_usage and has_price)
    confirmed = ZERO
    confirmed_requests = 0
    sources = set()
    received = None
    compared = ZERO
    estimate_compared = ZERO
    has_comparison = False
    days = set(group.days) | {
        day for day, found in group.reports.items() if found["final"]
    }
    # Per day: 0 nothing confirmed, 1 by answers in full, 2 by report, 3 partly.
    kinds = []
    for day in sorted(days):
        figures = group.days.get(day)
        requests = figures["requests"] if figures else 0
        found = group.reports.get(day)
        comparable = day not in group.not_comparable
        if found is not None and found["final"]:
            confirmed += found["usd"]
            confirmed_requests += requests
            sources.add(REPORT)
            received = max(received, found["received_at"]) if received else found["received_at"]
            kinds.append(REPORT)
            if comparable:
                has_comparison = True
                compared += found["usd"]
                estimate_compared += estimate_of(
                    group,
                    prices,
                    {k: v for k, v in group.day_tokens.items() if k[1] == day},
                )
        elif figures and figures["charge_requests"]:
            confirmed += figures["charge"]
            confirmed_requests += figures["charge_requests"]
            sources.add(ANSWER)
            kinds.append(ANSWER if figures["charge_requests"] >= requests else "part")
            if figures["complete_requests"]:
                has_comparison = True
                compared += figures["complete_charge"]
                estimate_compared += estimate_of(
                    group,
                    prices,
                    {k: v for k, v in group.complete_tokens.items() if k[1] == day},
                )
        else:
            kinds.append(None)
    difference = estimate_difference = None
    gap_differs = False
    if has_comparison:
        estimate_difference = estimate_compared
        difference = compared - estimate_compared
        gap_differs = differs(compared, estimate_compared)
    if gap_differs:
        status = DIFFERS
    elif not sources:
        status = ESTIMATE_ONLY
    elif all(kind == ANSWER for kind in kinds):
        status = CONFIRMED_BY_ANSWERS
    elif all(kind == REPORT for kind in kinds):
        status = CONFIRMED_BY_REPORT
    else:
        status = PARTLY
    return {
        "connection": {"id": str(record.pk), "name": record.name},
        "provider_model": group.provider_model,
        "models": sorted(group.models),
        "estimate_usd": money(estimate),
        "estimate_partial": partial,
        "no_price": no_price,
        "confirmed_usd": money(confirmed) if sources else None,
        "confirmed_requests": confirmed_requests,
        "requests": group.requests,
        "estimate_of_confirmed_usd": money(estimate_difference),
        "difference_usd": money(difference),
        "differs": gap_differs,
        "status": status,
        "confirmed_by": sorted(sources),
        "report_received_at": received.date().isoformat() if received else None,
    }
