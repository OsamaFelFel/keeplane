"""Usage report caps, retention and time-zone periods (Spec 009 ST31, ADR 029).

Cases DU-U1 to DU-U7 and DU-U10 in usage-totals-cases.md.
"""

import zoneinfo
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

import pytest
from usage import totals

UTC = dt_timezone.utc


def report(**changes):
    body = {
        "input_tokens": 100,
        "output_tokens": 20,
        "requests": 2,
        "requests_without_usage": 0,
    }
    body.update(changes)
    return body


def test_du_u1_a_valid_report_keeps_its_counts():
    # An older CLI's report has no cache counts: all its input is new input.
    assert totals.capped(report(prompt="ignored")) == {
        "input_tokens": 100,
        "cache_write_tokens": 0,
        "cache_read_tokens": 0,
        "requests_without_kinds": 0,
        "output_tokens": 20,
        "requests": 2,
        "requests_without_usage": 0,
        "timed_out_turns": 0,
        # ADR 034: an older CLI doesn't count them, so it is not recorded.
        "requests_cache_unreported": None,
        # Task 015-08: savings counters an older CLI doesn't send are not recorded.
        "provider_kind": None,
        "trim_mode": None,
        **dict.fromkeys(totals.SAVINGS_COUNTS),
        # ADR 035 section 9: an older CLI sends no charge and no estimate.
        "provider_charge_usd": None,
        "provider_charge_requests": None,
        "requests_estimated": 0,
    }
    # Task 013-22: a report may mark a turn that timed out.
    assert totals.capped(report(timed_out_turns=1))["timed_out_turns"] == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"timed_out_turns": 2},
        {"timed_out_turns": True},
        {"input_tokens": -1},
        {"output_tokens": 2.0},
        {"requests": "2"},
        {"requests": False},
        {"requests": 0},
        {"requests_without_usage": None},
    ],
)
def test_du_u2_counts_must_be_whole_numbers_and_a_request_is_needed(changes):
    with pytest.raises(totals.UsageError):
        totals.capped(report(**changes))


def test_du_u3_numbers_are_lowered_to_the_caps():
    capped = totals.capped(
        report(requests=10**9, requests_without_usage=10**9, input_tokens=10**18)
    )
    assert capped["requests"] == capped["requests_without_usage"] == totals.MAX_REQUESTS
    # Requests that reported no tokens can't carry any.
    assert capped["input_tokens"] == 0
    capped = totals.capped(
        report(requests=3, requests_without_usage=1, output_tokens=10**18)
    )
    assert capped["output_tokens"] == 2 * totals.MAX_TOKENS_PER_REQUEST
    assert (
        totals.capped(report(requests_without_usage=9))["requests_without_usage"] == 2
    )


@pytest.mark.parametrize(
    "now, cutoff",
    [
        (datetime(2026, 11, 9, 15, tzinfo=UTC), datetime(2026, 9, 30, 10, tzinfo=UTC)),
        # Just after a UTC month change, New York is still in November, so all
        # of October is its previous month and is kept.
        (datetime(2026, 12, 1, 3, tzinfo=UTC), datetime(2026, 9, 30, 10, tzinfo=UTC)),
        # UTC-12 is still in November until 1 December 12:00 UTC.
        (
            datetime(2026, 12, 1, 11, 59, tzinfo=UTC),
            datetime(2026, 9, 30, 10, tzinfo=UTC),
        ),
        (datetime(2026, 12, 1, 12, tzinfo=UTC), datetime(2026, 10, 31, 10, tzinfo=UTC)),
        (datetime(2026, 1, 1, 0, tzinfo=UTC), datetime(2025, 10, 31, 10, tzinfo=UTC)),
        (datetime(2026, 1, 1, 12, tzinfo=UTC), datetime(2025, 11, 30, 10, tzinfo=UTC)),
        (datetime(2026, 3, 31, 23, tzinfo=UTC), datetime(2026, 1, 31, 10, tzinfo=UTC)),
    ],
)
def test_du_u4_retention_keeps_this_and_the_previous_month_in_every_zone(now, cutoff):
    assert totals.retention_cutoff(now) == cutoff
    assert totals.current_hour(now.replace(minute=59, second=7)) == now.replace(
        minute=0
    )


