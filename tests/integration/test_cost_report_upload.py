# ruff: noqa: F811
"""An admin uploads a cost report: the route, the stored figures and the migration.

Cases CRU-13 to CRU-30 in unit/cost-report-upload-cases.md. The parser itself is tested
in tests/unit/test_cost_report_file.py. No provider is contacted.
"""

import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from common import api
from django.db import connection as database
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, override_settings
from model_registry.models import ProviderConnection
from usage import report_views
from usage.models import ProviderReportDay

from tests.integration.test_provider_connections import (  # noqa: F401
    KEY,
    add_connection,
    add_model,
    setup,
)

ROUTE = "/api/cost/reports"
HEAD = "day,model,cost_usd,input_tokens,output_tokens,requests\n"
FILE = HEAD + "2026-12-01,claude-a,1.50,100,20,3\n2026-12-01,claude-b,2,,,\n2026-12-02,claude-a,3,,,\n"
SENTINEL = "SENTINEL-FILE-TEXT"


@pytest.fixture
def route(setup, monkeypatch):
    stores = setup.stores
    monkeypatch.setattr(api, "IDENTITY", stores.identity)
    monkeypatch.setattr(report_views, "AUDIT", stores.audit)
    setup.keys.mkdir(exist_ok=True)
    setup.keys.chmod(0o700)
    stores.identity.create_user(
        {"username": "plain-dev", "role": "developer", "password": "plain-dev-password-1"}
    )
    clients = {}
    with override_settings(ALLOWED_HOSTS=["testserver"]):
        for name, user, password in (
            ("admin", "first-admin", "first-test-password-123"),
            ("developer", "plain-dev", "plain-dev-password-1"),
        ):
            client = Client()
            client.cookies["keeplane_session"] = stores.identity.login(user, password)
            clients[name] = client
        clients["signed_out"] = Client()
        _, made = add_connection(setup, key=KEY)
        yield SimpleNamespace(setup=setup, connection=made["id"], **clients)


def upload(client, connection, text, **extra):
    return client.post(
        ROUTE,
        data=json.dumps({"connection": connection, "text": text, **extra}),
        content_type="application/json",
        HTTP_X_KEEPLANE_ACTION="1",
    )


def stored():
    return sorted(
        ProviderReportDay.objects.values_list("day", "model", "usd", "requests", "final")
    )


# CRU-13 Upload a report.
def test_cru_13_upload_a_report(route):
    answer = upload(route.admin, route.connection, FILE)
    assert answer.status_code == 200, answer.content
    assert answer.json() == {
        "days": {"first": "2026-12-01", "last": "2026-12-02", "count": 2},
        "models": ["claude-a", "claude-b"],
        "rows": 3,
        "unmatched_models": ["claude-a", "claude-b"],
    }
    assert stored() == [
        (date(2026, 12, 1), "claude-a", Decimal("1.5"), 3, True),
        (date(2026, 12, 1), "claude-b", Decimal(2), None, True),
        (date(2026, 12, 2), "claude-a", Decimal(3), None, True),
    ]
    row = ProviderReportDay.objects.get(day=date(2026, 12, 1), model="claude-a")
    assert (row.input_tokens, row.output_tokens, row.source) == (100, 20, "upload")
    assert str(row.connection_id) == route.connection


# CRU-14 Models of the connection are matched by the provider's own name.
def test_cru_14_unmatched_models_are_named_and_still_saved(route):
    status, _ = add_model(route.setup, route.connection, "mine", "claude-a")
    assert status == 200
    body = upload(route.admin, route.connection, FILE).json()
    assert body["unmatched_models"] == ["claude-b"]
    assert body["models"] == ["claude-a", "claude-b"] and len(stored()) == 3


# CRU-15 A file Keeplane cannot read: the reason, and nothing saved.
@pytest.mark.parametrize(
    "text",
    ["", "hello", HEAD, "day,model,cost_usd\n2026-12-01,m,1e5\n", "a,b\n1,2\n"],
)
def test_cru_15_a_file_that_is_not_read(route, text):
    answer = upload(route.admin, route.connection, text)
    assert answer.status_code == 400
    body = answer.json()
    assert body["error"] == "The report wasn't read" and body["reason"]
    assert set(body) == {"error", "reason"}
    assert not ProviderReportDay.objects.exists()


