"""Report each turn's usage and show the developer their own usage (Spec 009 ST31).

ADR 029: after each turn ``keeplane code`` sends one report per model, with
the counts its relay read from the gateway's answers, with input split into
new, cache write and cache read (ADR 031). ``keeplane usage`` shows
the signed-in developer's own tokens and estimated cost per model, for today
and this month in the machine's time zone. The server takes the developer from
the sign-in, and there is no way to ask for anyone else (D191).
"""

import json
import os
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

if __package__:
    from . import cost_ledger, provider_charge
    from .credential_profile import opened
    from .server_connection import ConnectionError, request
else:
    import cost_ledger
    import provider_charge
    from credential_profile import opened
    from server_connection import ConnectionError, request

ROUTE = "/api/runtime/usage"
COUNTS = (
    "input_tokens",
    "cache_write_tokens",
    "cache_read_tokens",
    "output_tokens",
    "requests",
    "requests_without_usage",
    "requests_without_kinds",
    "requests_cache_unreported",
)
# An older server's answer has none of these: they read as none, and all of
# its input as new input. The server adds them only when asked with this header
# (an older CLI refuses an answer with fields it doesn't know).
KIND_COUNTS = ("cache_write_tokens", "cache_read_tokens", "requests_without_kinds")
# ADR 034 section 3: requests whose answer had usage but no cache field, and
# whether the period's cache reads had no cache rate in the price list. Both
# come only when asked for with a header; an older server sends neither. The
# count is null for usage recorded before it existed ("not recorded").
UNREPORTED = "requests_cache_unreported"
NOT_PRICED = "cache_read_not_priced"
# A turn that timed out is reported with one more count, and shown in its own
# line (task 013-22). An older server ignores the count and the header; an older
# CLI never sends the header, so it never gets the field.
TIMED_OUT = "timed_out_turns"
# ADR 034 section 10: the savings counters a report may carry, per model, and the
# header that asks the server for the savings list. A server that doesn't know
# the counters ignores them; one that doesn't know the header leaves out the list.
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
TRIM_FIELDS = ("trimmed_chars", "trimmed_results")
STORED_FIELDS = ("stored_answer_hits", "saved_input_tokens", "saved_output_tokens")
TRIM_MODES = ("cache", "trim")
PROVIDER_KINDS = ("anthropic", "openai", "openai_compatible", "other")
SAVINGS_LAYERS = (
    ("provider_cache", "Provider cache"),
    ("trimming", "Trimming"),
    ("recall", "Recall"),
    ("tool_result_cache", "Tool-result cache"),
    ("stored_answers", "Stored answers"),
    ("knowledge_layers", "Knowledge layers"),
)
SAVINGS_STATUSES = (
    "priced",
    "estimate",
    "not_priced",
    "not_reported",
    "not_recorded",
    "not_measured",
    "none",
)
KINDS_HEADER = {
    "Keeplane-Usage-Savings": "1",
    "Keeplane-Usage-Kinds": "1",
    "Keeplane-Usage-Timeouts": "1",
    "Keeplane-Usage-Cache-Reports": "1",
    "Keeplane-Usage-Charges": "1",
}
# ADR 035 section 9: requests with no usage that were priced at the turn's dearest
# request, the provider's own charge and whether every counted request carried one.
ESTIMATED = "requests_estimated"
CHARGE = "provider_charge_usd"
CHARGE_REQUESTS = "provider_charge_requests"
CHARGE_COMPLETE = "provider_charge_complete"
OLD_COUNTS = tuple(
    name for name in COUNTS if name not in KIND_COUNTS and name != UNREPORTED
)
PERIOD_FIELDS = frozenset(OLD_COUNTS) | {"estimated_cost", "cost_partial"}
OPTIONAL_FIELDS = frozenset(KIND_COUNTS) | {
    TIMED_OUT, UNREPORTED, NOT_PRICED, ESTIMATED, CHARGE, CHARGE_COMPLETE,
    CHARGE_REQUESTS}