@pytest.mark.parametrize("month", [1, 9])
def test_du_u10_the_month_before_stays_until_utc_12_on_the_1st(month):
    first = datetime(2027, month, 1, tzinfo=UTC)
    before_noon = totals.retention_cutoff(first.replace(hour=11, minute=59))
    after_noon = totals.retention_cutoff(first.replace(hour=12, minute=1))
    assert not first - timedelta(days=40) < before_noon
    assert first - timedelta(days=40) < after_noon
    assert first - timedelta(days=75) < min(before_noon, after_noon)


@pytest.mark.parametrize(
    "zone, now, today, day_start, month_start",
    [
        (
            "UTC",
            datetime(2026, 11, 9, 15, 20, tzinfo=UTC),
            "2026-11-09",
            datetime(2026, 11, 9, tzinfo=UTC),
            datetime(2026, 11, 1, tzinfo=UTC),
        ),
        (
            "Pacific/Kiritimati",
            datetime(2026, 10, 31, 10, 30, tzinfo=UTC),
            "2026-11-01",
            datetime(2026, 10, 31, 10, tzinfo=UTC),
            datetime(2026, 10, 31, 10, tzinfo=UTC),
        ),
        # Half-hour offset: local midnight is 18:30 UTC, equally near 18:00 and
        # 19:00; the earlier hour is used.
        (
            "Asia/Kolkata",
            datetime(2026, 11, 9, 20, tzinfo=UTC),
            "2026-11-10",
            datetime(2026, 11, 9, 18, tzinfo=UTC),
            datetime(2026, 10, 31, 18, tzinfo=UTC),
        ),
        # UTC+5:45: local midnight is 18:15 UTC, nearest 18:00.
        (
            "Asia/Kathmandu",
            datetime(2026, 11, 9, 20, tzinfo=UTC),
            "2026-11-10",
            datetime(2026, 11, 9, 18, tzinfo=UTC),
            datetime(2026, 10, 31, 18, tzinfo=UTC),
        ),
        # UTC+13:45 in summer: local midnight is 10:15 UTC, nearest 10:00.
        (
            "Pacific/Chatham",
            datetime(2026, 11, 9, 20, tzinfo=UTC),
            "2026-11-10",
            datetime(2026, 11, 9, 10, tzinfo=UTC),
            datetime(2026, 10, 31, 10, tzinfo=UTC),
        ),
        # Newfoundland: UTC-3:30, so midnight is 03:30 UTC and the day starts at
        # 03:00. 1 November began in summer time (UTC-2:30): 02:30, so 02:00.
        (
            "America/St_Johns",
            datetime(2026, 11, 9, 20, tzinfo=UTC),
            "2026-11-09",
            datetime(2026, 11, 9, 3, tzinfo=UTC),
            datetime(2026, 11, 1, 2, tzinfo=UTC),
        ),
        # The day summer time ends in Europe is 25 hours long.
        (
            "Europe/Berlin",
            datetime(2026, 10, 25, 22, 30, tzinfo=UTC),
            "2026-10-25",
            datetime(2026, 10, 24, 22, tzinfo=UTC),
            datetime(2026, 9, 30, 22, tzinfo=UTC),
        ),
    ],
)
def test_du_u5_days_and_months_follow_the_developers_zone(
    zone, now, today, day_start, month_start
):
    local, day, month = totals.periods(zoneinfo.ZoneInfo(zone), now)
    assert (local.date().isoformat(), day, month) == (today, day_start, month_start)


@pytest.mark.parametrize(
    "name",
    [
        "Mars/Olympus",
        "../etc/passwd",
        "/etc/localtime",
        "Europe//Berlin",
        "x" * 65,
        "",
        3,
    ],
)
def test_du_u6_only_known_zone_names_are_accepted(name):
    assert totals.time_zone(None).key == "UTC"
    assert totals.time_zone("America/Argentina/Buenos_Aires").key.endswith("Aires")
    with pytest.raises(totals.UsageError):
        totals.time_zone(name)


def test_du_u7_cache_counts_are_parts_of_the_input():
    kept = totals.capped(
        report(cache_write_tokens=30, cache_read_tokens=50, requests_without_kinds=1)
    )
    assert (kept["input_tokens"], kept["cache_write_tokens"]) == (100, 30)
    assert (kept["cache_read_tokens"], kept["requests_without_kinds"]) == (50, 1)
    # Parts larger than the whole are refused.
    for changes in (
        {"cache_write_tokens": 90, "cache_read_tokens": 11},
        {"cache_read_tokens": 101},
    ):
        with pytest.raises(totals.UsageError):
            totals.capped(report(**changes))
    for bad in (-1, 1.5, "7", None, True):
        with pytest.raises(totals.UsageError):
            totals.capped(report(cache_read_tokens=bad))
        with pytest.raises(totals.UsageError):
            totals.capped(report(requests_without_kinds=bad))
    # Capped like input: no more than the requests that reported tokens.
    capped = totals.capped(
        report(requests=2, requests_without_usage=1, requests_without_kinds=9)
    )
    assert capped["requests_without_kinds"] == 1


