"""D108: provider prompt caching is a data class setting, on by default.

Cases: tests/integration/prompt-caching-cases.md. Real Django storage and
sign-in; the gateway and the guard declaration are the same fakes the installed
runtime tests use.
"""

from unittest.mock import patch

import pytest
from data_classes import services as class_services
from data_classes.models import DataClass, ProjectClass
from django.test import Client
from model_registry import runtime_callback, runtime_views
from model_registry.authorization import DjangoModelAuthorization
from model_registry.models import ModelApproval

from tests.integration.test_installed_runtime import installed, send  # noqa: F401

pytest_plugins = ("tests.integration.test_installed_runtime",)

OFF = "Provider prompt caching is turned off for this project's data class"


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


def test_pc_01_the_default_is_on_and_the_database_default_is_too():
    field = DataClass._meta.get_field("prompt_caching")
    assert field.default is True and field.db_default is True


def test_pc_02_a_request_with_breakpoints_is_allowed_by_default(installed):  # noqa: F811
    assert send(installed, prompt_cache=True).status_code == 200
    assert send(installed, prompt_cache=False).status_code == 200
    assert send(installed).status_code == 200  # the field is optional


def test_pc_03_a_class_that_turned_it_off_refuses_breakpoints(installed):  # noqa: F811
    turn_off()
    refused = send(installed, prompt_cache=True)
    assert refused.status_code == 403 and OFF in refused.json()["error"]
    # A request with no breakpoints is not affected.
    assert send(installed, prompt_cache=False).status_code == 200
    assert send(installed).status_code == 200


def test_pc_04_only_the_projects_own_class_counts(installed):  # noqa: F811
    turn_off("public")
    assert send(installed, prompt_cache=True).status_code == 200


def test_pc_05_with_classes_off_caching_is_allowed(installed):  # noqa: F811
    turn_off()
    installed.stores.classes.set_enabled(False)
    assert send(installed, prompt_cache=True).status_code == 200


def test_pc_06_a_project_with_no_class_is_allowed(installed):  # noqa: F811
    turn_off()
    ProjectClass.objects.filter(pk=installed.project).delete()
    store = installed.stores.classes
    assert store.prompt_caching_allowed(installed.project) is True


def test_pc_07_the_field_must_be_a_boolean_and_only_on_the_entry_check(installed):  # noqa: F811
    assert send(installed, prompt_cache="yes").status_code == 400
    assert send(installed, prompt_cache=1).status_code == 400
    assert send(installed, True, prompt_cache=True).status_code == 400


def test_pc_08_a_held_request_follows_the_class_it_is_handled_as(installed):  # noqa: F811
    turn_off("internal")
    store = installed.stores.classes
    assert store.prompt_caching_allowed(installed.project, "Internal") is False
    assert store.prompt_caching_allowed(installed.project, "Public") is True


def project_answer(f, project=None, model="private", kind=False, window=False):
    query = "" if model is None else "?model_id=" + model
    extra = {"HTTP_KEEPLANE_PROVIDER_KIND": "1"} if kind else {}
    if window:
        extra["HTTP_KEEPLANE_CONTEXT_WINDOW"] = "1"
    return f.client.get(
        f"/api/runtime/projects/{project or f.project}/prompt-caching{query}",
        HTTP_AUTHORIZATION="Bearer " + f.token,
        **extra,
    )


def serve_from(f, provider, model="private"):
    for row in f.resources:
        if row["id"] == model:
            row["value"]["provider"] = provider


def test_pc_09_the_project_answer_follows_the_class(installed):  # noqa: F811
    serve_from(installed, "anthropic")
    assert project_answer(installed).json() == {
        "project_id": installed.project,
        "model_id": "private",
        "prompt_caching": True,
    }
    turn_off()
    assert project_answer(installed).json()["prompt_caching"] is False
    installed.stores.classes.set_enabled(False)
    assert project_answer(installed).json()["prompt_caching"] is True


@pytest.mark.parametrize("provider", ["openAI", "custom", {"custom": {}}])
def test_pc_09b_only_an_anthropic_model_gets_markers(installed, provider):  # noqa: F811
    serve_from(installed, provider)
    assert project_answer(installed).json()["prompt_caching"] is False
    serve_from(installed, "anthropic")
    assert project_answer(installed).json()["prompt_caching"] is True


# ADR 034 section 3: the answer names the provider kind of the model's gateway
# resource, to a CLI that asks; an older CLI's answer keeps its exact shape.
@pytest.mark.parametrize(
    "provider,expected",
    [
        ("anthropic", "anthropic"),
        ("openAI", "openai"),
        ({"custom": {"formats": [{"type": "completions"}]}}, "openai_compatible"),
        ("custom", "other"),
        ("somethingNew", "other"),
        (None, "other"),
    ],
)
def test_pc_09e_the_answer_names_the_provider_kind(installed, provider, expected):  # noqa: F811
    serve_from(installed, provider)
    answer = project_answer(installed, kind=True).json()
    assert answer["provider_kind"] == expected
    assert answer["prompt_caching"] is (expected == "anthropic")
    # A CLI that doesn't ask gets the answer it always got.
    assert set(project_answer(installed).json()) == {
        "project_id",
        "model_id",
        "prompt_caching",
    }


