"""A header the gateway reads more than once never picks a value for the app.

From gateway 1.7 a request header sent twice reaches a callback body as a list.
The app reads one such header from a callback body, the project; the other
headers a callback uses (the developer's Bearer value, the gateway's private
credential) reach the app as HTTP headers. A list of one value is that value;
a list of two or more, an empty list or a nested one is refused with a client
error, never a crash and never "the first wins".
"""

import json

import pytest

from tests.integration.test_installed_runtime import send as installed_send

pytest_plugins = ("tests.integration.test_installed_runtime",)

OTHER = "00000000-0000-4000-8000-00000000abcd"
STAGES = ("authorize", "entry", "selected")
DENIED = (400, 401, 403)


def check(f, stage, **changes):
    """One callback stage, as the gateway sends it; any exception fails the test."""
    if stage == "authorize":
        body = {"project_id": f.project, "model_id": "private", **changes}
        return f.client.post(
            "/internal/runtime/authorize",
            data=json.dumps(body),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + f.token,
            HTTP_X_KEEPLANE_GATEWAY_CREDENTIAL=f.key,
        )
    return installed_send(f, stage == "selected", **changes)


def lists(f):
    return {
        "two-different": [f.project, OTHER],
        "two-different-reversed": [OTHER, f.project],
        "same-twice": [f.project, f.project],
        "three": [f.project, OTHER, f.project],
        "empty": [],
        "nested": [[f.project]],
        "list-of-objects": [{"id": f.project}],
        "list-of-numbers": [1],
    }


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize(
    "shape",
    [
        "two-different",
        "two-different-reversed",
        "same-twice",
        "three",
        "empty",
        "nested",
        "list-of-objects",
        "list-of-numbers",
    ],
)
def test_project_header_arriving_as_a_list_is_refused_not_picked(
    installed, stage, shape
):
    response = check(installed, stage, project_id=lists(installed)[shape])
    assert response.status_code in DENIED
    assert response.status_code != 200
    # Nothing was decided for either value: no actor, project or model comes back.
    assert not {"actor_id", "project_id"} & set(response.json())


@pytest.mark.parametrize("stage", STAGES)
def test_project_header_arriving_as_a_one_element_list_is_that_value(installed, stage):
    plain = check(installed, stage)
    single = check(installed, stage, project_id=[installed.project])
    assert plain.status_code == single.status_code == 200
    assert single.json() == plain.json()
    assert single.json()["project_id"] == installed.project


@pytest.mark.parametrize("stage", STAGES)
def test_one_element_list_of_another_project_gets_that_projects_decision(
    installed, stage
):
    unknown = check(installed, stage, project_id=[OTHER])
    assert unknown.status_code in DENIED
    assert unknown.json() == check(installed, stage, project_id=OTHER).json()


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("model", [["private"], ["private", "private"], []])
def test_model_arriving_as_a_list_is_refused(installed, stage, model):
    """The model comes from the request body; a list there is never unwrapped."""
    response = check(installed, stage, model_id=model)
    assert response.status_code == 400
    assert not {"actor_id", "model_id"} & set(response.json())


@pytest.mark.parametrize("stage", STAGES)
def test_other_headers_in_the_body_are_not_accepted(installed, stage):
    """Only the fields the gateway fills in are read; a list cannot add a field."""
    response = check(installed, stage, authorization=["Bearer x", "Bearer y"])
    assert response.status_code == 400


def second_token(f):
    f.stores.identity.create_user(
        {"username": "second-developer", "role": "developer", "password": "second-password"}
    )
    return f.stores.identity.login("second-developer", "second-password")


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("separator", [", ", ",", " ", "\t", ",  "])
@pytest.mark.parametrize("order", ["first-then-second", "second-then-first"])
def test_two_bearer_values_cannot_authenticate_as_either(
    installed, stage, separator, order
):
    first, second = installed.token, second_token(installed)
    assert first != second
    pair = (first, second) if order == "first-then-second" else (second, first)
    joined = separator.join("Bearer " + value for value in pair)
    both = [joined, "Bearer " + separator.join(pair)]
    for header in both:
        body = {"project_id": installed.project, "model_id": "private"}
        if stage == "authorize":
            path = "/internal/runtime/authorize"
        else:
            path = "/internal/runtime/installed/" + stage
            if stage == "selected":
                body["definition_fingerprint"] = installed.fp
        response = installed.client.post(
            path,
            data=json.dumps(body),
            content_type="application/json",
            HTTP_AUTHORIZATION=header,
            HTTP_X_KEEPLANE_GATEWAY_CREDENTIAL=installed.key,
        )
        assert response.status_code == 401
        assert not {"actor_id", "project_id"} & set(response.json())
        assert first not in response.content.decode()
        assert second not in response.content.decode()


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize("joined", ["{k}, {k}", "{k},{k}", "{k} {k}", "{k}, other"])
def test_private_credential_sent_twice_is_refused(installed, stage, joined):
    body = {"project_id": installed.project, "model_id": "private"}
    path = "/internal/runtime/authorize"
    if stage != "authorize":
        path = "/internal/runtime/installed/" + stage
        if stage == "selected":
            body["definition_fingerprint"] = installed.fp
    response = installed.client.post(
        path,
        data=json.dumps(body),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer " + installed.token,
        HTTP_X_KEEPLANE_GATEWAY_CREDENTIAL=joined.format(k=installed.key),
    )
    assert response.status_code == 403
    assert installed.key not in response.content.decode()



@pytest.mark.parametrize("stage", ["entry", "selected"])
def test_a_check_without_the_bearer_value_is_refused(installed, stage):
    """On gateway 1.8.1 a header sent twice is passed to the entry check as its
    first value and to the final check not at all. The final check, run before
    every try, then refuses on its own: no request is sent to a model on the
    strength of the entry check alone."""
    body = {"project_id": installed.project, "model_id": "private"}
    if stage == "selected":
        body["definition_fingerprint"] = installed.fp
    response = installed.client.post(
        "/internal/runtime/installed/" + stage,
        data=json.dumps(body),
        content_type="application/json",
        HTTP_X_KEEPLANE_GATEWAY_CREDENTIAL=installed.key,
    )
    assert response.status_code == 401
    assert not {"actor_id", "project_id"} & set(response.json())