STATUSES = ("estimate", "local", "no_list_price")
MAX_MODELS = 1000
# The same zone names the server takes.
ZONE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+){0,2}")
COST = re.compile(r"\d{1,15}\.\d{1,6}")
def rounded(charge):
    """A charge as text to 8 decimal places, as the server keeps it; else as it came."""
    try:
        value = Decimal(str(charge)).quantize(Decimal("0.00000001"), ROUND_HALF_UP)
    except (ArithmeticError, ValueError):
        return charge
    return format(value, "f")


COST8 = re.compile(r"\d{1,15}(?:\.\d{1,8})?")
MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

# Wording decided by the associate product owner (9 November).
ESTIMATE_LABEL = (
    "Costs are estimates from each provider's list price (price list of "
    "{date}), in US dollars."
)
NO_LIST_PRICE = "no list price"
LOCAL_COST = "—"
NO_TOKENS = "{model}: {count} requests didn't report tokens, so its totals may be low."
NO_TOKENS_ONE = "{model}: 1 request didn't report tokens, so its totals may be low."
# Product questions for the associate product owner (task 009-10).
TIMED_OUT_NOTE = (
    "{model}: {count} turns timed out; the usage they recorded is included."
)
TIMED_OUT_NOTE_ONE = "{model}: 1 turn timed out; the usage it recorded is included."
PARTIAL_COST = "{model}: some of its tokens couldn't be priced, so its cost may be low."
HEADING = "Your usage for today, {today}, and this month, {month}{utc}."
NOTHING_YET = "You haven't used any models this month."
NOT_RECORDED = (
    "Keeplane couldn't record this task's usage of {models}, so "
    "`keeplane usage` may show less than you used."
)
NO_USAGE_ROUTE = (
    "This Keeplane server doesn't show usage yet. Ask your admin to update it."
)


def tool_counts(stats):
    """The savings counters of a turn's tool server (``result_cache.read_stats``)."""
    if not isinstance(stats, dict):
        return {}
    hits, misses = stats.get("cache_hits"), stats.get("cache_misses")
    total = lambda side: sum(v for v in side.values() if type(v) is int) if isinstance(side, dict) else 0  # noqa: E731
    recalls = stats.get("recalls")
    return {
        "recalls": recalls if type(recalls) is int else 0,
        "tool_cache_hits": total(hits),
        "tool_cache_misses": total(misses),
    }


def payloads(project_id, counts, timed_out=False, provider_kind=None, tool_stats=None,
             trimming=False, stored=False):
    """``(model, payload)`` for each model a turn's counts hold a report for.

    Each report also names the provider kind, and carries the relay's trimming and
    stored-answer counts that the model's row holds (ADR 034 section 10). The turn's
    tool server counts are not per model: they go with the model with most requests.
    A turn that timed out is marked as timed out. A payload holds only counts.
    """
    tools = tool_counts(tool_stats)
    busiest = max(
        (m for m, r in (counts or {}).items() if isinstance(r, dict)),
        key=lambda m: (counts[m].get("requests") or 0, m),
        default=None,
    )
    for model in sorted(counts or {}):
        row = counts[model]
        # A turn answered wholly from stored answers made no request but still
        # saved the usage those answers first cost (ADR 034 section 6).
        if not isinstance(row, dict) or not (
            row.get("requests") or row.get("stored_answer_hits")
        ):
            continue
        payload = {"project_id": project_id, "model": model}
        payload.update({name: row.get(name, 0) for name in COUNTS})
        if row.get(ESTIMATED):
            payload[ESTIMATED] = row[ESTIMATED]
        if row.get(CHARGE) is not None and row.get(CHARGE_REQUESTS):
            payload[CHARGE], payload[CHARGE_REQUESTS] = rounded(row[CHARGE]), row[CHARGE_REQUESTS]
        # One kind for the turn, or a kind for each model (a pair's two models).
        kind = provider_kind.get(model) if isinstance(provider_kind, dict) else provider_kind
        if kind is not None:
            payload["provider_kind"] = kind
        # Left out when the turn didn't count them: the server reads that as not recorded.
        payload.update({n: row[n] for n in SAVINGS_COUNTS if n in row})
        # The mode trimming ran in (ADR 034 section 4); left out when trimming was off.
        if row.get("trim_mode") in TRIM_MODES:
            payload["trim_mode"] = row["trim_mode"]
        # A layer that was on but did nothing is a recorded zero, not "not recorded".
        for on, names in ((trimming, TRIM_FIELDS), (stored, STORED_FIELDS)):
            if on:
                for name in names:
                    payload.setdefault(name, 0)
        if model == busiest:
            payload.update(tools)
        if timed_out:
            payload[TIMED_OUT] = 1
        yield model, payload


