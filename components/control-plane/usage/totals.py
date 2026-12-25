"""Add usage reports to hourly totals and read them back for one developer.

The caller passes the account established by authentication; nothing here
takes an account from a report. Days and months follow the time zone the
developer asks for. Totals are hourly, so a day or month starts at the UTC
hour nearest local midnight, at most 30 minutes away. In a zone with a
half-hour offset the two hours are equally near and the earlier one is used:
in India (UTC+5:30) the day starts at 18:00 UTC, half an hour before midnight.
"""

import re
import zoneinfo
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.db import IntegrityError, transaction
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce, Least
from django.utils import timezone
from request_records import store as record_store

from . import costs, origin_hour
from . import savings as savings_report
from .models import SeenReport, UsageTotal

COUNTS = (
    "input_tokens",
    "cache_write_tokens",
    "cache_read_tokens",
    "output_tokens",
    "requests",
    "requests_without_usage",
    "requests_without_kinds",
)
# An older CLI's report has none of these: all its input is new input.
OPTIONAL_COUNTS = ("cache_write_tokens", "cache_read_tokens", "requests_without_kinds")
# Added to the usage answer only for a CLI that asks (ADR 031): an older CLI
# refuses an answer with fields it doesn't know.
KIND_COUNTS = OPTIONAL_COUNTS
KINDS_HEADER = "Keeplane-Usage-Kinds"
# Turns that timed out (task 013-22): a report may carry 1; the answer holds the
# count only for a CLI that asks, so an older CLI never meets a field it doesn't know.
TIMED_OUT = "timed_out_turns"
TIMEOUTS_HEADER = "Keeplane-Usage-Timeouts"
# Requests whose answer had usage but no cache field (ADR 034 section 3), and
# whether a period's cache reads had no cache rate to price them. Both are in
# the answer only for a CLI that asks. The count is null in a period whose hours
# were all recorded before it was counted ("not recorded").
UNREPORTED = "requests_cache_unreported"
CACHE_REPORTS_HEADER = "Keeplane-Usage-Cache-Reports"
# Savings counters (ADR 034 section 10). A report may carry any of them; each is
# null (not recorded) in the stored hour until a report has it. An older CLI
# sends none, and an older server ignores them.
SAVINGS_COUNTS = (
    "trimmed_chars",
    "trimmed_results",
    "recalls",
    "tool_cache_hits",
    "tool_cache_misses",
    "stored_answer_hits",
    "saved_input_tokens",
    "saved_output_tokens",
)
SAVINGS_HEADER = "Keeplane-Usage-Savings"
# ADR 035 section 9: the provider's own charge and the requests priced as estimates.
# A report may carry them; the answer holds them only for a CLI that asks.
CHARGE = "provider_charge_usd"
CHARGE_REQUESTS = "provider_charge_requests"
ESTIMATED = "requests_estimated"
CHARGES_HEADER = "Keeplane-Usage-Charges"
MAX_CHARGE = Decimal(10) ** 9
# The column holds 20 digits with 8 after the point; a total stays well inside it.
MAX_CHARGE_TOTAL = Decimal(10) ** 11
# The provider kinds a report may name (ADR 034 section 3); any other value is "other".
PROVIDER_KINDS = ("anthropic", "openai", "openai_compatible", "other")
TRIM_MODES = ("cache", "trim")
MAX_SAVINGS_COUNT = 10**11
# Caps for one report (one turn, one model). Larger numbers are lowered to these.
MAX_REQUESTS = 10_000
MAX_TOKENS_PER_REQUEST = 10_000_000
# No hourly total grows past this, however many reports arrive.
MAX_TOTAL = 10**15
# The zones furthest ahead of (UTC+14) and behind (UTC-12) UTC.
AHEAD = timedelta(hours=14)
BEHIND = timedelta(hours=12)
ZONE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}")


