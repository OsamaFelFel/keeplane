"""Savings by layer, provider and model in a developer's own usage (task 015-08).

ADR 034 section 10. Models are added through Keeplane's real add flow, under the
test price list of test_usage_cost.py: an Anthropic row with a cache read rate and
an OpenAI row without one.
"""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from usage import totals
from usage.models import UsageTotal

from tests.integration.test_developer_usage import NOW, PATH, report, usage  # noqa: F401
from tests.integration.test_personal_model_registration import (  # noqa: F401
    provider,
)
from tests.integration.test_usage_cost import (  # noqa: F401
    add_cloud,
    priced,
)


def used(priced, model, kind, at=None, **counts):  # noqa: F811
    body = {
        "input_tokens": 1000,
        "output_tokens": 10,
        "requests": 4,
        "requests_without_usage": 0,
        "requests_cache_unreported": 0,
        "provider_kind": kind,
        **counts,
    }
    totals.add(
        priced.developer.id,
        model,
        totals.capped(body),
        now=at or NOW + timedelta(minutes=5),
    )


def savings(priced, period="today", headers=True):  # noqa: F811
    priced.clock.now = max(priced.clock.now, NOW + timedelta(minutes=30))
    extra = {"HTTP_KEEPLANE_USAGE_SAVINGS": "1"} if headers else {}
    response = priced.client.get(
        PATH + "?tz=UTC",
        HTTP_AUTHORIZATION="Bearer " + priced.developer.token,
        **extra,
    )
    assert response.status_code == 200
    body = response.json()
    if not headers:
        return body
    return {(row["provider"], row["model"]): row[period] for row in body["savings"]}


# SV-1 Every layer is counted, priced where the list has a rate, and each saving
# says how it was worked out.
def test_sv_1_each_layer_with_two_providers(priced):  # noqa: F811
    add_cloud(priced, "claude", "anthropic", "test-claude")
    add_cloud(priced, "gpt", "openai", "test-gpt")
    layers = dict(
        trimmed_chars=4000,
        trimmed_results=5,
        recalls=2,
        tool_cache_hits=7,
        tool_cache_misses=3,
        stored_answer_hits=1,
        saved_input_tokens=1000,
        saved_output_tokens=200,
    )
    used(priced, "claude", "anthropic", cache_read_tokens=400, **layers)
    used(priced, "gpt", "openai", cache_read_tokens=400, **layers)
    found = savings(priced)
    claude, gpt = found[("anthropic", "claude")], found[("openai", "gpt")]

    # Provider cache: reads priced at input rate minus cache read rate (1 - 0.10).
    assert claude["provider_cache"] == {
        "used": 4,
        "tokens_saved": 400,
        "cost_saved": "0.000360",
        "status": "priced",
        "cost_partial": False,
    }
    # OpenAI's test row has no cache rate: counted, never priced.
    assert gpt["provider_cache"] == {
        "used": 4,
        "tokens_saved": 400,
        "cost_saved": None,
        "status": "not_priced",
        "cost_partial": False,
    }
    # Trimming: four characters a token, an estimate at the input rate.
    assert claude["trimming"] == {
        "used": 5,
        "tokens_saved": 1000,
        "cost_saved": "0.001000",
        "status": "estimate",
        "cost_partial": False,
    }
    assert gpt["trimming"]["cost_saved"] == "0.003000"
    # A count of recalls or of tool cache hits is not tokens saved.
    assert claude["recall"] == {
        "used": 2,
        "tokens_saved": None,
        "cost_saved": None,
        "status": "not_measured",
        "cost_partial": False,
    }
    assert claude["tool_result_cache"]["used"] == 7
    assert claude["tool_result_cache"]["misses"] == 3
    # A stored answer saves the usage it first cost: 1000 in at 1, 200 out at 5.
    assert claude["stored_answers"] == {
        "used": 1,
        "tokens_saved": 1200,
        "cost_saved": "0.002000",
        "status": "priced",
        "cost_partial": False,
    }
    assert gpt["stored_answers"]["cost_saved"] == "0.006000"
    # The CLI doesn't count knowledge tool calls yet.
    assert claude["knowledge_layers"]["status"] == "not_reported"
    assert set(claude) == {
        "provider_cache",
        "trimming",
        "recall",
        "tool_result_cache",
        "stored_answers",
        "knowledge_layers",
    }
    assert found == savings(priced, "this_month")