# CRU-16 The same days again replace; other days stay.
def test_cru_16_the_same_days_again(route):
    upload(route.admin, route.connection, FILE)
    newer = HEAD + "2026-12-02,claude-a,30,,,\n2026-12-02,claude-c,4,,,\n2026-12-03,claude-a,5,,,\n"
    body = upload(route.admin, route.connection, newer).json()
    assert body["days"] == {"first": "2026-12-02", "last": "2026-12-03", "count": 2}
    assert stored() == [
        (date(2026, 12, 1), "claude-a", Decimal("1.5"), 3, True),
        (date(2026, 12, 1), "claude-b", Decimal(2), None, True),
        (date(2026, 12, 2), "claude-a", Decimal(30), None, True),
        (date(2026, 12, 2), "claude-c", Decimal(4), None, True),
        (date(2026, 12, 3), "claude-a", Decimal(5), None, True),
    ]


def test_cru_16_a_day_replaces_the_whole_day_of_that_connection_only(route):
    _, other = add_connection(route.setup, name="Other", key=KEY)
    upload(route.admin, other["id"], FILE)
    upload(route.admin, route.connection, FILE)
    upload(route.admin, route.connection, HEAD + "2026-12-01,only-one,9,,,\n")
    mine = ProviderReportDay.objects.filter(connection_id=route.connection)
    assert sorted(mine.values_list("day", "model")) == [
        (date(2026, 12, 1), "only-one"),
        (date(2026, 12, 2), "claude-a"),
    ]
    assert ProviderReportDay.objects.filter(connection_id=other["id"]).count() == 3


# CRU-17 A failed second upload leaves the first intact.
def test_cru_17_a_failed_upload_changes_nothing(route):
    upload(route.admin, route.connection, FILE)
    before = stored()
    bad = HEAD + "2026-12-01,m,1,,,\n2026-12-01,m,2,,,\n"
    assert upload(route.admin, route.connection, bad).status_code == 400
    assert upload(route.admin, route.connection, "not a report").status_code == 400
    assert stored() == before


def test_cru_17_a_failure_while_saving_rolls_back(route, monkeypatch):
    upload(route.admin, route.connection, FILE)
    before = stored()

    def broken(rows):
        raise RuntimeError("storage failed")

    monkeypatch.setattr(ProviderReportDay.objects, "bulk_create", broken)
    with pytest.raises(RuntimeError):
        route.admin.raise_request_exception = True
        upload(route.admin, route.connection, HEAD + "2026-12-01,new,1,,,\n")
    monkeypatch.undo()
    assert stored() == before


# CRU-18 Who may upload.
def test_cru_18_only_an_admin_uploads(route, monkeypatch):
    from model_registry import cost_report_file

    def reads(*_):
        raise AssertionError("the file was read")

    monkeypatch.setattr(cost_report_file, "read_text", reads)
    assert upload(route.signed_out, route.connection, FILE).status_code == 401
    assert upload(route.developer, route.connection, FILE).status_code == 403
    assert route.signed_out.get(ROUTE).status_code == 401
    assert route.developer.get(ROUTE).status_code == 403
    assert not ProviderReportDay.objects.exists()


# CRU-19 The change must come from Keeplane's admin UI, as other changes do.
def test_cru_19_a_change_needs_the_action_header(route):
    plain = route.admin.post(
        ROUTE,
        data=json.dumps({"connection": route.connection, "text": FILE}),
        content_type="application/json",
    )
    assert plain.status_code == 403
    listed = route.admin.post(
        ROUTE, data="[]", content_type="application/json", HTTP_X_KEEPLANE_ACTION="1"
    )
    assert listed.status_code == 400
    assert not ProviderReportDay.objects.exists()


# CRU-20 An unknown connection and a body that is not understood.
def test_cru_20_unknown_connection(route):
    for selector in ("00000000-0000-4000-8000-000000000000", "nothing", ""):
        answer = upload(route.admin, selector, FILE)
        assert answer.status_code == 404 and answer.json() == {
            "error": "Connection not found"
        }
    assert not ProviderReportDay.objects.exists()