def send_payload(issuer, credential, payload, timeout=None):
    """Send one report; True when the server accepted it (204)."""
    try:
        extra = {} if timeout is None else {"timeout": timeout}
        request(issuer, ROUTE, credential, method="POST", expected=204,
                payload=payload, **extra)
    except ConnectionError:  # The server, the network or an expired sign-in.
        return False
    return True


def report_turn(issuer, project_id, credential, counts, timed_out=False,
                provider_kind=None, tool_stats=None, trimming=False, stored=False,
                ids=None, before=None, after=None):
    """Send one report per model the turn used; return a warning line or "".

    A turn that timed out is reported the same way, marked as timed out (see ``payloads``).

    ``ids`` gives a report ID for each model: it is sent as ``report_id``, and the
    server adds a report with an ID it has already had only once. ``before(model,
    payload)`` is called just before a model's report is sent and ``after(model)`` once
    the server has accepted it (the request journal's ``reporting`` and ``reported``
    lines).

    A report that fails never fails the turn: the developer is told that
    their usage may be low (ADR 029).
    """
    failed = []
    for model, payload in payloads(project_id, counts, timed_out, provider_kind,
                                   tool_stats, trimming, stored):
        if ids and ids.get(model):
            payload["report_id"] = ids[model]
        if before is not None:
            before(model, payload)
        if send_payload(issuer, credential, payload):
            if after is not None:
                after(model)
        else:
            failed.append(model)
    if not failed:
        return ""
    return NOT_RECORDED.format(models=joined(failed)) + "\n"


def joined(names):
    """ "A", "A and B", "A, B and C": the decided way to list models."""
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def zone_from_path(path):
    """``Area/City`` from a zoneinfo file's path, or None."""
    parts = str(path).replace("\\", "/").split("/zoneinfo/")
    if len(parts) < 2:
        return None
    return parts[-1].removeprefix("posix/").removeprefix("right/")


def machine_time_zone(environ=None, localtime="/etc/localtime", named="/etc/timezone"):
    """The machine's time zone as an IANA name, or None when it can't be read.

    ``TZ`` first (a name, or a path into a zoneinfo folder), then the
    ``/etc/localtime`` link (Linux and macOS), then ``/etc/timezone``.
    """
    environ = os.environ if environ is None else environ
    candidates = []
    value = environ.get("TZ")
    if value:
        value = value.removeprefix(":")
        candidates.append(zone_from_path(value) if value.startswith("/") else value)
    try:
        link = Path(localtime)
        if link.is_symlink():
            candidates.append(zone_from_path(os.path.realpath(link)))
    except OSError:
        pass
    try:
        with open(named, encoding="utf-8") as handle:
            candidates.append(handle.readline(128).strip())
    except (OSError, UnicodeError):
        pass
    for name in candidates:
        if name and ZONE_NAME.fullmatch(name) and len(name) <= 64:
            return name
    return None