# SV-2 A provider that doesn't report a cache field is "not reported", not zero.
def test_sv_2_an_unreported_provider(priced):  # noqa: F811
    add_cloud(priced, "gpt", "openai", "test-gpt")
    used(priced, "gpt", "other", requests_cache_unreported=4)
    cache = savings(priced)[("other", "gpt")]["provider_cache"]
    assert cache["status"] == "not_reported" and cache["cost_saved"] is None
    # A report with the cache field, even at zero, is a real zero.
    used(priced, "gpt", "other", requests_cache_unreported=0, requests=2)
    cache = savings(priced)[("other", "gpt")]["provider_cache"]
    assert cache["status"] == "none" and cache["tokens_saved"] == 0


# SV-3 A CLI that sends no savings counts leaves them "not recorded".
def test_sv_3_counters_not_sent_are_not_recorded(priced):  # noqa: F811
    add_cloud(priced, "claude", "anthropic", "test-claude")
    old_report = report(model="claude")  # what an older CLI sends
    totals.add(priced.developer.id, "claude", totals.capped(old_report), now=NOW)
    found = savings(priced)[(None, "claude")]
    assert {name: found[name]["status"] for name in found} == {
        "provider_cache": "not_recorded",
        "trimming": "not_recorded",
        "recall": "not_recorded",
        "tool_result_cache": "not_recorded",
        "stored_answers": "not_recorded",
        "knowledge_layers": "not_reported",
    }
    # An older CLI, which doesn't ask, never gets the list.
    assert "savings" not in savings(priced, headers=False)


# SV-4 Counts added later sum onto the same hour, and a layer already at zero
# stays recorded.
def test_sv_4_reports_add_up_and_zero_is_recorded(priced):  # noqa: F811
    add_cloud(priced, "claude", "anthropic", "test-claude")
    used(priced, "claude", "anthropic", recalls=1, trimmed_chars=0, trimmed_results=0)
    used(priced, "claude", "anthropic", recalls=2)
    found = savings(priced)[("anthropic", "claude")]
    assert found["recall"]["used"] == 3
    assert found["trimming"]["status"] == "none" and found["trimming"]["used"] == 0
    assert found["stored_answers"]["status"] == "not_recorded"


# SV-5 A local or unpriced model shows its counts and no cost.
def test_sv_5_an_unpriced_model_has_no_cost(priced):  # noqa: F811
    used(priced, "coder", "other", trimmed_chars=400, trimmed_results=1)
    found = savings(priced)[("other", "coder")]
    assert found["trimming"] == {
        "used": 1,
        "tokens_saved": 100,
        "cost_saved": None,
        "status": "not_priced",
        "cost_partial": False,
    }


# SV-6 Rows recorded before the upgrade read back as not recorded.
@pytest.mark.django_db(transaction=True)
def test_sv_6_old_rows_are_not_recorded_after_the_upgrade(priced):  # noqa: F811
    before = [("usage", "0004_cache_unreported")]
    after = [("usage", "0005_savings_counters")]
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    try:
        executor.migrate(before)
        old = executor.loader.project_state(before).apps.get_model(
            "usage", "UsageTotal"
        )
        old.objects.create(
            user_id=priced.developer.id,
            model_id="earlier",
            hour=NOW.replace(minute=0),
            input_tokens=900,
            requests=3,
        )
        upgraded = MigrationExecutor(connection)
        upgraded.migrate(after)
        new = upgraded.loader.project_state(after).apps.get_model("usage", "UsageTotal")
        row = new.objects.get(model_id="earlier")
        assert row.provider_kind is None
        assert row.trimmed_chars is row.recalls is row.stored_answer_hits is None
    finally:
        MigrationExecutor(connection).migrate(latest)
    assert UsageTotal.objects.get(model_id="earlier").tool_cache_hits is None


