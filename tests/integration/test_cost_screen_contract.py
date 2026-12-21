# ruff: noqa: F811
"""The names the Cost screen reads are the names the server answers with.

The list is components/admin-ui/src/features/cost/cost-fields.json; the screen's unit
tests check their fakes against the same file, so neither side can drift alone.
"""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from usage import cost_totals

from tests.integration.test_cost_report_upload import (  # noqa: F401
    FILE,
    route,
    upload,
)
from tests.integration.test_cost_report_upload import setup as setup  # noqa: F401
from tests.integration.test_cost_totals import (  # noqa: F401
    D10,
    connection,
    model,
    reported,
    site,
    used,
)

FIELDS = json.loads(
    (Path(__file__).parents[2] / "components/admin-ui/src/features/cost/cost-fields.json").read_text()
)


def names(value):
    return sorted(value)


def test_cost_answer_has_exactly_the_names_the_screen_reads(site):
    conn = connection()
    model(conn, "priced", "p-model")
    used(site, "alice", "priced", D10, input_tokens=1000, output_tokens=1000)
    reported(conn, D10, "p-model", "0.5")
    answered = connection("Answered")
    model(answered, "answered-model", "vendor/a1")
    used(
        site, "bob", "answered-model", D10, input_tokens=1000, requests=1,
        provider_charge_usd=Decimal("0.5"), provider_charge_requests=1,
    )
    connection("Nothing yet")
    other = connection("Report only")
    reported(other, date(2026, 12, 11), "unknown-model", "1")
    answer = site.admin.get("/api/cost", {"period": "this_month"})
    assert answer.status_code == 200, answer.content
    body = answer.json()
    assert names(body) == names(FIELDS["answer"])
    assert names(body["period"]) == names(FIELDS["period"])
    assert body["rows"] and body["connections"]
    for row in body["rows"]:
        assert names(row) == names(FIELDS["row"])
        assert names(row["connection"]) == names(FIELDS["row_connection"])
    for item in body["connections"]:
        assert names(item) == names(FIELDS["connection"])
        assert item["confirmed_by"] in FIELDS["connection_confirmed_by"]
        if item["covers"] is not None:
            assert names(item["covers"]) == names(FIELDS["covers"])
    assert {item["confirmed_by"] for item in body["connections"]} == set(
        FIELDS["connection_confirmed_by"]
    )
    for row in body["rows"]:
        assert row["status"] in FIELDS["statuses"]
        assert set(row["confirmed_by"]) <= set(FIELDS["row_confirmed_by"])
        for name in FIELDS["money"]:
            assert row[name] is None or isinstance(row[name], str)
        assert isinstance(row["estimate_usd"], str) or row["no_price"]


def test_the_status_and_source_names_are_the_servers():
    served = {
        cost_totals.CONFIRMED_BY_ANSWERS,
        cost_totals.CONFIRMED_BY_REPORT,
        cost_totals.PARTLY,
        cost_totals.DIFFERS,
        cost_totals.ESTIMATE_ONLY,
    }
    assert served == set(FIELDS["statuses"])
    assert {cost_totals.ANSWER, cost_totals.REPORT} == set(FIELDS["row_confirmed_by"])


def test_cost_upload_answer_has_exactly_the_names_the_screen_reads(route):
    answer = upload(route.admin, route.connection, FILE)
    assert answer.status_code == 200, answer.content
    body = answer.json()
    assert names(body) == names(FIELDS["upload_answer"])
    assert names(body["days"]) == names(FIELDS["upload_days"])


def test_cost_upload_refusal_has_the_error_and_reason_the_screen_shows(route):
    answer = upload(route.admin, route.connection, "hello")
    assert answer.status_code == 400
    assert answer.json()["error"] == "The report wasn't read" and answer.json()["reason"]