@pytest.mark.parametrize(
    "body",
    [{}, {"connection": 5, "text": FILE}, {"text": FILE}, {"connection": "x"}, {"connection": "x", "text": 5}],
)
def test_cru_20_a_body_that_is_not_understood(route, body):
    answer = route.admin.post(
        ROUTE,
        data=json.dumps(body),
        content_type="application/json",
        HTTP_X_KEEPLANE_ACTION="1",
    )
    assert answer.status_code == 400 and answer.json()["error"] == "The report wasn't read"


# CRU-21 Size.
def test_cru_21_a_large_file_says_so(route):
    big = HEAD + ("2026-01-01," + "m" * 240 + ",1,,,\n") * 250  # 62 KB: over the view's limit, under the server's
    answer = upload(route.admin, route.connection, big)
    assert answer.status_code == 400
    assert "too large" in answer.json()["reason"] and "fewer days" in answer.json()["reason"]
    for text in ("x" * 70000, '"\n' * 40000):  # the second grows when JSON escapes it
        over = route.admin.post(
            ROUTE,
            data=json.dumps({"connection": route.connection, "text": text}),
            content_type="application/json",
            HTTP_X_KEEPLANE_ACTION="1",
        )
        assert over.status_code == 400
        assert over.json() == {
            "error": "The report wasn't read",
            "reason": "The file is too large; upload fewer days",
        }
    assert not ProviderReportDay.objects.exists()


def test_cru_21_other_paths_keep_the_generic_413(route):
    answer = route.admin.post(
        "/api/connections",
        data=json.dumps({"name": "x" * 70000}),
        content_type="application/json",
        HTTP_X_KEEPLANE_ACTION="1",
    )
    assert answer.status_code == 413
    assert answer.json() == {"error": "Request is too large"}


# CRU-27 Models are matched inside the save: a failure there saves nothing.
def test_cru_27_a_failure_after_the_rows_saves_nothing(route, monkeypatch):
    from django.db import DatabaseError

    upload(route.admin, route.connection, FILE)
    before = stored()

    class Broken:
        class objects:
            @staticmethod
            def filter(*args, **kwargs):
                raise DatabaseError("down")

    monkeypatch.setattr(report_views, "ModelApproval", Broken)
    answer = upload(route.admin, route.connection, HEAD + "2026-12-01,new,1,,,\n")
    assert answer.status_code == 503
    assert stored() == before


# CRU-28 Removing a connection says its report went too.
def test_cru_28_removal_is_audited_with_its_report(route):
    from audit.models import AuditOption, AuditRecord

    AuditOption.objects.update_or_create(pk="settings", defaults={"enabled": True})
    _, bare = add_connection(route.setup, name="Bare", key=KEY)
    upload(route.admin, route.connection, FILE)
    for connection_id in (route.connection, bare["id"]):
        route.setup.registrar.connections.delete(connection_id, ("1", "first-admin"))
    texts = [
        r.description
        for r in AuditRecord.objects.all()
        if r.description.startswith("Removed connection")
    ]
    assert texts == [
        "Removed connection OpenRouter; its cost report (2 days) was removed too",
        "Removed connection Bare",
    ]
    assert not ProviderReportDay.objects.exists()


# CRU-22 GET: what each connection's report covers, and no developer figure.
def test_cru_22_no_report_and_no_key(route):
    answer = route.admin.get(ROUTE)
    assert answer.status_code == 200
    assert answer.json() == {
        "reports": [
            {
                "connection": route.connection,
                "name": "OpenRouter",
                "kind": "openai_compatible",
                "covers": None,
                "received_at": None,
            }
        ]
    }


def test_cru_22_after_an_upload(route):
    _, other = add_connection(route.setup, name="Aaa", key=KEY)
    upload(route.admin, route.connection, FILE)
    reports = route.admin.get(ROUTE).json()["reports"]
    assert [r["name"] for r in reports] == ["Aaa", "OpenRouter"]
    assert reports[0]["covers"] is None and reports[0]["received_at"] is None
    assert reports[1]["covers"] == {"first": "2026-12-01", "last": "2026-12-02"}
    assert reports[1]["received_at"]
    assert set(reports[1]) == {"connection", "name", "kind", "covers", "received_at"}
    assert other["id"] == reports[0]["connection"]


