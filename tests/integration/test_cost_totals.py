"""The estimate against the provider's report and answers, over HTTP on the test database.

Spec 020 stories A1, A2 and A4, task 020-05 (the totals half). Cases CT-01 to CT-32 in
unit/cost-totals-cases.md. Usage rows, models and report days are written directly; the
route is read as an admin. No provider is contacted.
"""

import json
import re
from datetime import date, datetime
from datetime import timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from common import api
from django.db import connection as database
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from model_registry.models import ModelApproval, ProviderConnection
from usage import cost_totals, costs, report_views
from usage.models import ProviderReportDay, UsageTotal

from tests.integration.test_developer_usage import (  # noqa: F401
    NOW as USAGE_NOW,
)
from tests.integration.test_developer_usage import get as read_usage
from tests.integration.test_developer_usage import post as post_usage
from tests.integration.test_developer_usage import report as usage_report
from tests.integration.test_developer_usage import usage  # noqa: F401

UTC = dt_timezone.utc
NOW = datetime(2026, 12, 21, 15, 20, tzinfo=UTC)
ROUTE = "/api/cost"
LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)


def at(day, hour=10):
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


def make_admin_client(stores, monkeypatch):
    monkeypatch.setattr(api, "IDENTITY", stores.identity)
    stores.identity.create_user(
        {"username": "plain-dev", "role": "developer", "password": "plain-dev-password-1"}
    )
    clients = {"signed_out": Client()}
    for name, user, password in (
        ("admin", "first-admin", "first-test-password-123"),
        ("developer", "plain-dev", "plain-dev-password-1"),
    ):
        client = Client()
        client.cookies["keeplane_session"] = stores.identity.login(user, password)
        clients[name] = client
    return clients


@pytest.fixture
def site(domain_services, monkeypatch):
    stores = domain_services
    clients = make_admin_client(stores, monkeypatch)
    monkeypatch.setattr(cost_totals, "timezone", SimpleNamespace(now=lambda: NOW))
    people = {}

    def person(name):
        if name not in people:
            people[name] = stores.identity.create_user(
                {"username": name, "role": "developer", "password": name + "-password-12"}
            )["id"]
        return people[name]

    with override_settings(ALLOWED_HOSTS=["testserver"]):
        yield SimpleNamespace(stores=stores, person=person, people=people, **clients)


def connection(name="OpenRouter"):
    return ProviderConnection.objects.create(
        name=name, kind="openai_compatible", base_url="https://openrouter.test/api/v1"
    )


def model(conn, name, provider_model, rate_input="1", rate_output="2", **extra):
    """A model priced at its own rates: $1 per million input tokens, $2 output."""
    rates = {}
    if rate_input is not None:
        rates = {"rate_input": Decimal(rate_input), "rate_output": Decimal(rate_output)}
    return ModelApproval.objects.create(
        model_id=name,
        key_choice="shared",
        approved_classes=[],
        gateway_fingerprint="x",
        origin="cloud",
        provider="openai_compatible",
        provider_model=provider_model,
        origin_recorded_at=extra.pop("recorded", LONG_AGO),
        origin_hour_priced=True,
        connection=conn,
        **rates,
        **extra,
    )


def used(site, who, name, day, input_tokens=0, output_tokens=0, requests=1, hour=10, **extra):
    return UsageTotal.objects.create(
        user_id=site.person(who),
        model_id=name,
        hour=at(day, hour),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        requests=requests,
        **extra,
    )


def reported(conn, day, name, usd, final=True, requests=None):
    return ProviderReportDay.objects.create(
        connection=conn,
        day=day,
        model=name,
        usd=Decimal(usd),
        requests=requests,
        final=final,
        received_at=datetime(2026, 12, 20, 8, tzinfo=UTC),
    )


def read(site, period="this_month", client=None):
    answer = (client or site.admin).get(ROUTE, {"period": period})
    assert answer.status_code == 200, answer.content
    return answer.json()


def only_row(site, period="this_month"):
    body = read(site, period)
    assert len(body["rows"]) == 1, body
    return body["rows"][0]


D10, D11, D12 = date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 12)