# SV-7 A turn answered wholly from stored answers has no request but is recorded.
def test_sv_7_a_replay_only_report_is_accepted(priced):  # noqa: F811
    add_cloud(priced, "claude", "anthropic", "test-claude")
    only = report(
        requests=0,
        input_tokens=0,
        output_tokens=0,
        stored_answer_hits=2,
        saved_input_tokens=1000,
        saved_output_tokens=200,
    )
    totals.add(priced.developer.id, "claude", totals.capped(only), now=NOW)
    answers = savings(priced)[(None, "claude")]["stored_answers"]
    assert answers["used"] == 2 and answers["cost_saved"] == "0.002000"
    with pytest.raises(totals.UsageError):
        totals.capped(report(requests=0))


# SV-8 A count of stored answers with no saved tokens recorded is not a saving of 0.
def test_sv_8_stored_hits_without_saved_tokens_are_not_recorded(priced):  # noqa: F811
    add_cloud(priced, "claude", "anthropic", "test-claude")
    used(priced, "claude", "anthropic", stored_answer_hits=3)
    answers = savings(priced)[("anthropic", "claude")]["stored_answers"]
    assert answers == {
        "used": 3,
        "tokens_saved": None,
        "cost_saved": None,
        "status": "not_recorded",
        "cost_partial": False,
    }
    # One of the two missing is as bad as both.
    used(priced, "claude", "anthropic", saved_input_tokens=100)
    answers = savings(priced)[("anthropic", "claude")]["stored_answers"]
    assert answers["status"] == "not_recorded" and answers["cost_saved"] is None


# SV-9 Usage from before the model's provider was recorded is not priced, as in the
# model's own cost: its tokens count, its cost is left out and the layer says so.
def test_sv_9_usage_before_the_origin_is_not_priced(priced):  # noqa: F811
    early = NOW + timedelta(minutes=5)
    later = NOW + timedelta(hours=2)
    # Usage under a name that Keeplane doesn't yet know as a priced cloud model.
    used(priced, "claude", "anthropic", at=early, cache_read_tokens=400)
    priced.clock.now = later
    add_cloud(priced, "claude", "anthropic", "test-claude")
    used(
        priced,
        "claude",
        "anthropic",
        at=later + timedelta(minutes=5),
        cache_read_tokens=100,
    )
    cache = savings(priced)[("anthropic", "claude")]["provider_cache"]
    # All 500 read tokens count; only the 100 after the origin are priced (0.9 each).
    assert cache["tokens_saved"] == 500
    assert cache["cost_saved"] == "0.000090"
    assert cache["cost_partial"] is True


def test_sv_9_all_usage_before_the_origin_is_not_priced(priced):  # noqa: F811
    used(priced, "claude", "anthropic", cache_read_tokens=400)
    priced.clock.now = NOW + timedelta(hours=2)
    add_cloud(priced, "claude", "anthropic", "test-claude")
    cache = savings(priced)[("anthropic", "claude")]["provider_cache"]
    assert cache["tokens_saved"] == 400 and cache["cost_saved"] is None
    assert cache["status"] == "not_priced" and cache["cost_partial"] is True


# SV-10 Rows from before the report count was kept don't count as reported requests.
def test_sv_10_mixed_old_and_new_rows(priced):  # noqa: F811
    add_cloud(priced, "claude", "anthropic", "test-claude")
    old = totals.capped(
        {
            "input_tokens": 100,
            "output_tokens": 1,
            "requests": 50,
            "requests_without_usage": 0,
        }
    )
    totals.add(priced.developer.id, "claude", old, now=NOW - timedelta(hours=1))
    used(
        priced,
        "claude",
        "anthropic",
        requests=4,
        requests_cache_unreported=1,
        cache_read_tokens=400,
    )
    cache = savings(priced, "this_month")[("anthropic", "claude")]["provider_cache"]
    assert cache["used"] == 3  # not 53: the 50 old requests have no cache report