def valid_period(period, status):
    if not isinstance(period, dict):
        return False
    given = set(period)
    # The kind counts come together; the timed-out count may come without them.
    if not PERIOD_FIELDS <= given <= PERIOD_FIELDS | OPTIONAL_FIELDS or len(
        given & set(KIND_COUNTS)
    ) not in (0, len(KIND_COUNTS)):
        return False
    if not all(
        type(period[name]) is int and period[name] >= 0
        for name in given & (set(COUNTS) | {TIMED_OUT}) - {UNREPORTED}
    ):
        return False
    unreported = period.get(UNREPORTED)
    if unreported is not None and (
        type(unreported) is not int
        or not 0 <= unreported <= period["requests"] - period["requests_without_usage"]
    ):
        return False
    if NOT_PRICED in given and type(period[NOT_PRICED]) is not bool:
        return False
    if CHARGE_COMPLETE in given and type(period[CHARGE_COMPLETE]) is not bool:
        return False
    seen = period.get(CHARGE_REQUESTS)
    if seen is not None and (type(seen) is not int or not 0 <= seen <= period["requests"]):
        return False
    if CHARGE in given and (
        period[CHARGE] is not None
        and not (isinstance(period[CHARGE], str) and COST8.fullmatch(period[CHARGE]))
    ):
        return False
    if type(period.get(ESTIMATED, 0)) is not int or not (
        0 <= period.get(ESTIMATED, 0) <= period["requests_without_usage"]
    ):
        return False
    if (
        period.get("cache_write_tokens", 0) + period.get("cache_read_tokens", 0)
        > (period["input_tokens"])
    ):
        return False
    if period["requests_without_usage"] > period["requests"]:
        return False
    if period.get(TIMED_OUT, 0) > period["requests"]:
        return False
    if period.get("requests_without_kinds", 0) > period["requests"]:
        return False
    if type(period["cost_partial"]) is not bool:
        return False
    cost = period["estimated_cost"]
    if status == "estimate":
        return isinstance(cost, str) and COST.fullmatch(cost) is not None
    return cost is None and period["cost_partial"] is False


def valid_layer(item):
    keys = {"used", "tokens_saved", "cost_saved", "status", "cost_partial"}
    if not isinstance(item, dict) or not keys <= set(item) <= keys | {"misses"}:
        return False
    for name in ("used", "tokens_saved", "misses"):
        value = item.get(name)
        if value is not None and (type(value) is not int or value < 0):
            return False
    if type(item["cost_partial"]) is not bool:
        return False
    status, cost = item["status"], item["cost_saved"]
    if not isinstance(status, str) or status not in SAVINGS_STATUSES:
        return False
    # A cost goes with a priced or estimated saving, and only with one.
    if status in ("priced", "estimate"):
        return isinstance(cost, str) and COST.fullmatch(cost) is not None
    return cost is None


def valid_savings(rows):
    """The savings list: a provider kind and model, then each layer, per period."""
    if not isinstance(rows, list) or len(rows) > MAX_MODELS:
        return False
    names = {name for name, _ in SAVINGS_LAYERS}
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"provider", "model", "today", "this_month"}
            or not (row["provider"] is None or row["provider"] in PROVIDER_KINDS)
            or not isinstance(row["model"], str)
            or not 0 < len(row["model"]) <= 256
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in row["model"])
        ):
            return False
        for period in (row["today"], row["this_month"]):
            if (
                not isinstance(period, dict)
                or set(period) != names
                or not all(valid_layer(item) for item in period.values())
            ):
                return False
    return True