def test_cru_22_only_get_and_post(route):
    for method in ("put", "patch", "delete"):
        assert getattr(route.admin, method)(ROUTE).status_code == 405


# CRU-23 What is stored: numbers and the model's name only.
def test_cru_23_only_the_listed_columns(route):
    text = HEAD + f"2026-12-01,{SENTINEL},1,1,1,1\n"
    upload(route.admin, route.connection, text)
    fields = {f.name for f in ProviderReportDay._meta.get_fields()}
    assert fields == {
        "id", "connection", "day", "model", "usd", "requests", "input_tokens",
        "output_tokens", "final", "source", "received_at",
    }  # fmt: skip
    row = ProviderReportDay.objects.get()
    assert row.model == SENTINEL
    other = [
        str(getattr(row, f.attname))
        for f in ProviderReportDay._meta.concrete_fields
        if f.name != "model"
    ]
    assert not any(SENTINEL in value for value in other)
    assert HEAD.strip() not in " ".join(other)


def test_cru_23_the_unique_constraint(route):
    from django.db import IntegrityError, transaction

    upload(route.admin, route.connection, FILE)
    with pytest.raises(IntegrityError), transaction.atomic():
        ProviderReportDay.objects.create(
            connection_id=route.connection, day=date(2026, 12, 1), model="claude-a",
            usd=1, received_at=__import__("django.utils.timezone").utils.timezone.now(),
        )  # fmt: skip


def test_cru_23_a_removed_connection_takes_its_figures(route):
    upload(route.admin, route.connection, FILE)
    ProviderConnection.objects.filter(pk=route.connection).delete()
    assert not ProviderReportDay.objects.exists()


# CRU-24 Audit: one entry per accepted upload, no file content.
def test_cru_24_one_audit_entry(route):
    from audit.models import AuditOption, AuditRecord

    AuditOption.objects.update_or_create(pk="settings", defaults={"enabled": True})
    upload(route.admin, route.connection, "garbage")
    upload(route.admin, route.connection, HEAD + f"2026-12-01,{SENTINEL},1,,,\n")
    upload(route.admin, route.connection, FILE)
    found = [
        (r.actor_name, r.description)
        for r in AuditRecord.objects.all()
        if "cost report" in r.description
    ]
    assert len(found) == 2
    who, what = found[1]
    assert who == "first-admin"
    assert what == (
        "Uploaded a cost report for connection OpenRouter; "
        "days: 2026-12-01 to 2026-12-02 (2); rows: 3"
    )
    assert not any(SENTINEL in text or "claude-a" in text for _, text in found)


# CRU-25 The route reaches the reader through the registry.
def test_cru_25_the_reader_is_reached_through_the_registry(route, monkeypatch):
    from common import cost_sources
    asked = []
    real = cost_sources.get

    def get(ident, *args):
        asked.append(ident)
        return real(ident, *args)

    monkeypatch.setattr(report_views.cost_sources, "get", get)
    upload(route.admin, route.connection, FILE)
    assert asked == ["report-file"]
    source = open(report_views.__file__).read()
    assert "cost_report_file import" in source and "ReportRefused" in source
    assert "read_text" not in source


# CRU-26 The migration applies and reverses.
@pytest.mark.django_db(transaction=True)
def test_cru_26_the_migration_applies_and_reverses():
    before = [("usage", "0008_seen_reports")]
    after = [("usage", "0009_provider_report_day")]
    latest = MigrationExecutor(database).loader.graph.leaf_nodes()
    try:
        executor = MigrationExecutor(database)
        executor.migrate(before)
        assert "usage_providerreportday" not in database.introspection.table_names()
        MigrationExecutor(database).migrate(after)
        assert "usage_providerreportday" in database.introspection.table_names()
        MigrationExecutor(database).migrate(before)
        assert "usage_providerreportday" not in database.introspection.table_names()
    finally:
        MigrationExecutor(database).migrate(latest)
    assert "usage_providerreportday" in database.introspection.table_names()