# ADR 034 section 4: the model's context window, from the catalog, only to a CLI that
# asks with its own header; an older CLI's answer keeps its exact shape.
def test_pc_09g_the_answer_says_the_context_window_to_a_cli_that_asks(installed, monkeypatch):  # noqa: F811
    from model_registry.catalog import DjangoModelCatalog

    monkeypatch.setattr(runtime_views, "CATALOG", DjangoModelCatalog(None))
    serve_from(installed, "openAI")
    ModelApproval.objects.filter(pk="private").update(context_tokens=200000)
    asked = project_answer(installed, kind=True, window=True).json()
    assert asked["context_window"] == 200000 and asked["provider_kind"] == "openai"
    assert project_answer(installed, window=True).json()["context_window"] == 200000
    for answer in (project_answer(installed), project_answer(installed, kind=True)):
        assert "context_window" not in answer.json()
    ModelApproval.objects.filter(pk="private").update(context_tokens=None)
    assert project_answer(installed, window=True).json()["context_window"] is None
    unknown = project_answer(installed, model="nothing", window=True).json()
    assert unknown["context_window"] is None


def test_pc_09f_an_unknown_model_is_kind_other(installed):  # noqa: F811
    answer = project_answer(installed, model="nothing", kind=True).json()
    assert (answer["provider_kind"], answer["prompt_caching"]) == ("other", False)


def test_pc_09c_an_unknown_model_gets_none_and_the_model_is_required(installed):  # noqa: F811
    serve_from(installed, "anthropic")
    assert project_answer(installed, model="nothing").json()["prompt_caching"] is False
    assert project_answer(installed, model=None).status_code == 400
    assert project_answer(installed, model="").status_code == 400
    extra = project_answer(installed, model="private")
    assert extra.status_code == 200


def test_pc_09d_an_unreachable_gateway_is_said_so(installed):  # noqa: F811
    installed.state.status = 503
    answer = project_answer(installed)
    assert answer.status_code == 503
    assert answer.json()["code"] == "gateway_unreachable"


def test_pc_10_the_project_answer_needs_a_sign_in_and_a_project(installed):  # noqa: F811
    assert installed.client.get(
        f"/api/runtime/projects/{installed.project}/prompt-caching"
    ).status_code in (401, 403)
    assert project_answer(installed, "not-a-project").status_code == 403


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


def test_pc_11_the_starters_and_a_new_class_start_with_caching_on(admin):
    call, _ = admin
    listing = call("get", "/api/data-classes")["classes"]
    assert [row["prompt_caching"] for row in listing] == [True, True, True]
    added = call(
        "post", "/api/data-classes", {"name": "Plain", "approved_model_ids": []}, 201
    )
    assert added["prompt_caching"] is True


def test_pc_12_a_class_can_be_added_with_caching_off_and_is_audited(admin):
    call, services = admin
    added = call(
        "post",
        "/api/data-classes",
        {"name": "Secret", "approved_model_ids": [], "prompt_caching": False},
        201,
    )
    assert added["prompt_caching"] is False
    assert DataClass.objects.get(pk=added["id"]).prompt_caching is False


def test_pc_13_editing_sets_caching_and_an_edit_without_it_keeps_it(admin):
    call, _ = admin
    body = {"name": "Internal", "approved_model_ids": []}
    edited = call(
        "put", "/api/data-classes/internal", {**body, "prompt_caching": False}
    )
    assert edited["prompt_caching"] is False
    kept = call("put", "/api/data-classes/internal", body)
    assert kept["prompt_caching"] is False
    rows = {row["id"]: row for row in call("get", "/api/data-classes")["classes"]}
    assert rows["internal"]["prompt_caching"] is False
    assert rows["public"]["prompt_caching"] is True
    back = call("put", "/api/data-classes/internal", {**body, "prompt_caching": True})
    assert back["prompt_caching"] is True


@pytest.mark.parametrize("value", ["off", 0, None, "false"])
def test_pc_14_the_setting_must_be_a_boolean(admin, value):
    call, _ = admin
    body = {"name": "Internal", "approved_model_ids": [], "prompt_caching": value}
    call("put", "/api/data-classes/internal", body, 400)
    call("post", "/api/data-classes", {**body, "name": "Another"}, 400)
    assert DataClass.objects.get(pk="internal").prompt_caching is True


def held(monkeypatch):
    """Make the entry check see a request handled as another class; record holds."""
    records = []
    original = DjangoModelAuthorization.authorize

    def authorize(self, *args, **kwargs):
        return {**original(self, *args, **kwargs), "held_class": "Internal"}

    monkeypatch.setattr(DjangoModelAuthorization, "authorize", authorize)
    monkeypatch.setattr(runtime_callback, "held_request", lambda *a: records.append(a))
    return records


def test_pc_15_a_refused_request_records_no_hold(installed, monkeypatch):  # noqa: F811
    records = held(monkeypatch)
    turn_off("internal")  # the class the request is handled as
    assert send(installed, prompt_cache=True).status_code == 403
    assert records == []
    # The same request without markers is allowed, and its hold is recorded.
    assert send(installed, prompt_cache=False).status_code == 200
    assert len(records) == 1