def checked(body):
    """The server's usage answer, or ConnectionError if it isn't one."""
    try:
        data = json.loads(body)
        if (
            not isinstance(data, dict)
            or set(data) - {"savings"}
            != {"time_zone", "today", "month", "price_list", "models"}
            or not {"time_zone", "today", "month", "price_list", "models"} <= set(data)
            or not isinstance(data["time_zone"], str)
            or not isinstance(data["today"], str)
            or not isinstance(data["month"], str)
            or not isinstance(data["models"], list)
            or len(data["models"]) > MAX_MODELS
        ):
            raise ValueError
        date.fromisoformat(data["today"])
        if not re.fullmatch(r"\d{4}-\d{2}", data["month"]):
            raise ValueError
        date.fromisoformat(data["month"] + "-01")
        listed = data["price_list"]
        if listed is not None:
            if (
                not isinstance(listed, dict)
                or set(listed) != {"date", "currency"}
                or listed["currency"] != "USD"
                or not isinstance(listed["date"], str)
            ):
                raise ValueError
            date.fromisoformat(listed["date"])
        names = []
        for row in data["models"]:
            if (
                not isinstance(row, dict)
                or set(row) != {"model", "cost_status", "today", "this_month"}
                or not isinstance(row["model"], str)
                or not 0 < len(row["model"]) <= 256
                or any(
                    c.isspace() or ord(c) < 32 or ord(c) == 127 for c in row["model"]
                )
                or row["cost_status"] not in STATUSES
                or not valid_period(row["today"], row["cost_status"])
                or not valid_period(row["this_month"], row["cost_status"])
            ):
                raise ValueError
            names.append(row["model"])
        if len(set(names)) != len(names):
            raise ValueError
        if "savings" in data and not valid_savings(data["savings"]):
            raise ValueError
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ConnectionError("The server returned invalid usage.") from None
    return data


def fetch(issuer, credential, zone):
    """Usage in ``zone``; (data, True) when the server used UTC instead."""
    if zone is not None:
        try:
            return checked(
                request(
                    issuer, ROUTE, credential, query={"tz": zone}, headers=KINDS_HEADER
                )
            ), False
        except ConnectionError as error:
            if error.status != 400:
                raise
            # This server doesn't know the machine's zone name: use UTC.
    return checked(request(issuer, ROUTE, credential, headers=KINDS_HEADER)), True


def long_date(value):
    day = date.fromisoformat(value)
    return str(day.day) + " " + MONTHS[day.month - 1] + " " + str(day.year)


def long_month(value):
    year, month = value.split("-")
    return MONTHS[int(month) - 1] + " " + year


def dollars(value):
    """$ and the estimate: cents from $1, otherwise to the millionth of a dollar."""
    amount = Decimal(value)
    if amount >= 1:
        return "$" + format(
            amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), ","
        )
    text = format(amount.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP), "f")
    whole, fraction = text.split(".")
    fraction = fraction.rstrip("0").ljust(2, "0")
    return "$" + whole + "." + fraction


ESTIMATED_NOTE = (
    "{model}: {count} requests with no usage were priced at the dearest request so far "
    "(estimated)."
)
CHARGE_NOTE = (
    "The provider's charge is the provider's own figure, where its answers carry one; "
    "Keeplane's cost is an estimate."
)


def charge_cell(period):
    """The provider's charge of a period, "—" when none was recorded, "+" when partial."""
    value = period.get(CHARGE)
    if value is None:
        return "—"
    text = dollars(value)
    return text if period.get(CHARGE_COMPLETE) else text + "+"


def partial_charge_note(model, period):
    """"k of n requests charged" for a period whose provider charge is partial, or None."""
    if period.get(CHARGE) is None or period.get(CHARGE_COMPLETE):
        return None
    return "%s: the provider's charge is a floor; %s." % (
        model,
        provider_charge.partial_text("", period.get(CHARGE_REQUESTS), period["requests"])
        .lstrip("+ ").strip("()"),
    )


def cost(status, period):
    if status == "local":
        return LOCAL_COST
    if status == "no_list_price":
        return NO_LIST_PRICE
    return dollars(period["estimated_cost"])


RECORD_USD = "cost_of_record_usd"
RECORD_BASIS = "cost_basis"
PERIOD_NAMES = (("today", "today"), ("this_month", "this month"))