# CT-01 A day the report covers: confirmed is the provider's figure.
def test_ct_01_a_day_the_report_covers(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000, requests=4)
    reported(conn, D10, "vendor/m1", "1.02")
    row = only_row(site)
    assert row["connection"] == {"id": str(conn.pk), "name": "OpenRouter"}
    assert (row["provider_model"], row["models"]) == ("vendor/m1", ["mine"])
    assert row["estimate_usd"] == "1.00000000"
    assert row["confirmed_usd"] == "1.02000000"
    assert (row["confirmed_requests"], row["requests"]) == (4, 4)
    assert row["estimate_of_confirmed_usd"] == "1.00000000"
    assert row["difference_usd"] == "0.02000000"
    assert row["differs"] is False
    assert row["status"] == "confirmed_by_report"
    assert row["confirmed_by"] == ["provider_report"]
    assert row["report_received_at"] == "2026-12-20"


# CT-02 A day the report does not cover stays an estimate.
def test_ct_02_a_day_the_report_does_not_cover(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000)
    used(site, "ann", "mine", D11, input_tokens=2_000_000)
    reported(conn, D10, "vendor/m1", "1")
    row = only_row(site)
    # The estimate covers both days; Confirmed only the covered one (A1).
    assert row["estimate_usd"] == "3.00000000"
    assert row["confirmed_usd"] == "1.00000000"
    assert (row["confirmed_requests"], row["requests"]) == (1, 2)
    assert row["estimate_of_confirmed_usd"] == "1.00000000"
    assert row["status"] == "partly_confirmed"


# CT-03 A report day the provider marks not final stays an estimate.
def test_ct_03_a_day_that_is_not_final(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000)
    reported(conn, D10, "vendor/m1", "5", final=False)
    row = only_row(site)
    assert row["confirmed_usd"] is None and row["confirmed_requests"] == 0
    assert row["difference_usd"] is None and row["differs"] is False
    assert (row["status"], row["confirmed_by"]) == ("estimate_only", [])
    assert row["report_received_at"] is None


# CT-04 The two differ: both edges of one cent and of 5%.
@pytest.mark.parametrize(
    ("tokens", "usd", "differs"),
    [
        (100_000, "0.11", False),  # exactly a cent (and 10%)
        (100_000, "0.1101", True),  # more than a cent and more than 5%
        (100_000, "0.09", False),  # exactly a cent below
        (100_000, "0.0899", True),
        (10_000_000, "10.50", False),  # exactly 5%
        (10_000_000, "10.5001", True),
        (10_000_000, "9.50", False),  # exactly 5% below
        (10_000_000, "9.4999", True),
        (1_000_000, "1.01", False),  # a cent, which is under 5%
        (1_000_000, "1.0600", True),
    ],
)
def test_ct_04_the_two_differ(site, tokens, usd, differs):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=tokens)
    reported(conn, D10, "vendor/m1", usd)
    row = only_row(site)
    assert row["differs"] is differs
    assert row["status"] == ("differs" if differs else "confirmed_by_report")


def test_ct_04_with_an_estimate_of_zero_a_cent_is_enough(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=0)
    reported(conn, D10, "vendor/m1", "0.01")
    assert only_row(site)["differs"] is False
    ProviderReportDay.objects.update(usd=Decimal("0.0101"))
    row = only_row(site)
    assert row["differs"] is True and row["difference_usd"] == "0.01010000"


# CT-05 A report confirms totals, not people: a developer's own answer does not change.
def test_ct_05_a_report_changes_no_developer_answer(usage, monkeypatch):  # noqa: F811
    stores = usage.stores
    clients = make_admin_client(stores, monkeypatch)
    monkeypatch.setattr(report_views, "AUDIT", stores.audit)
    monkeypatch.setattr(cost_totals, "timezone", SimpleNamespace(now=lambda: USAGE_NOW))
    conn = connection()
    ModelApproval.objects.filter(pk="coder").update(
        connection=conn,
        key_choice="shared",
        origin="cloud",
        provider="openai_compatible",
        provider_model="vendor/coder",
        origin_recorded_at=LONG_AGO,
        origin_hour_priced=True,
        rate_input=Decimal(1),
        rate_output=Decimal(2),
    )
    assert post_usage(usage, usage_report()).status_code == 204
    before = [
        read_usage(usage, kinds=True, timeouts=True, cache_reports=True).content,
        read_usage(usage, token=usage.other.token).content,
    ]
    day = USAGE_NOW.date().isoformat()
    text = f"day,model,cost_usd,requests\n{day},vendor/coder,7.5,3\n"
    sent = clients["admin"].post(
        "/api/cost/reports",
        data=json.dumps({"connection": str(conn.pk), "text": text}),
        content_type="application/json",
        HTTP_X_KEEPLANE_ACTION="1",
    )
    assert sent.status_code == 200, sent.content
    after = [
        read_usage(usage, kinds=True, timeouts=True, cache_reports=True).content,
        read_usage(usage, token=usage.other.token).content,
    ]
    assert after == before
    answer = clients["admin"].get(ROUTE, {"period": "today"}).json()
    assert answer["rows"][0]["confirmed_usd"] == "7.50000000"