class UsageError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def capped(report):
    """Return the counts of a valid report, lowered to the caps.

    The cache counts and ``requests_without_kinds`` may be left out (an older
    CLI); they then count as 0. ``input_tokens`` is all input, so the cache
    counts are parts of it: a report whose write and read together exceed it is
    refused. Each count is capped like ``input_tokens``.
    """
    values = {}
    for name in COUNTS:
        value = report.get(name)
        if name in OPTIONAL_COUNTS and name not in report:
            value = 0
        if type(value) is not int or value < 0:
            raise UsageError(f"Send {name} as a whole number, 0 or more")
        values[name] = value
    # A turn answered wholly from stored answers has no request (ADR 034 section 6).
    replays = report.get("stored_answer_hits")
    if values["requests"] < 1 and not (type(replays) is int and replays > 0):
        raise UsageError("Send a report for at least one request")
    if (
        values["cache_write_tokens"] + values["cache_read_tokens"]
        > (values["input_tokens"])
    ):
        raise UsageError(
            "Send cache write and cache read tokens that fit in input_tokens"
        )
    # An older CLI doesn't send the count: it is then not recorded, never 0.
    unreported = report.get(UNREPORTED)
    if unreported is not None and (type(unreported) is not int or unreported < 0):
        raise UsageError(f"Send {UNREPORTED} as a whole number, 0 or more")
    stopped = report.get(TIMED_OUT, 0)
    if type(stopped) is not int or not 0 <= stopped <= 1:
        raise UsageError(f"Send {TIMED_OUT} as 0 or 1")
    estimated = report.get(ESTIMATED, 0)
    if type(estimated) is not int or estimated < 0:
        raise UsageError(f"Send {ESTIMATED} as a whole number, 0 or more")
    charge, charged = None, None
    if report.get(CHARGE) is not None:
        value = report[CHARGE]
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise UsageError(f"Send {CHARGE} as US dollars, 0 or more")
        try:
            charge = Decimal(str(value))
        except InvalidOperation:
            raise UsageError(f"Send {CHARGE} as US dollars, 0 or more") from None
        if not charge.is_finite() or charge < 0:
            raise UsageError(f"Send {CHARGE} as US dollars, 0 or more")
        charge = min(charge, MAX_CHARGE).quantize(Decimal("0.00000001"))
        charged = report.get(CHARGE_REQUESTS)
        if type(charged) is not int or charged < 1:
            raise UsageError(f"Send {CHARGE_REQUESTS} as a whole number, 1 or more")
    saved = {}
    for name in SAVINGS_COUNTS:
        value = report.get(name)
        if value is not None and (type(value) is not int or value < 0):
            raise UsageError(f"Send {name} as a whole number, 0 or more")
        saved[name] = None if value is None else min(value, MAX_SAVINGS_COUNT)
    kind = report.get("provider_kind")
    if kind is not None:
        kind = kind if kind in PROVIDER_KINDS else "other"
    mode = report.get("trim_mode")
    mode = mode if mode in TRIM_MODES else None
    requests = min(values["requests"], MAX_REQUESTS)
    without = min(values["requests_without_usage"], requests)
    estimated = min(estimated, without)
    most_tokens = (requests - without + estimated) * MAX_TOKENS_PER_REQUEST
    input_tokens = min(values["input_tokens"], most_tokens)
    write = min(values["cache_write_tokens"], input_tokens)
    read = min(values["cache_read_tokens"], input_tokens - write)
    return {
        "input_tokens": input_tokens,
        "cache_write_tokens": write,
        "cache_read_tokens": read,
        "output_tokens": min(values["output_tokens"], most_tokens),
        "requests": requests,
        "requests_without_usage": without,
        "requests_without_kinds": min(
            values["requests_without_kinds"], requests - without
        ),
        TIMED_OUT: stopped,
        ESTIMATED: estimated,
        CHARGE: charge,
        CHARGE_REQUESTS: None if charged is None else min(charged, requests - without),
        **saved,
        "provider_kind": kind,
        "trim_mode": mode,
        UNREPORTED: (
            None if unreported is None else min(unreported, requests - without)
        ),
    }


def current_hour(now=None):
    now = (now or timezone.now()).astimezone(dt_timezone.utc)
    return now.replace(minute=0, second=0, microsecond=0)