def record_of(status, period):
    """The cost of record of one model's period, from the sums the server gave; or None.

    None when the period has no request (nothing was used, so there is no figure to give),
    and when the sums cannot be taken together or leave a request unpriced (a charge with
    no count of the requests that carried it, and not every request charged): nothing is
    invented to fill the gap. Requests that were sent and never answered are in
    ``requests``, so they count as requests with no charge.
    """
    try:
        requests = period["requests"]
        if not requests:
            return None
        charge = provider_charge.amount(period.get(CHARGE))
        paid = period.get(CHARGE_REQUESTS)
        if paid is None:
            paid = requests if charge is not None and period.get(CHARGE_COMPLETE) else None
        if paid is None and charge is not None:
            return None
        estimate = (provider_charge.amount(period["estimated_cost"])
                    if status == "estimate" else None)
        if estimate is None and paid != requests:
            return None
        return cost_ledger.from_totals(estimate, charge, paid, requests)
    except Exception:  # noqa: BLE001 - a value that does not fit gives no figure
        return None


def record_of_models(found):
    """The cost of record over several models: their records added, or None if any is unknown.

    Its basis is the models' basis when they share one, else partly charged.
    """
    if not found or any(f is None or f.record_usd is None for f in found):
        return None
    bases = {f.basis for f in found}
    with cost_ledger.exact():
        total = sum((f.record_usd for f in found), cost_ledger.ZERO)
        charged = sum((f.charged_usd for f in found), cost_ledger.ZERO)
    return cost_ledger.Cost(
        record_usd=total,
        basis=bases.pop() if len(bases) == 1 else cost_ledger.PARTLY,
        estimate_usd=None,
        charged_usd=charged,
        charged_requests=sum(f.charged_requests for f in found),
        requests=sum(f.requests for f in found),
        unpriced_requests=sum(f.unpriced_requests for f in found),
        unexplained_usd=None,
    )


def record_fields(found):
    """The two keys of a cost of record in ``--json``; both null for no figure."""
    if found is None or found.record_usd is None:
        return {RECORD_USD: None, RECORD_BASIS: None}
    return {RECORD_USD: format(found.record_usd, "f"), RECORD_BASIS: found.basis}


def record_line(label, found):
    """"label: Cost of record: $X (basis)", or "not known" for no figure."""
    if found is None or found.record_usd is None:
        return "%s: Cost of record: not known" % label
    return "%s: Cost of record: %s (%s)" % (
        label, dollars(found.record_usd), cost_ledger.basis_text(found))


def record_lines(data):
    """The cost of record per model and period, then over all models; [] with no models."""
    lines = []
    for key, name in PERIOD_NAMES:
        used = [row for row in data["models"] if row[key]["requests"]]
        for row in used:
            lines.append(record_line(
                "%s, %s" % (row["model"], name), record_of(row["cost_status"], row[key])))
        if used:
            lines.append(record_line("All models, %s" % name, record_of_models(
                [record_of(row["cost_status"], row[key]) for row in used])))
    return lines


NOT_RECORDED_KIND = "not recorded"
SAVING_WORDS = {
    "not_priced": "not priced",
    "not_reported": "not reported",
    "not_recorded": "not recorded",
    "not_measured": "not measured",
    "none": "none",
}
SAVINGS_HEADING = "Savings this month, by provider and model."
SAVINGS_NOTE = (
    "Costs saved are list-price estimates in US dollars. \"estimate\" counts "
    "trimmed characters at four per token; \"not priced\" means the price list has "
    "no rate; \"not reported\" means the provider or this version did not report "
    "it; \"not recorded\" means it was used before it was counted."
)


def saving_cells(item):
    """(used, tokens saved, cost saved) texts of one layer."""
    status = item["status"]
    used = "—" if item["used"] is None else format(item["used"], ",")
    if item.get("misses") is not None and item["used"] is not None:
        used += " (" + format(item["misses"], ",") + " misses)"
    tokens = "—" if item["tokens_saved"] is None else format(item["tokens_saved"], ",")
    if status in ("priced", "estimate"):
        text = dollars(item["cost_saved"])
        return used, tokens, text + (" (estimate)" if status == "estimate" else "")
    if status == "none":
        return used, tokens, "—"
    return used, tokens, SAVING_WORDS[status]


