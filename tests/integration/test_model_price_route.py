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
    assert set(body["price"]) == {
        "input_per_million", "output_per_million",
        "cache_write_per_million", "cache_read_per_million",
    }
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
    # The cache read has its own rate; the cache write, with none, is priced at the input rate.
    assert body["price"] == {
        "input_per_million": "1.0000", "output_per_million": "3.0000",
        "cache_write_per_million": "1.0000", "cache_read_per_million": "0.0300",
    }


@pytest.mark.parametrize("model", [None, "", "a" * 257])
def test_mp_03_one_model_id_is_required(installed, model):  # noqa: F811
    assert ask(installed, model=model).status_code == 400


def test_mp_04_a_sign_in_is_required(installed):  # noqa: F811
    assert ask(installed, token=False).status_code in (401, 403)


def read_through_the_cli(installed_runtime, monkeypatch):  # noqa: F811
    """What `keeplane benchmark price` prints for ``private``, read by the benchmark.

    The route's real answer goes through the CLI's own price command and then the
    benchmark's own reading of that output.
    """
    import io
    import sys
    from contextlib import contextmanager, redirect_stdout
    from types import SimpleNamespace
    from unittest import mock

    sys.path.insert(0, "components/cli")
    from components.cli import benchmark_run, keeplane, server_connection

    body = ask(installed_runtime).content.decode()

    @contextmanager
    def opened(path):
        yield SimpleNamespace(
            load=lambda: SimpleNamespace(issuer="http://127.0.0.1:3000", access_token="kpc_x")
        )

    def run(self, arguments, cwd, timeout):
        out = io.StringIO()
        argv = ["keeplane", *arguments]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(
            keeplane, "opened", opened
        ), mock.patch.object(keeplane.sign_in_again, "signed_in", return_value=True), (
            mock.patch.object(server_connection, "request", return_value=body)
        ), redirect_stdout(out):
            code = keeplane.main()
        return code, out.getvalue(), False

    monkeypatch.setattr(benchmark_run.Cli, "run", run)
    return benchmark_run.Cli(["keeplane"], None, False).price("private", ".")


def test_mp_06_the_benchmark_reads_the_price_of_a_listed_model(installed, monkeypatch):  # noqa: F811
    from decimal import Decimal

    ModelApproval.objects.filter(pk="private").update(
        origin="cloud", provider="anthropic", provider_model="claude-haiku-4-5",
        origin_recorded_at=timezone.now(),
    )
    price, name = read_through_the_cli(installed, monkeypatch)
    assert price == {
        "input_per_million": Decimal("1"), "output_per_million": Decimal("5"),
        "cache_write_per_million": Decimal("1.25"), "cache_read_per_million": Decimal("0.10"),
    }
    assert name == "claude-haiku-4-5"


def test_mp_07_the_benchmark_reads_the_price_of_a_connection_model(installed, monkeypatch):  # noqa: F811
    from decimal import Decimal

    connection = ProviderConnection.objects.create(
        name="C", kind="openai_compatible", base_url="https://openrouter.ai/api/v1"
    )
    ModelApproval.objects.filter(pk="private").update(
        origin="cloud", provider="openai_compatible", provider_model="amazon/ergo-1.0",
        key_choice="shared", connection=connection, origin_recorded_at=timezone.now(),
        rate_input="1.0000", rate_output="3.0000", rate_date="2026-12-13",
        rate_source="openrouter /models",
    )
    price, name = read_through_the_cli(installed, monkeypatch)
    assert price == {
        "input_per_million": Decimal("1.0000"), "output_per_million": Decimal("3.0000"),
        "cache_write_per_million": Decimal("1.0000"), "cache_read_per_million": Decimal("1.0000"),
    }
    assert name == "amazon/ergo-1.0"