def retention_cutoff(now=None):
    """Totals whose hour starts before this are older than the previous month.

    The zone furthest behind UTC is the last to leave a month, so its current
    month decides which month is "previous" for someone. That previous month
    starts earliest in the zone furthest ahead of UTC, so the cut-off is its
    start there: every developer's previous month is kept whole.
    """
    behind = (now or timezone.now()).astimezone(dt_timezone.utc) - BEHIND
    months = behind.year * 12 + behind.month - 2  # the month before, counted from 0
    year, month = divmod(months, 12)
    return datetime(year, month + 1, 1, tzinfo=dt_timezone.utc) - AHEAD


def delete_old_totals(now=None):
    cutoff = retention_cutoff(now)
    SeenReport.objects.filter(seen_at__lt=cutoff).delete()
    # Request records are kept as long as the totals. There is one for each
    # request, so a few go at a time.
    record_store.delete_old_records(now, record_store.PURGE_ROWS)
    return UsageTotal.objects.filter(hour__lt=cutoff).delete()[0]


def add(user_id, model_id, counts, now=None, report_id=None):
    """Add one capped report to the developer's total for this hour and model.

    A report with an ID already seen for this developer adds nothing and returns
    False. A report with no ID (an older CLI) is always added.
    """
    increase = {
        name: Least(F(name) + counts.get(name, 0), MAX_TOTAL)
        for name in (*COUNTS, TIMED_OUT)
    }
    increase[ESTIMATED] = Least(F(ESTIMATED) + counts.get(ESTIMATED, 0), MAX_TOTAL)
    if counts.get(CHARGE) is not None:
        # Never past the column's own maximum, whatever reports arrive.
        increase[CHARGE] = Least(
            Coalesce(F(CHARGE), Value(Decimal(0), output_field=DecimalField()))
            + counts[CHARGE],
            Value(MAX_CHARGE_TOTAL, output_field=DecimalField()),
        )
        increase[CHARGE_REQUESTS] = Least(
            Coalesce(F(CHARGE_REQUESTS), 0) + (counts.get(CHARGE_REQUESTS) or 0), MAX_TOTAL
        )
    if counts.get(UNREPORTED) is not None:
        # Hours recorded before this was counted stay as they are until the
        # first report that has it; that hour then counts from this report on.
        increase[UNREPORTED] = Least(
            Coalesce(F(UNREPORTED), 0) + counts[UNREPORTED], MAX_TOTAL
        )
    for name in SAVINGS_COUNTS:
        if counts.get(name) is not None:
            increase[name] = Least(Coalesce(F(name), 0) + counts[name], MAX_TOTAL)
    if counts.get("provider_kind") is not None:
        increase["provider_kind"] = counts["provider_kind"]
    if counts.get("trim_mode") is not None:
        increase["trim_mode"] = counts["trim_mode"]
    # The cache parts of a total never pass its input, whatever the caps did.
    whole = increase["input_tokens"]
    increase["cache_write_tokens"] = Least(
        F("cache_write_tokens") + counts.get("cache_write_tokens", 0), whole
    )
    increase["cache_read_tokens"] = Least(
        F("cache_read_tokens") + counts.get("cache_read_tokens", 0),
        whole - increase["cache_write_tokens"],
    )
    with transaction.atomic():
        if report_id is not None:
            try:
                with transaction.atomic():
                    SeenReport.objects.create(
                        user_id=user_id,
                        report_id=report_id,
                        seen_at=now or timezone.now(),
                    )
            except IntegrityError:
                return False
        # Ordered against Keeplane recording the model's provider, and the hour
        # read after that, so the report lands either before or after it.
        origin_hour.adding_report(model_id)
        hour = current_hour(now)
        rows = UsageTotal.objects.filter(user_id=user_id, model_id=model_id, hour=hour)
        if not rows.update(**increase):
            try:
                with transaction.atomic():
                    UsageTotal.objects.create(
                        user_id=user_id, model_id=model_id, hour=hour, **counts
                    )
            except IntegrityError:
                # Another copy created this hour's row first; add to it.
                rows.update(**increase)
        delete_old_totals(now)
    return True