def savings_table(rows):
    """The savings section, or "" when the server sent none (an older server)."""
    if not rows:
        return ""
    cells = [("Provider", "Model", "Layer", "Used", "Tokens saved", "Cost saved")]
    for row in rows:
        first = True
        for name, label in SAVINGS_LAYERS:
            used, tokens, cost = saving_cells(row["this_month"][name])
            cells.append(
                (
                    (row["provider"] or NOT_RECORDED_KIND) if first else "",
                    row["model"] if first else "",
                    label,
                    used,
                    tokens,
                    cost,
                )
            )
            first = False
    widths = [max(len(c[i]) for c in cells) for i in range(5)]
    lines = []
    for c in cells:
        lines.append(
            "  ".join(
                [c[0].ljust(widths[0]), c[1].ljust(widths[1]), c[2].ljust(widths[2]),
                 c[3].rjust(widths[3]), c[4].rjust(widths[4]), c[5]]
            ).rstrip()
        )
    return SAVINGS_HEADING + "\n\n" + "\n".join(lines) + "\n\n" + SAVINGS_NOTE


def table(data, utc=False):
    """The usage table, its estimate label and the notes below it."""
    heading = HEADING.format(
        today=long_date(data["today"]),
        month=long_month(data["month"]),
        utc=" (UTC)" if utc else "",
    )
    if not data["models"]:
        return heading + "\n\n" + NOTHING_YET
    # "Input tokens" (all kinds) and "Output tokens" stay first and in this
    # order: the backtest reads them from this table. The three kinds follow.
    rows = [
        (
            "Model",
            "Period",
            "Input tokens",
            "Output tokens",
            "New input",
            "Cache write",
            "Cache read",
            "Estimated cost",
        )
    ]
    charged = any(
        row[name].get(CHARGE) is not None
        for row in data["models"]
        for name in ("today", "this_month")
    )
    if charged:
        rows[0] += ("Provider charge",)
    for row in data["models"]:
        for label, period, name in (
            ("Today", row["today"], row["model"]),
            ("This month", row["this_month"], ""),
        ):
            write = period.get("cache_write_tokens", 0)
            read = period.get("cache_read_tokens", 0)
            rows.append(
                (
                    name,
                    label,
                    format(period["input_tokens"], ","),
                    format(period["output_tokens"], ","),
                    format(period["input_tokens"] - write - read, ","),
                    format(write, ","),
                    format(read, ","),
                    cost(row["cost_status"], period),
                )
                + ((charge_cell(period),) if charged else ())
            )
    widths = [max(len(row[index]) for row in rows) for index in range(7)]
    lines = []
    for row in rows:
        cells = [
            row[0].ljust(widths[0]),
            row[1].ljust(widths[1]),
            row[2].rjust(widths[2]),
            row[3].rjust(widths[3]),
            row[4].rjust(widths[4]),
            row[5].rjust(widths[5]),
            row[6].rjust(widths[6]),
            row[7].ljust(max(len(r[7]) for r in rows)) if charged else row[7],
        ]
        if charged:
            cells.append(row[8])
        lines.append("  ".join(cells).rstrip())
    notes = []
    priced = [row for row in data["models"] if row["cost_status"] == "estimate"]
    if priced and data["price_list"] is not None:
        notes.append(ESTIMATE_LABEL.format(date=long_date(data["price_list"]["date"])))
    for row in data["models"]:
        missing = row["this_month"]["requests_without_usage"]
        if missing == 1:
            notes.append(NO_TOKENS_ONE.format(model=row["model"]))
        elif missing:
            notes.append(
                NO_TOKENS.format(model=row["model"], count=format(missing, ","))
            )
        stopped = row["this_month"].get(TIMED_OUT, 0)
        if stopped == 1:
            notes.append(TIMED_OUT_NOTE_ONE.format(model=row["model"]))
        elif stopped:
            notes.append(
                TIMED_OUT_NOTE.format(model=row["model"], count=format(stopped, ","))
            )
        if row["today"]["cost_partial"] or row["this_month"]["cost_partial"]:
            notes.append(PARTIAL_COST.format(model=row["model"]))
        guessed = row["this_month"].get(ESTIMATED, 0)
        if guessed:
            notes.append(ESTIMATED_NOTE.format(model=row["model"], count=format(guessed, ",")))
        month = row["this_month"]
        partial = partial_charge_note(row["model"], month)
        if partial:
            notes.append(partial)
        if month.get(CHARGE_COMPLETE) and row["cost_status"] == "estimate":
            line = provider_charge.flag(row["model"], month["estimated_cost"], month[CHARGE])
            if line:
                notes.append(line)
    if charged:
        notes.append(CHARGE_NOTE)
    text = heading + "\n\n" + "\n".join(lines)
    saved = savings_table(data.get("savings"))
    if saved:
        text += "\n\n" + saved
    if notes:
        text += "\n\n" + "\n".join(notes)
    # The cost of record is added last, after every line that was already there.
    recorded = record_lines(data)
    if recorded:
        text += "\n\n" + "\n".join(recorded)
    return text


