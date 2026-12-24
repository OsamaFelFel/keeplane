"""An admin adds a model while one gateway copy does not load it (CL-20).

Through the app's own route and records, with the in-memory gateway copies of
tests/unit/test_loaded_confirm.py. Cases in tests/unit/loaded-confirm-cases.md.
"""

import json

from django.test import Client
from model_registry import use_cases
from model_registry.models import ModelApproval

from tests.unit.test_loaded_confirm import COPY_1, NOT_LOADED, SAVED_NOTHING, Install


def test_cl_20_an_add_is_confirmed_only_once_every_copy_has_loaded_it(
    domain_services, monkeypatch, tmp_path
):
    install = Install(tmp_path)
    token = domain_services.identity.login("first-admin", "first-test-password-123")
    monkeypatch.setattr("common.api.IDENTITY", domain_services.identity)
    monkeypatch.setattr(use_cases, "CATALOG", domain_services.catalog)
    monkeypatch.setattr(use_cases, "DATA_CLASSES", domain_services.classes)
    monkeypatch.setattr(use_cases, "MODEL_GATEWAY", install.store)
    monkeypatch.setattr(use_cases, "MODEL_GATEWAY_COPIES", install.copies)
    monkeypatch.setattr(use_cases, "loaded_step", install.confirm_step)
    client = Client(enforce_csrf_checks=True)
    client.cookies["keeplane_session"] = token
    csrf = client.get("/api/auth-options").json()["csrf_token"]

    def add():
        return client.post(
            "/api/models",
            json.dumps({"name": "new-model", "model": "upstream", "source": "fixture"}),
            content_type="application/json",
            HTTP_X_CSRFTOKEN=csrf,
            HTTP_X_KEEPLANE_ACTION="1",
        )

    install.behind()
    refused = add()

    assert refused.status_code == 503
    assert refused.json()["error"] == f"{NOT_LOADED} {SAVED_NOTHING}"
    assert [row["name"] for row in refused.json()["copies"]] == [COPY_1]
    assert not ModelApproval.objects.exists()

    install.catch_up()
    accepted = add()

    assert accepted.status_code == 200
    assert "unconfirmed" not in accepted.json()
    assert ModelApproval.objects.filter(pk="new-model").exists()