def time_zone(name):
    if name is None:
        return zoneinfo.ZoneInfo("UTC")
    if not isinstance(name, str) or not ZONE_NAME.fullmatch(name) or len(name) > 64:
        raise UsageError("Send a time zone such as Europe/Berlin")
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        raise UsageError("Send a time zone such as Europe/Berlin") from None


def nearest_hour(moment):
    """The UTC hour nearest a moment; a moment exactly on the half hour rounds down."""
    moment = moment.astimezone(dt_timezone.utc)
    hour = moment.replace(minute=0, second=0, microsecond=0)
    return hour + timedelta(hours=1) if moment - hour > timedelta(minutes=30) else hour


def periods(zone, now=None):
    """Return the UTC hours that start today and this month in the developer's zone."""
    local = (now or timezone.now()).astimezone(zone)
    day = datetime(local.year, local.month, local.day, tzinfo=zone)
    month = datetime(local.year, local.month, 1, tzinfo=zone)
    return local, nearest_hour(day), nearest_hour(month)


def own_usage(
    user_id,
    zone,
    now=None,
    kinds=False,
    timeouts=False,
    cache_reports=False,
    savings=False,
    charges=False,
):
    """The developer's totals and estimated cost per model, today and this month.

    The two cache counts and ``requests_without_kinds`` are in each period only
    when ``kinds`` is true, and ``timed_out_turns`` only when ``timeouts`` is.
    ``requests_cache_unreported`` (and the price flag added by ``costs``) only
    when ``cache_reports`` is; the count is null where nothing was recorded.
    The ``savings`` list (``usage.savings``) only when ``savings`` is.
    """
    local, day_start, month_start = periods(zone, now)
    today = Q(hour__gte=day_start)
    sums = {}
    for name in (*COUNTS, TIMED_OUT, ESTIMATED):
        sums["month_" + name] = Sum(name)
        sums["today_" + name] = Sum(name, filter=today, default=0)
    # Sum of nothing but nulls is null: "not recorded".
    for name in (CHARGE, CHARGE_REQUESTS):
        sums["month_" + name] = Sum(name)
        sums["today_" + name] = Sum(name, filter=today)
    sums["month_" + UNREPORTED] = Sum(UNREPORTED)
    sums["today_" + UNREPORTED] = Sum(UNREPORTED, filter=today)
    rows = (
        UsageTotal.objects.filter(user_id=user_id, hour__gte=month_start)
        .values("model_id")
        .annotate(**sums)
        .order_by("model_id")
    )
    rows = list(rows)

    def period(row, which):
        found = {name: row[which + name] for name in (*COUNTS, TIMED_OUT, UNREPORTED)}
        found[ESTIMATED] = row[which + ESTIMATED]
        total, seen = row[which + CHARGE], row[which + CHARGE_REQUESTS]
        found[CHARGE] = (
            None if total is None
            else format(Decimal(total).quantize(Decimal("0.00000001")), "f")
        )
        found[CHARGE_REQUESTS] = seen
        # Complete when every counted request, those with no usage included, carried a
        # charge: only then is the total comparable with Keeplane's own figure.
        counted = row[which + "requests"]
        found["provider_charge_complete"] = bool(seen) and seen >= counted > 0
        return found

    usage = {
        "time_zone": zone.key,
        "today": local.date().isoformat(),
        "month": local.strftime("%Y-%m"),
        "models": [
            {
                "model": row["model_id"],
                "today": period(row, "today_"),
                "this_month": period(row, "month_"),
            }
            for row in rows
        ],
    }
    usage = costs.add_estimates(user_id, usage, day_start, month_start)
    for item in usage["models"]:
        for period in ("today", "this_month"):
            for name in () if kinds else KIND_COUNTS:
                del item[period][name]
            if not timeouts:
                del item[period][TIMED_OUT]
            if not charges:
                for name in (ESTIMATED, CHARGE, CHARGE_REQUESTS, "provider_charge_complete"):
                    del item[period][name]
            if not cache_reports:
                del item[period][UNREPORTED]
                del item[period][costs.NOT_PRICED]
    if savings:
        usage["savings"] = savings_report.by_provider_and_model(
            user_id, day_start, month_start
        )
    return usage