def with_kinds(data):
    """The answer with the three kind counts in every period (none from an older
    server: all its input is new input)."""
    data = json.loads(json.dumps(data))
    # Null from a server that doesn't give savings; a list otherwise.
    data.setdefault("savings", None)
    # Every period of a newer server's answer has the fields; with no models
    # there is nothing to tell, so it counts as not reported.
    data["kinds_reported"] = bool(data["models"]) and all(
        count in row[name]
        for row in data["models"]
        for name in ("today", "this_month")
        for count in KIND_COUNTS
    )
    for row in data["models"]:
        for name in ("today", "this_month"):
            for count in KIND_COUNTS:
                row[name].setdefault(count, 0)
            row[name].setdefault(TIMED_OUT, 0)
            # Null: not recorded (an older server, or usage from before it
            # was counted), which is not the same as 0.
            row[name].setdefault(UNREPORTED, None)
            row[name].setdefault(NOT_PRICED, False)
            # An older server has none of the three: not recorded.
            row[name].setdefault(ESTIMATED, 0)
            row[name].setdefault(CHARGE, None)
            row[name].setdefault(CHARGE_COMPLETE, False)
            row[name].setdefault(CHARGE_REQUESTS, None)
            row[name].update(record_fields(record_of(row["cost_status"], row[name])))
    data["totals"] = {
        key: record_fields(record_of_models(
            [record_of(row["cost_status"], row[key])
             for row in data["models"] if row[key]["requests"]]))
        for key, _ in PERIOD_NAMES
    }
    return data


def show(profile_path, zone=None, as_json=False):
    """``keeplane usage``: the signed-in developer's own usage, as a table.

    With ``as_json`` the checked answer as JSON instead (``--json``), every
    period holding ``cache_write_tokens``, ``cache_read_tokens`` and
    ``requests_without_kinds``; ``input_tokens`` is all input. Each also has
    ``requests_cache_unreported`` (null where it was not recorded) and
    ``cache_read_not_priced`` (ADR 034 section 3). The top-level
    ``kinds_reported`` is false when the server was older and the kind counts
    are 0 only because it doesn't give them.
    """
    zone = machine_time_zone() if zone is None else zone
    with opened(profile_path) as profile:
        credential = profile.load()
        # Usage a turn or build sent and did not report (it was stopped) is reported
        # first, so what is shown includes it.
        if __package__:
            from . import usage_journal
        else:
            import usage_journal
        usage_journal.recover(profile_path, credential)
        try:
            data, utc = fetch(credential.issuer, credential.access_token, zone)
        except ConnectionError as error:
            if error.status == 404:
                raise ConnectionError(NO_USAGE_ROUTE, 404) from None
            raise
        if as_json:
            output = json.dumps(with_kinds(data), indent=2)
        else:
            output = table(data, utc=utc or zone is None)
        for secret in (credential.access_token, credential.refresh_token):
            output = output.replace(secret, "[redacted]")
        return output