# CT-06 A1: one figure is never made from the two.
def test_ct_06_one_figure_is_never_made_from_the_two(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000, requests=2)  # report day
    used(
        site, "ann", "mine", D11, input_tokens=1_000_000, requests=2,
        provider_charge_usd=Decimal("1.5"), provider_charge_requests=2,
    )
    used(site, "ann", "mine", D12, input_tokens=4_000_000, requests=3)  # nothing confirms
    reported(conn, D10, "vendor/m1", "1.1")
    row = only_row(site)
    assert row["estimate_usd"] == "6.00000000"
    assert row["confirmed_usd"] == "2.60000000"
    assert (row["confirmed_requests"], row["requests"]) == (4, 7)
    assert row["estimate_of_confirmed_usd"] == "2.00000000"
    assert row["difference_usd"] == "0.60000000" and row["differs"] is True
    assert row["confirmed_by"] == ["provider_answer", "provider_report"]


# CT-07 A2: some requests have no charge.
def test_ct_07_some_requests_have_no_charge(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    # A row whose requests all carried a charge, and one whose requests only partly did.
    used(
        site, "ann", "mine", D10, input_tokens=1_000_000, requests=2,
        provider_charge_usd=Decimal("1.0"), provider_charge_requests=2,
    )
    used(
        site, "bob", "mine", D10, input_tokens=1_000_000, requests=3,
        provider_charge_usd=Decimal("0.7"), provider_charge_requests=1,
    )
    row = only_row(site)
    assert row["estimate_usd"] == "2.00000000"
    assert row["confirmed_usd"] == "1.70000000"
    assert (row["confirmed_requests"], row["requests"]) == (3, 5)
    # The partly confirmed row stays out of the difference, on both sides.
    assert row["estimate_of_confirmed_usd"] == "1.00000000"
    assert row["difference_usd"] == "0.00000000" and row["differs"] is False
    assert (row["status"], row["confirmed_by"]) == ("partly_confirmed", ["provider_answer"])


def test_ct_07_every_request_confirmed_by_answers(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(
        site, "ann", "mine", D10, input_tokens=1_000_000, requests=2,
        provider_charge_usd=Decimal("1.0"), provider_charge_requests=2,
    )
    row = only_row(site)
    assert row["status"] == "confirmed_by_answers"
    assert row["confirmed_by"] == ["provider_answer"] and row["report_received_at"] is None


def test_ct_07_a_row_only_partly_charged_alone_is_left_out_of_the_difference(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(
        site, "ann", "mine", D10, input_tokens=1_000_000, requests=3,
        provider_charge_usd=Decimal("9"), provider_charge_requests=1,
    )
    row = only_row(site)
    assert row["confirmed_usd"] == "9.00000000" and row["confirmed_requests"] == 1
    assert row["estimate_of_confirmed_usd"] is None and row["difference_usd"] is None
    assert (row["differs"], row["status"]) == (False, "partly_confirmed")


# CT-08 A report wins over answers for its day.
def test_ct_08_a_report_day_wins_over_answers(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(
        site, "ann", "mine", D10, input_tokens=1_000_000, requests=2,
        provider_charge_usd=Decimal("1"), provider_charge_requests=2,
    )
    reported(conn, D10, "vendor/m1", "1.03")
    row = only_row(site)
    assert row["confirmed_usd"] == "1.03000000" and row["confirmed_by"] == ["provider_report"]
    assert row["status"] == "confirmed_by_report"


# CT-09 Two Keeplane models on one provider model of one connection are one row.
def test_ct_09_two_models_on_one_provider_model(site):
    conn = connection()
    model(conn, "alpha", "vendor/m1")
    model(conn, "beta", "vendor/m1", rate_input="2", rate_output="2")
    used(site, "ann", "alpha", D10, input_tokens=1_000_000)
    used(site, "bob", "beta", D10, input_tokens=1_000_000)
    reported(conn, D10, "vendor/m1", "3")
    row = only_row(site)
    assert row["models"] == ["alpha", "beta"] and row["requests"] == 2
    assert row["estimate_usd"] == "3.00000000"
    assert row["status"] == "confirmed_by_report" and row["difference_usd"] == "0.00000000"


def test_ct_09_one_provider_model_on_two_connections_is_two_rows(site):
    one, two = connection("A"), connection("B")
    model(one, "alpha", "vendor/m1")
    model(two, "beta", "vendor/m1")
    used(site, "ann", "alpha", D10, input_tokens=1_000_000)
    used(site, "ann", "beta", D10, input_tokens=1_000_000)
    reported(one, D10, "vendor/m1", "1")
    rows = read(site)["rows"]
    assert [(r["connection"]["name"], r["status"]) for r in rows] == [
        ("A", "confirmed_by_report"),
        ("B", "estimate_only"),
    ]


# CT-10 A report row that matches no model of the connection is never dropped.
def test_ct_10_an_unmatched_report_row(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000)
    reported(conn, D10, "vendor/other", "2.5")
    rows = read(site)["rows"]
    assert [r["provider_model"] for r in rows] == ["vendor/m1", "vendor/other"]
    other = rows[1]
    assert other["models"] == [] and other["requests"] == 0
    assert other["estimate_usd"] == "0.00000000" and other["confirmed_usd"] == "2.50000000"
    assert (other["differs"], other["status"]) == (True, "differs")
    assert rows[0]["status"] == "estimate_only"


def test_ct_10_a_small_unmatched_row_is_confirmed_by_the_report(site):
    conn = connection()
    reported(conn, D10, "vendor/other", "0.01")
    row = only_row(site)
    assert (row["differs"], row["status"]) == (False, "confirmed_by_report")


# CT-11 A model with no price has no estimate, and its confirmation shows.
def test_ct_11_a_model_with_no_price(site):
    conn = connection()
    model(conn, "mine", "vendor/unlisted", rate_input=None)
    used(
        site, "ann", "mine", D10, input_tokens=1_000_000, requests=2,
        provider_charge_usd=Decimal("1.5"), provider_charge_requests=2,
    )
    row = only_row(site)
    assert row["no_price"] is True and row["estimate_usd"] is None
    assert row["confirmed_usd"] == "1.50000000"
    assert row["difference_usd"] is None and row["differs"] is False
    assert row["status"] == "confirmed_by_answers"


# CT-12 A partial estimate: hours before the model's origin was recorded are left out.
def test_ct_12_a_partial_estimate(site):
    conn = connection()
    model(conn, "mine", "vendor/m1", recorded=datetime(2026, 12, 11, 0, 30, tzinfo=UTC))
    used(site, "ann", "mine", D10, input_tokens=1_000_000)
    used(site, "ann", "mine", D11, input_tokens=2_000_000)
    reported(conn, D10, "vendor/m1", "50")
    row = only_row(site)
    assert row["estimate_partial"] is True and row["estimate_usd"] == "2.00000000"
    # The report's day holds unpriced usage: it is confirmed but not compared.
    assert row["confirmed_usd"] == "50.00000000" and row["difference_usd"] is None
    assert row["differs"] is False


# CT-13 Periods at the UTC month edges.
def test_ct_13_periods_at_the_month_edges(site, monkeypatch):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    edge = date(2026, 11, 30)
    used(site, "ann", "mine", edge, input_tokens=1_000_000, hour=23)
    used(site, "ann", "mine", date(2026, 12, 1), input_tokens=2_000_000, hour=0)
    reported(conn, edge, "vendor/m1", "1")
    reported(conn, date(2026, 12, 1), "vendor/m1", "2")
    december = read(site, "this_month")
    assert december["period"] == {"first": "2026-12-01", "last": "2026-12-31"}
    assert december["rows"][0]["estimate_usd"] == "2.00000000"
    assert december["rows"][0]["confirmed_usd"] == "2.00000000"
    november = read(site, "last_month")
    assert november["period"] == {"first": "2026-11-01", "last": "2026-11-30"}
    assert november["rows"][0]["estimate_usd"] == "1.00000000"
    assert november["rows"][0]["confirmed_usd"] == "1.00000000"
    monkeypatch.setattr(
        cost_totals, "timezone", SimpleNamespace(now=lambda: datetime(2027, 1, 1, 0, 0, tzinfo=UTC))
    )
    january = read(site, "last_month")
    assert january["period"] == {"first": "2026-12-01", "last": "2026-12-31"}
    today = read(site, "today")
    assert today["period"] == {"first": "2027-01-01", "last": "2027-01-01"} and today["rows"] == []


# CT-14 An empty installation.
def test_ct_14_an_empty_installation(site):
    body = read(site)
    assert body["rows"] == [] and body["connections"] == []
    assert body["period"]["first"] == "2026-12-01"


# CT-15 Who may read.
def test_ct_15_only_an_admin_reads(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000)
    for client, status in ((site.signed_out, 401), (site.developer, 403)):
        answer = client.get(ROUTE, {"period": "today"})
        assert answer.status_code == status
        assert set(answer.json()) == {"error"}
    assert site.admin.post(ROUTE).status_code in (403, 405)


def test_ct_15_a_bad_period_is_refused(site):
    for query in ({"period": "year"}, {"period": "today", "user": "1"}):
        assert site.admin.get(ROUTE, query).status_code == 400
    assert site.admin.get(ROUTE).status_code == 200


# CT-16 Equality: the server-wide estimate is add_estimates' figure for one developer.
def test_ct_16_the_estimate_equals_the_developers_own(site):
    conn = connection()
    model(conn, "mine", "vendor/m1", rate_input="3.3333", rate_output="7.7777", rate_cache_read="0.3333")
    for day, tokens in ((D10, (1_234_567, 76_543, 100_000, 222_222)), (D11, (999_999, 1, 0, 3))):
        used(
            site, "ann", "mine", day, input_tokens=tokens[0], output_tokens=tokens[1],
            cache_read_tokens=tokens[2], cache_write_tokens=tokens[3], requests=5,
        )
    month = {
        "models": [
            {
                "model": "mine",
                "this_month": {
                    "input_tokens": 1_234_567 + 999_999,
                    "output_tokens": 76_544,
                    "cache_read_tokens": 100_000,
                    "cache_write_tokens": 222_225,
                },
                "today": {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_read_tokens": 0,
                    "cache_write_tokens": 0,
                },
            }
        ]
    }
    first = datetime(2026, 12, 1, tzinfo=UTC)
    costs.add_estimates(site.person("ann"), month, at(date(2026, 12, 21), 0), first)
    own = month["models"][0]["this_month"]["estimated_cost"]
    assert own != "0"
    assert only_row(site)["estimate_usd"] == format(Decimal(own).quantize(Decimal("1e-8")), "f")


def test_ct_16_many_developers_add_up(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    for who in ("ann", "bob", "cyd"):
        used(site, who, "mine", D10, input_tokens=1_000_000)
    assert only_row(site)["estimate_usd"] == "3.00000000"


# CT-17 The number of queries does not depend on the number of developers.
def test_ct_17_one_grouped_query_for_all_developers(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "dev0", "mine", D10, input_tokens=1)
    reported(conn, D10, "vendor/m1", "1")

    def queries():
        with CaptureQueriesContext(database) as seen:
            assert site.admin.get(ROUTE, {"period": "this_month"}).status_code == 200
        return len(seen)

    few = queries()
    for number in range(1, 15):
        used(site, f"dev{number}", "mine", D10, input_tokens=1)
        used(site, f"dev{number}", "mine", D11, input_tokens=1)
    assert queries() == few


# CT-18 No developer leaves the answer.
def test_ct_18_nothing_names_a_developer(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(
        site, "sentinel-ann", "mine", D10, input_tokens=1_000_000, requests=1,
        provider_charge_usd=Decimal("1"), provider_charge_requests=1,
    )
    used(site, "sentinel-bob", "mine", D11, input_tokens=5)
    reported(conn, D12, "vendor/m1", "2")
    body = read(site)
    text = json.dumps(body)
    assert "sentinel" not in text
    from accounts.models import User

    for user in User.objects.all():
        for value in (user.username, getattr(user, "email", "")):
            assert not value or value not in text
    ids = {str(user.pk) for user in User.objects.all()}
    assert not ids & set(walk_strings(body))
    assert not [k for k in walk_keys(body) if "user" in k or "developer" in k or "email" in k]


def walk_strings(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from walk_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_strings(item)
    elif isinstance(value, str):
        yield value


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


# CT-19 A model with no connection is not on this screen.
def test_ct_19_a_model_with_no_connection_is_left_out(site):
    ModelApproval.objects.create(
        model_id="local-one", key_choice="none", approved_classes=[], gateway_fingerprint="x"
    )
    used(site, "ann", "local-one", D10, input_tokens=1_000_000)
    assert read(site)["rows"] == []


# CT-20 Money is a decimal string, never a float.
def test_ct_20_money_is_text(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000)
    reported(conn, D10, "vendor/m1", "1.2")
    row = only_row(site)
    for name in ("estimate_usd", "confirmed_usd", "estimate_of_confirmed_usd", "difference_usd"):
        assert isinstance(row[name], str) and re.fullmatch(r"-?[0-9]+\.[0-9]{8}", row[name])


# CT-21 The connections list says what confirms each one.
def test_ct_21_what_confirms_each_connection(site):
    answered, uploaded, none = connection("A answers"), connection("B uploads"), connection("C none")
    model(answered, "m-a", "vendor/m1")
    model(uploaded, "m-b", "vendor/m1")
    used(
        site, "ann", "m-a", D10, input_tokens=1, requests=1,
        provider_charge_usd=Decimal("0.1"), provider_charge_requests=1,
    )
    used(site, "ann", "m-b", D10, input_tokens=1)
    reported(uploaded, D10, "vendor/m1", "1")
    reported(uploaded, D12, "vendor/m1", "1")
    items = {c["name"]: c for c in read(site)["connections"]}
    assert items["A answers"]["confirmed_by"] == "answers" and items["A answers"]["covers"] is None
    assert items["B uploads"]["confirmed_by"] == "uploaded_reports"
    assert items["B uploads"]["covers"] == {"first": "2026-12-10", "last": "2026-12-12"}
    assert items["B uploads"]["received_at"].startswith("2026-12-20")
    assert items["C none"] == {
        "id": str(none.pk),
        "name": "C none",
        "kind": "openai_compatible",
        "confirmed_by": "none",
        "covers": None,
        "received_at": None,
    }


# CT-22 The answer says which price list it rests on; past days use today's list.
def test_ct_22_the_price_list_date(site, monkeypatch):
    from model_registry import prices

    listed = prices.shipped()
    assert read(site)["price_list_date"] == listed.date.isoformat()
    monkeypatch.setattr(costs, "price_list", lambda: None)
    assert read(site)["price_list_date"] is None


# CT-23 Nothing is written and no provider is reached.
def test_ct_23_reading_writes_nothing(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1)
    reported(conn, D10, "vendor/m1", "1")
    before = (UsageTotal.objects.count(), ProviderReportDay.objects.count())
    with CaptureQueriesContext(database) as seen:
        read(site)
    assert all(q["sql"].lstrip().upper().startswith("SELECT") for q in seen)
    assert before == (UsageTotal.objects.count(), ProviderReportDay.objects.count())


# CT-24 A report day outside the period is not in it.
def test_ct_24_report_days_outside_the_period(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000)
    reported(conn, date(2026, 11, 10), "vendor/m1", "9")
    row = only_row(site)
    assert row["status"] == "estimate_only" and row["confirmed_usd"] is None


# CT-25 A known model with a report and no usage is listed in its row (not an unmatched row).
def test_ct_25_a_model_with_a_report_and_no_usage(site):
    conn = connection()
    model(conn, "idle", "vendor/idle")
    model(conn, "other", "vendor/other")
    used(site, "ann", "other", D10, input_tokens=1)
    reported(conn, D10, "vendor/idle", "2")
    rows = {r["provider_model"]: r for r in read(site)["rows"]}
    assert rows["vendor/idle"]["models"] == ["idle"]
    assert rows["vendor/idle"]["requests"] == 0
    assert rows["vendor/other"]["models"] == ["other"]
    reported(conn, D10, "vendor/nobody", "1")
    rows = {r["provider_model"]: r for r in read(site)["rows"]}
    assert rows["vendor/nobody"]["models"] == []


# CT-26 A model with origin "" on a connection is never matched to a report line.
def test_ct_26_an_unrecorded_model_is_never_matched_to_a_report_line(site):
    conn = connection()
    ModelApproval.objects.create(
        model_id="bare",
        key_choice="none",
        approved_classes=[],
        gateway_fingerprint="x",
        connection=conn,
    )
    used(site, "ann", "bare", D10, input_tokens=5)
    reported(conn, D10, "bare", "1")
    rows = {r["provider_model"]: r for r in read(site)["rows"]}
    assert set(rows) == {"", "bare"}
    assert rows[""]["models"] == ["bare"] and rows[""]["confirmed_usd"] is None
    assert rows["bare"]["models"] == [] and rows["bare"]["status"] == "differs"


# CT-31 Without a price only days with usage are left out of the comparison.
def test_ct_31_unpriced_days_are_left_out_and_empty_days_are_compared(site):
    conn = connection()
    model(conn, "mine", "vendor/m1", rate_input=None)
    used(site, "ann", "mine", D10, input_tokens=1_000_000, requests=2)
    reported(conn, D10, "vendor/m1", "50")  # usage the price cannot cover: not compared
    row = only_row(site)
    assert row["no_price"] is True and row["estimate_usd"] is None
    assert row["confirmed_usd"] == "50.00000000"
    assert row["difference_usd"] is None and row["differs"] is False
    reported(conn, D12, "vendor/m1", "0.01")  # no requests that day: estimate is 0
    row = only_row(site)
    assert row["no_price"] is True and row["estimate_usd"] is None
    assert row["estimate_of_confirmed_usd"] == "0.00000000"
    assert row["difference_usd"] == "0.01000000" and row["differs"] is False
    assert row["status"] == "confirmed_by_report"
    ProviderReportDay.objects.filter(day=D12).update(usd=Decimal("0.0101"))
    row = only_row(site)
    assert row["difference_usd"] == "0.01010000" and row["differs"] is True
    assert row["status"] == "differs"


# CT-27 A priced model whose usage is all before its first priced hour, beside an unpriced one.
def test_ct_27_priced_but_unpriced_hours_beside_an_unpriced_model(site):
    conn = connection()
    model(conn, "late", "vendor/m1", recorded=datetime(2026, 12, 12, 0, 0, tzinfo=UTC))
    model(conn, "none", "vendor/m1", rate_input=None)
    used(site, "ann", "late", D10, input_tokens=1_000_000, requests=2)
    used(site, "ann", "none", D10, input_tokens=1_000_000)
    row = only_row(site)
    assert row["no_price"] is False and row["estimate_partial"] is True
    assert row["estimate_usd"] == "0.00000000"
    own = {
        "models": [
            {
                "model": "late",
                "this_month": {
                    "input_tokens": 0, "output_tokens": 0,
                    "cache_read_tokens": 0, "cache_write_tokens": 0,
                },
                "today": {
                    "input_tokens": 0, "output_tokens": 0,
                    "cache_read_tokens": 0, "cache_write_tokens": 0,
                },
            }
        ]
    }
    # What the developer's own answer prices for that model: nothing, and partial.
    month_tokens = {"input_tokens": 1_000_000, "output_tokens": 0,
                    "cache_read_tokens": 0, "cache_write_tokens": 0}
    own["models"][0]["this_month"] = dict(month_tokens)
    costs.add_estimates(
        site.person("ann"), own, at(date(2026, 12, 21), 0), datetime(2026, 12, 1, tzinfo=UTC)
    )
    figures = own["models"][0]["this_month"]
    assert figures["cost_partial"] is True
    assert Decimal(figures["estimated_cost"]) == Decimal(row["estimate_usd"]) == 0


# CT-28 The first priced hour: usage in it is priced, usage in the hour before is not.
def test_ct_28_the_boundary_at_the_first_priced_hour(site):
    conn = connection()
    model(conn, "mine", "vendor/m1", recorded=datetime(2026, 12, 10, 10, 0, tzinfo=UTC))
    used(site, "ann", "mine", D10, input_tokens=1_000_000, hour=9)
    used(site, "bob", "mine", D10, input_tokens=2_000_000, hour=10)
    row = only_row(site)
    assert row["estimate_usd"] == "2.00000000" and row["estimate_partial"] is True
    ProviderReportDay.objects.all().delete()
    ModelApproval.objects.filter(pk="mine").update(
        origin_recorded_at=datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    )
    row = only_row(site)
    assert row["estimate_usd"] == "3.00000000" and row["estimate_partial"] is False


# CT-29 Report days that are not final and hold no usage do not count in the status.
def test_ct_29_not_final_days_without_usage_do_not_change_the_status(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "ann", "mine", D10, input_tokens=1_000_000)
    reported(conn, D10, "vendor/m1", "1")
    reported(conn, D12, "vendor/m1", "5", final=False)
    assert only_row(site)["status"] == "confirmed_by_report"


# CT-30 One day fully confirmed by answers beside a day nothing confirms is partly confirmed.
def test_ct_30_all_days_not_any(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(
        site, "ann", "mine", D10, input_tokens=1_000_000, requests=2,
        provider_charge_usd=Decimal("1"), provider_charge_requests=2,
    )
    used(site, "ann", "mine", D11, input_tokens=1_000_000, requests=2)
    assert only_row(site)["status"] == "partly_confirmed"


def test_ct_15_a_repeated_period_is_refused(site):
    assert site.admin.get(ROUTE + "?period=today&period=this_month").status_code == 400


# CT-32 How a connection is confirmed does not depend on the period shown.
def test_ct_32_connections_are_the_same_for_every_period(site, monkeypatch):
    both, answered, last_month, none = (
        connection("A both"),
        connection("B answers"),
        connection("C last month"),
        connection("D none"),
    )
    for conn, name in ((both, "m-a"), (answered, "m-b"), (last_month, "m-c")):
        model(conn, name, "vendor/m1")
    charge = {"provider_charge_usd": Decimal("0.1"), "provider_charge_requests": 1}
    used(site, "ann", "m-a", D10, input_tokens=1, **charge)
    reported(both, D12, "vendor/m1", "1")
    used(site, "ann", "m-b", D10, input_tokens=1, **charge)
    used(site, "ann", "m-c", date(2026, 11, 20), input_tokens=1, **charge)
    answers = {
        period: {c["name"]: c for c in read(site, period)["connections"]}
        for period in ("today", "this_month", "last_month")
    }
    assert answers["today"] == answers["this_month"] == answers["last_month"]
    kinds = {name: c["confirmed_by"] for name, c in answers["today"].items()}
    assert kinds == {
        "A both": "uploaded_reports",
        "B answers": "answers",
        "C last month": "answers",
        "D none": "none",
    }
    assert answers["today"]["A both"]["covers"] == {"first": "2026-12-12", "last": "2026-12-12"}
    assert answers["today"]["D none"]["id"] == str(none.pk)


def test_ct_32_the_queries_do_not_grow_with_developers_or_days(site):
    conn = connection()
    model(conn, "mine", "vendor/m1")
    used(site, "dev0", "mine", D10, input_tokens=1, provider_charge_usd=Decimal(1), provider_charge_requests=1)

    def queries():
        with CaptureQueriesContext(database) as seen:
            assert site.admin.get(ROUTE, {"period": "this_month"}).status_code == 200
        return len(seen)

    few = queries()
    for number in range(1, 10):
        for day in (D10, D11, D12):
            used(
                site, f"dev{number}", "mine", day, input_tokens=1,
                provider_charge_usd=Decimal(1), provider_charge_requests=1,
            )
    assert queries() == few