def test_du_u8_cache_unreported_is_not_recorded_unless_sent_and_is_capped():
    assert totals.capped(report())["requests_cache_unreported"] is None
    kept = totals.capped(report(requests_cache_unreported=0))
    assert kept["requests_cache_unreported"] == 0
    # Capped like requests_without_kinds: no more than the requests with usage.
    capped = totals.capped(
        report(requests=2, requests_without_usage=1, requests_cache_unreported=9)
    )
    assert capped["requests_cache_unreported"] == 1
    for bad in (-1, 1.5, "7", True):
        with pytest.raises(totals.UsageError):
            totals.capped(report(requests_cache_unreported=bad))


def test_savings_counts_are_optional_whole_numbers_and_the_kind_is_known():
    kept = totals.capped(report(trimmed_chars=400, recalls=0, provider_kind="openai"))
    assert (kept["trimmed_chars"], kept["recalls"]) == (400, 0)
    assert kept["tool_cache_hits"] is None and kept["provider_kind"] == "openai"
    # A kind Keeplane doesn't know counts as "other", not as an error.
    assert totals.capped(report(provider_kind="mystery"))["provider_kind"] == "other"
    for bad in (-1, 1.5, "2", True):
        with pytest.raises(totals.UsageError):
            totals.capped(report(stored_answer_hits=bad))
    assert totals.capped(report(recalls=10**15))["recalls"] == totals.MAX_SAVINGS_COUNT


def test_the_trim_mode_is_cache_or_trim_and_otherwise_not_recorded():
    assert totals.capped(report())["trim_mode"] is None
    assert totals.capped(report(trim_mode="cache"))["trim_mode"] == "cache"
    assert totals.capped(report(trim_mode="trim"))["trim_mode"] == "trim"
    assert totals.capped(report(trim_mode="mystery"))["trim_mode"] is None


def test_a_report_with_no_requests_needs_stored_answers():
    assert (
        totals.capped(
            report(requests=0, input_tokens=0, output_tokens=0, stored_answer_hits=2)
        )["requests"]
        == 0
    )
    for hits in (0, True, None, -1):
        with pytest.raises(totals.UsageError):
            totals.capped(report(requests=0, stored_answer_hits=hits))
    with pytest.raises(totals.UsageError):
        totals.capped(report(requests=0))


@pytest.mark.parametrize(
    "changes",
    [
        {"provider_charge_usd": "x", "provider_charge_requests": 1},
        {"provider_charge_usd": -1, "provider_charge_requests": 1},
        {"provider_charge_usd": True, "provider_charge_requests": 1},
        {"provider_charge_usd": "1.5"},  # a charge needs the count of requests
        {"provider_charge_usd": "1.5", "provider_charge_requests": 0},
        {"requests_estimated": -1},
        {"requests_estimated": 1.5},
    ],
)
def test_du_u9_a_bad_provider_charge_or_estimate_is_refused(changes):
    with pytest.raises(totals.UsageError):
        totals.capped(report(**changes))


def test_du_u9_a_provider_charge_is_kept_exactly_and_capped():
    from decimal import Decimal

    kept = totals.capped(report(provider_charge_usd="0.1234567891", provider_charge_requests=5))
    # More requests than had usage are lowered; the dollars keep eight places.
    assert kept["provider_charge_requests"] == 2
    assert kept["provider_charge_usd"] == Decimal("0.12345679")
    huge = totals.capped(report(provider_charge_usd="9" * 20, provider_charge_requests=1))
    assert huge["provider_charge_usd"] == totals.MAX_CHARGE
    # A request priced as an estimate counts in the token cap and never above the
    # requests that had no usage.
    kept = totals.capped(
        report(requests=2, requests_without_usage=2, input_tokens=5, requests_estimated=9)
    )
    assert kept["requests_estimated"] == 2 and kept["input_tokens"] == 5
