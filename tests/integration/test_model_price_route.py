"""`GET /api/runtime/model-price`: a model's list rates for the benchmark's expected cost.

Real Django storage and sign-in; the gateway fakes are the installed runtime tests'.
"""

import pytest
from django.utils import timezone
from model_registry.models import ModelApproval, ProviderConnection

from tests.integration.test_installed_runtime import installed  # noqa: F401

pytest_plugins = ("tests.integration.test_installed_runtime",)


def ask(f, model="private", token=True, extra=""):
    query = "" if model is None else "?model_id=" + model
    headers = {"HTTP_AUTHORIZATION": "Bearer " + f.token} if token else {}
    return f.client.get("/api/runtime/model-price" + query + extra, **headers)


def test_mp_01_a_cloud_model_with_a_list_row_gives_its_rates(installed):  # noqa: F811
    ModelApproval.objects.filter(pk="private").update(
        origin="cloud", provider="anthropic", provider_model="claude-sonnet-5-5",
        origin_recorded_at=timezone.now(),
    )
    answer = ask(installed)
    assert answer.status_code == 200
    body = answer.json()
    assert body["model_id"] == "private"
    assert body["provider_model"] == "claude-sonnet-5-5"
    assert set(body["price"]) == {"input_per_million", "output_per_million"}
    assert float(body["price"]["input_per_million"]) > 0


def test_mp_02_a_model_with_no_list_price_gives_null(installed):  # noqa: F811
    ModelApproval.objects.filter(pk="private").update(
        origin="local", origin_recorded_at=timezone.now()
    )
    assert ask(installed).json()["price"] is None
    assert ask(installed, model="not-a-model").json()["price"] is None


def test_mp_05_a_model_on_a_connection_gives_its_own_rates(installed):  # noqa: F811
    connection = ProviderConnection.objects.create(
        name="C", kind="openai_compatible", base_url="https://openrouter.ai/api/v1"
    )
    ModelApproval.objects.filter(pk="private").update(
        origin="cloud", provider="openai_compatible", provider_model="amazon/ergo-1.0",
        key_choice="shared", connection=connection, origin_recorded_at=timezone.now(),
        rate_input="1.0000", rate_output="3.0000", rate_cache_read="0.0300",
        rate_date="2026-12-13", rate_source="openrouter /models",
    )
    body = ask(installed).json()
    assert body["provider_model"] == "amazon/ergo-1.0"
    assert body["price"] == {"input_per_million": "1.0000", "output_per_million": "3.0000"}


@pytest.mark.parametrize("model", [None, "", "a" * 257])
def test_mp_03_one_model_id_is_required(installed, model):  # noqa: F811
    assert ask(installed, model=model).status_code == 400


def test_mp_04_a_sign_in_is_required(installed):  # noqa: F811
    assert ask(installed, token=False).status_code in (401, 403)
