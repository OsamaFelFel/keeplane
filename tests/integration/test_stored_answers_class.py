"""Task 015-05/015-06: the data class ceiling for stored answers and the settings route.

Cases: tests/unit/caching-settings-cases.md. Real Django storage and
sign-in; the gateway and the guard declaration are the same fakes the installed
runtime tests use.
"""

import uuid
from unittest.mock import patch

import pytest
from data_classes import services as class_services
from data_classes.models import DataClass, ProjectClass
from django.test import Client
from model_registry import runtime_callback, runtime_views

from tests.integration.test_installed_runtime import installed, send  # noqa: F401

pytest_plugins = ("tests.integration.test_installed_runtime",)



@pytest.fixture(autouse=True)
def classes_store(request, monkeypatch):
    """The app's checks read this test's own class store."""
    if "installed" in request.fixturenames:
        fixture = request.getfixturevalue("installed")
        store = fixture.stores.classes
        monkeypatch.setattr(runtime_callback, "DATA_CLASSES", store)
        monkeypatch.setattr(runtime_views, "DATA_CLASSES", store)
        monkeypatch.setattr(runtime_views, "MODEL_GATEWAY", fixture.gateway)


def turn_off(name="confidential"):
    DataClass.objects.filter(pk=name).update(prompt_caching=False)


def settings_answer(f, project=None):
    return f.client.get(
        f"/api/runtime/projects/{project or f.project}/caching-settings",
        HTTP_AUTHORIZATION="Bearer " + f.token,
    )


def set_stored(allowed, name="confidential"):
    DataClass.objects.filter(pk=name).update(stored_answers_allowed=allowed)


def test_sa_01_the_ceiling_defaults_to_not_allowed():
    field = DataClass._meta.get_field("stored_answers_allowed")
    assert field.default is False and field.db_default is False


def test_sa_02_the_answer_follows_the_projects_class(installed):  # noqa: F811
    first = settings_answer(installed)
    assert first.status_code == 200
    assert first.json() == {
        "project_id": installed.project,
        "ceilings": {"provider_caching": True, "stored_answers": False},
        "organisation": None,
    }
    set_stored(True)
    assert settings_answer(installed).json()["ceilings"]["stored_answers"] is True
    turn_off()
    assert settings_answer(installed).json()["ceilings"]["provider_caching"] is False


def test_sa_03_only_the_projects_own_class_counts(installed):  # noqa: F811
    set_stored(True, "public")
    assert settings_answer(installed).json()["ceilings"]["stored_answers"] is False


def test_sa_04_a_project_with_no_class_or_classes_off_allows_stored_answers(installed):  # noqa: F811
    store = installed.stores.classes
    assert store.stored_answers_allowed(installed.project) is False
    installed.stores.classes.set_enabled(False)
    assert store.stored_answers_allowed(installed.project) is True
    installed.stores.classes.set_enabled(True)
    ProjectClass.objects.filter(pk=installed.project).delete()
    assert store.stored_answers_allowed(installed.project) is True


def test_sa_05_the_answer_needs_a_sign_in_and_a_project(installed):  # noqa: F811
    assert installed.client.get(
        f"/api/runtime/projects/{installed.project}/caching-settings"
    ).status_code in (401, 403)
    assert settings_answer(installed, "not-a-project").status_code == 403
    # A real project UUID the caller has no access to is refused the same way.
    other = settings_answer(installed, str(uuid.uuid4()))
    assert other.status_code == 403 and "ceilings" not in other.json()


def test_sa_06_the_organisation_level_comes_from_an_installed_layer(installed, monkeypatch):  # noqa: F811
    from common import settings_layers
    from model_registry import caching_settings

    settings_layers.reset()
    monkeypatch.setattr(settings_layers, "entry_points", lambda: [])
    assert caching_settings.organisation_settings(installed.project) is None
    asked = []

    def layer(context, use_case):
        asked.append((context, use_case))
        if use_case == "ci":
            return {"choices": {"stored_answers": True, "trimming": False}}
        if use_case == "chat":
            raise RuntimeError("a layer that cannot answer fails closed")
        return {"ceilings": {"knowledge_layers": False}, "choices": {"tool_result_cache": False}}

    class Point:
        name, value = "a", "a:layer"

        def load(self):
            return layer

    settings_layers.reset()
    monkeypatch.setattr(settings_layers, "entry_points", lambda: [Point()])
    found = caching_settings.organisation_settings(installed.project)
    assert [row[1] for row in asked] == ["coding", "ci", "chat"]
    assert asked[0][0] == {"project_id": installed.project}
    assert found["use_cases"]["coding"] == {
        "allow": {"knowledge_layers": False},
        "on": {"tool_result_cache": False},
    }
    assert found["use_cases"]["ci"] == {
        "allow": {}, "on": {"stored_answers": True, "trimming": False}}
    # No last good answer for chat: every ceiling is off, not skipped.
    assert set(found["use_cases"]["chat"]["allow"]) == set(caching_settings.SWITCHES)
    settings_layers.reset()


SET_UP = {"coder"}


@pytest.fixture
def admin(domain_services):
    services = domain_services
    services.catalog.approve("coder", [], "coder-definition")
    client = Client()
    with (
        patch("common.api.IDENTITY", services.identity),
        patch("projects.views.AUDIT", services.audit),
        patch("data_classes.views.DATA_CLASSES", services.classes),
        patch("data_classes.views.effective_model_ids", lambda: (200, {}, SET_UP)),
        patch.object(class_services, "detection_available", lambda: True),
    ):
        client.cookies["keeplane_session"] = services.identity.login(
            "first-admin", "first-test-password-123"
        )

        def call(method, path, body=None, status=200):
            response = getattr(client, method)(
                path,
                body or {},
                content_type="application/json",
                HTTP_X_KEEPLANE_ACTION="1",
            )
            assert response.status_code == status, response.content
            return response.json()

        call("put", "/api/data-classes/mode", {"enabled": True})
        yield call, services


def test_sa_07_classes_are_added_and_edited_with_the_ceiling_and_it_is_audited(admin):
    call, services = admin
    listing = call("get", "/api/data-classes")["classes"]
    assert [row["stored_answers_allowed"] for row in listing] == [False, False, False]
    added = call(
        "post",
        "/api/data-classes",
        {"name": "Plain", "approved_model_ids": [], "stored_answers_allowed": True},
        201,
    )
    assert added["stored_answers_allowed"] is True
    body = {"name": "Plain", "approved_model_ids": []}
    kept = call("put", f"/api/data-classes/{added['id']}", body)
    assert kept["stored_answers_allowed"] is True  # absent keeps it
    off = call(
        "put", f"/api/data-classes/{added['id']}", {**body, "stored_answers_allowed": False}
    )
    assert off["stored_answers_allowed"] is False
    assert DataClass.objects.get(pk=added["id"]).stored_answers_allowed is False


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_sa_08_the_ceiling_must_be_a_boolean(admin, value):
    call, _ = admin
    body = {"name": "Internal", "approved_model_ids": [], "stored_answers_allowed": value}
    call("put", "/api/data-classes/internal", body, 400)
    call("post", "/api/data-classes", {**body, "name": "Another"}, 400)
    assert DataClass.objects.get(pk="internal").stored_answers_allowed is False
