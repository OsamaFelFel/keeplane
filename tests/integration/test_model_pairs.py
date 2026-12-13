"""Pairs of an executor and an advisor model: the admin routes and the runtime routes.

Cases: tests/integration/model-pairs-cases.md (PAIR-01 to PAIR-14). Real Django storage
and sign-in; the gateway's model list is a fixed set, and an installed access layer is a
function the tests register.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from accounts import authentication
from common import access_layers
from django.test import Client, override_settings
from model_pairs.models import ModelPair
from model_registry import runtime_views
from model_registry.fingerprints import fingerprint
from model_registry.policy import DjangoModelPolicy
from projects.services import DjangoProjectStore
from accounts.models import User
from data_classes.models import ProjectClass

CLASSES = {
    "strong": ["Confidential", "Public"],
    "cheap": ["Confidential", "Public"],
    "public-only": ["Public"],
    "other": ["Confidential", "Public"],
}


@pytest.fixture
def world(domain_services, monkeypatch):
    stores, password = domain_services, "pairs-test-password"
    developer = stores.identity.create_user(
        {"username": "pair-developer", "role": "developer", "password": password}
    )
    token = stores.identity.login(developer["username"], password)
    project = str(uuid.uuid4())
    DjangoProjectStore().register_use(
        User.objects.get(username="first-admin").pk, project, "Pairs"
    )
    stores.classes.set_enabled(True)
    ProjectClass.objects.create(project_id=project, data_class_id="confidential")
    resources = [{"id": name, "revision": 1} for name in CLASSES]
    for name, classes in CLASSES.items():
        stores.catalog.approve(name, classes, fingerprint(name, resources))
    state = SimpleNamespace(status=200, layers=[])
    gateway = SimpleNamespace(
        models=lambda: (state.status, {"data": [{"id": r["id"]} for r in resources]}),
        resources=lambda: (state.status, {"resources": resources}),
    )
    monkeypatch.setattr(authentication, "IDENTITY", stores.identity)
    monkeypatch.setattr(
        runtime_views, "model_policy", lambda: DjangoModelPolicy(gateway)
    )
    # Installed layers are functions the test adds: ``state.layers`` holds them.
    monkeypatch.setattr(
        access_layers, "installed", lambda: [("test", fn) for fn in state.layers]
    )
    admin = Client()
    with (
        override_settings(ALLOWED_HOSTS=["testserver"]),
        patch("common.api.IDENTITY", stores.identity),
        patch("model_pairs.views.AUDIT", stores.audit),
    ):
        admin.cookies["keeplane_session"] = stores.identity.login(
            "first-admin", "first-test-password-123"
        )

        def call(method, path, body=None, status=200, client=admin):
            response = getattr(client, method)(
                path,
                body or {},
                content_type="application/json",
                HTTP_X_KEEPLANE_ACTION="1",
            )
            assert response.status_code == status, response.content
            return response.json() if response.content else None

        yield SimpleNamespace(
            call=call,
            admin=admin,
            developer=Client(),
            developer_id=str(developer["id"]),
            token=token,
            project=project,
            state=state,
            stores=stores,
        )


def start(world, name, status=200):
    response = world.developer.post(
        f"/api/runtime/projects/{world.project}/pair-start",
        {"name": name},
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer " + world.token,
    )
    assert response.status_code == status, response.content
    return response.json()


def listing(world):
    response = world.developer.get(
        f"/api/runtime/projects/{world.project}/pairs",
        HTTP_AUTHORIZATION="Bearer " + world.token,
    )
    assert response.status_code == 200, response.content
    return [row["name"] for row in response.json()["pairs"]]


def add(world, name, executor="cheap", advisor="strong", **more):
    return world.call(
        "post",
        "/api/pairs",
        {"name": name, "executor_model": executor, "advisor_model": advisor, **more},
        201,
    )


# PAIR-01 Any two approved models make a pair; the limit defaults to 4; it is listed,
# read, changed and removed by name.
def test_pair_01_an_admin_sets_a_pair(world):
    row = add(world, "cheap-with-strong")
    assert row["advice_limit"] == 4
    assert row["created_by"] == "first-admin"
    assert world.call("get", "/api/pairs")["pairs"][0]["name"] == "cheap-with-strong"
    assert world.call("get", "/api/pairs/cheap-with-strong")["advisor_model"] == "strong"
    changed = world.call(
        "patch", "/api/pairs/cheap-with-strong", {"advice_limit": 7, "advisor_model": "other"}
    )
    assert (changed["advice_limit"], changed["advisor_model"]) == (7, "other")
    world.call("delete", "/api/pairs/cheap-with-strong", status=204)
    assert world.call("get", "/api/pairs")["pairs"] == []
    world.call("get", "/api/pairs/cheap-with-strong", status=404)


# PAIR-02 A pair with the same model twice, an unknown model, a bad name or a limit
# outside 1 to 20 is refused, and so is a name that exists.
@pytest.mark.parametrize(
    "body, status",
    [
        ({"executor_model": "cheap", "advisor_model": "cheap"}, 400),
        ({"executor_model": "cheap", "advisor_model": "ghost"}, 400),
        ({"executor_model": "cheap", "advisor_model": "strong", "advice_limit": 0}, 400),
        ({"executor_model": "cheap", "advisor_model": "strong", "advice_limit": 21}, 400),
        ({"executor_model": "cheap", "advisor_model": "strong", "advice_limit": True}, 400),
        ({"executor_model": "cheap", "advisor_model": "strong", "extra": 1}, 400),
        ({"executor_model": "cheap"}, 400),
    ],
)
def test_pair_02_refused_pairs(world, body, status):
    world.call("post", "/api/pairs", {"name": "p1", **body}, status)
    assert not ModelPair.objects.exists()


def test_pair_02_bad_names_and_duplicates(world):
    for name in ("Bad Name", "", "-x", "a" * 64, 5):
        world.call(
            "post", "/api/pairs",
            {"name": name, "executor_model": "cheap", "advisor_model": "strong"}, 400,
        )
    add(world, "p1")
    world.call(
        "post", "/api/pairs",
        {"name": "p1", "executor_model": "cheap", "advisor_model": "strong"}, 409,
    )
    world.call("patch", "/api/pairs/p1", {"advisor_model": "cheap"}, 400)
    world.call("patch", "/api/pairs/p1", {"name": "p2"}, 400)
    world.call("patch", "/api/pairs/p1", {}, 400)


# PAIR-03 Only an admin changes pairs, and only with the admin UI's header.
def test_pair_03_admin_only(world):
    add(world, "p1")
    anonymous = Client()
    assert anonymous.get("/api/pairs").status_code == 401
    assert world.admin.post(
        "/api/pairs", {"name": "p2", "executor_model": "cheap", "advisor_model": "strong"},
        content_type="application/json",
    ).status_code == 403
    developer = Client()
    developer.cookies["keeplane_session"] = world.token
    assert developer.get("/api/pairs").status_code == 403


# PAIR-04 A developer is offered the pairs whose two models are both allowed for the
# project and its class, and may start any of them.
def test_pair_04_both_models_allowed(world):
    add(world, "a-pair")
    add(world, "b-pair", advisor="public-only")  # not approved for Confidential
    assert listing(world) == ["a-pair"]
    answer = start(world, "a-pair")
    assert (answer["name"], answer["executor"], answer["advisor"]) == (
        "a-pair", "cheap", "strong"
    )
    assert answer["advice_limit"] == 4 and answer["note"] is None


# PAIR-05 An advisor the class does not allow refuses the task, with the reason.
def test_pair_05_advisor_not_allowed_by_class(world):
    add(world, "p1", advisor="public-only")
    refused = start(world, "p1", 403)["error"]
    assert "advisor public-only is not allowed for this project" in refused
    assert refused.endswith("Nothing was sent.")
    add(world, "p2", executor="public-only", advisor="strong")
    assert "executor public-only" in start(world, "p2", 403)["error"]
    world.stores.classes.set_enabled(False)
    assert listing(world) == ["p1", "p2"]


# PAIR-06 Unknown pair, malformed requests and unknown projects are refused.
def test_pair_06_bad_requests(world):
    assert "no pair" in start(world, "ghost", 403)["error"]
    for body in ({}, {"name": 5}, {"name": "x", "more": 1}, {"name": ""}):
        response = world.developer.post(
            f"/api/runtime/projects/{world.project}/pair-start", body,
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + world.token,
        )
        assert response.status_code == 400
    other = world.developer.post(
        f"/api/runtime/projects/{uuid.uuid4()}/pair-start", {"name": "x"},
        content_type="application/json", HTTP_AUTHORIZATION="Bearer " + world.token,
    )
    assert other.status_code == 403
    assert world.developer.post(
        f"/api/runtime/projects/{world.project}/pair-start", {"name": "x"},
        content_type="application/json",
    ).status_code == 401


# PAIR-07 A gateway that does not answer is a 503 that says so.
def test_pair_07_gateway_down(world):
    add(world, "p1")
    world.state.status = 503
    response = world.developer.get(
        f"/api/runtime/projects/{world.project}/pairs",
        HTTP_AUTHORIZATION="Bearer " + world.token,
    )
    assert response.status_code == 503
    assert response.json()["code"] == "gateway_unreachable"


# PAIR-08 An installed policy that removes a model removes it from a pair too, and its
# reason is in the refusal.
def test_pair_08_models_layer_narrows_pairs(world):
    add(world, "p1")

    def drop_strong(context, kind, offered):
        if kind != "models":
            return offered
        return [m for m in offered if m != "strong"], {"strong": "needs sign-off"}

    world.state.layers = [drop_strong]
    assert listing(world) == []
    refused = start(world, "p1", 403)["error"]
    assert "advisor strong is not allowed by an installed policy: needs sign-off" in refused


# PAIR-09 The layer for pairs: a pair left out is replaced by the first pair left in
# (name order), and the answer says so; none left refuses with the reason.
def test_pair_09_pair_layer_narrows(world):
    for name in ("a-pair", "b-pair", "c-pair"):
        add(world, name)
    seen = []

    def only_c(context, kind, offered):
        if kind == "model_pairs":
            seen.append((context, list(offered)))
            return [n for n in offered if n == "c-pair"], {"a-pair": "not on the list"}
        return offered

    world.state.layers = [only_c]
    assert listing(world) == ["c-pair"]
    assert seen[-1][0] == {"project_id": world.project, "user_id": world.developer_id}
    assert seen[-1][1] == ["a-pair", "b-pair", "c-pair"]
    answer = start(world, "a-pair")
    assert answer["name"] == "c-pair" and answer["requested"] == "a-pair"
    assert "a-pair isn't available to you" in answer["note"]
    assert start(world, "c-pair")["note"] is None

    def none_left(context, kind, offered):
        if kind == "model_pairs":
            return [], {"a-pair": "not on the list"}
        return offered

    world.state.layers = [none_left]
    refused = start(world, "a-pair", 403)["error"]
    assert "not on the list" in refused and "nothing was sent" in refused


# PAIR-10 The role layers: a model that may not be the executor or the advisor makes
# the pair unusable, with the reason; the pair is not swapped for another.
def test_pair_10_roles(world):
    add(world, "a-pair")
    add(world, "b-pair", executor="other")
    asked = []

    def roles(context, kind, offered):
        asked.append((kind, list(offered)))
        if kind == "role:executor":
            return [m for m in offered if m != "cheap"], {"cheap": "no passing result"}
        return offered

    world.state.layers = [roles]
    assert listing(world) == ["b-pair"]
    refused = start(world, "a-pair", 403)["error"]
    assert refused.startswith("The executor cheap may not hold that role: no passing result")
    assert start(world, "b-pair")["executor"] == "other"
    assert ("role:advisor", ["strong"]) in asked


# PAIR-11 When an admin sets a pair, the role layers are asked for the models and a
# refusal is shown, with the layer's reason; unchanged models are not asked again.
def test_pair_11_admin_roles(world):
    add(world, "a-pair")
    asked = []

    def roles(context, kind, offered):
        asked.append((context["user_id"], kind, list(offered)))
        if kind == "role:advisor" and offered == ["other"]:
            return [], {"other": "needs a passing result"}
        return offered

    world.state.layers = [roles]
    body = world.call("patch", "/api/pairs/a-pair", {"advisor_model": "other"}, 403)
    assert body["error"] == "other may not be the advisor: needs a passing result."
    assert ModelPair.objects.get(name="a-pair").advisor_model == "strong"
    world.call("patch", "/api/pairs/a-pair", {"advice_limit": 2})
    assert all(kind != "role:executor" or offered != ["cheap"] for _, kind, offered in asked[-1:])
    world.call(
        "post", "/api/pairs",
        {"name": "b", "executor_model": "cheap", "advisor_model": "other"}, 403,
    )
    assert not ModelPair.objects.filter(name="b").exists()


# PAIR-12 A layer that fails closes the pair: nothing is offered.
def test_pair_12_failing_layer_fails_closed(world):
    add(world, "a-pair")

    def broken(context, kind, offered):
        raise RuntimeError("secret detail")

    world.state.layers = [broken]
    assert listing(world) == []
    assert "secret detail" not in start(world, "a-pair", 403)["error"]


# PAIR-13 A model that was removed leaves its pair unusable, not broken.
def test_pair_13_removed_model(world):
    add(world, "a-pair")
    from model_registry.models import ModelApproval

    ModelApproval.objects.filter(pk="strong").delete()
    assert listing(world) == []
    assert "advisor strong" in start(world, "a-pair", 403)["error"]


# PAIR-14 Changes to pairs are written to the audit record when it is on.
def test_pair_14_audit(world):
    from audit.models import AuditOption, AuditRecord

    AuditOption.objects.update_or_create(pk="settings", defaults={"enabled": True})
    add(world, "a-pair")
    world.call("patch", "/api/pairs/a-pair", {"advice_limit": 3})
    world.call("delete", "/api/pairs/a-pair", status=204)
    texts = [r.description for r in AuditRecord.objects.filter(kind="settings")]
    assert any(t.startswith("Added the pair a-pair") for t in texts)
    assert any(t.startswith("Changed the pair a-pair") for t in texts)
    assert "Removed the pair a-pair" in texts
