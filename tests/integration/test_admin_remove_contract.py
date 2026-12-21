# ruff: noqa: F811
"""The four Remove buttons send what the server accepts.

The headers and body are read from components/admin-ui/src/app/api.ts (the `sendRemoval`
helper every Remove button uses) and sent as DELETE to each route. The server needs
the action header, a JSON content type and a trusted origin, so a request with no
body or content type is refused; this test fails if either side changes alone.
"""

import json
import re
from pathlib import Path

import pytest
from tests.integration.test_provider_connections import (  # noqa: F401
    ADDRESS,
    KEY,
    add_connection,
    add_model,
    http,
    setup,
)
from web_access.models import ApprovedDestination

API = (Path(__file__).parents[2] / "components/admin-ui/src/app/api.ts").read_text()


def sent_by_remove():
    """(content type, action header, body) written in the UI's `sendRemoval` helper."""
    helper = re.search(r"export function sendRemoval<.*?\n}\n", API, re.S).group(0)
    assert "method: 'DELETE'" in helper
    content_type = re.search(r"'Content-Type': '([^']+)'", helper).group(1)
    action = re.search(r"'X-Keeplane-Action': '([^']+)'", helper).group(1)
    body = re.search(r"body: '([^']*)'", helper).group(1)
    assert json.loads(body) == {}
    return content_type, action, body


@pytest.fixture
def routes(http, setup, monkeypatch):
    """The four removal paths, each with something real behind it."""
    from data_classes import views as class_views

    monkeypatch.setattr(class_views, "DATA_CLASSES", setup.stores.classes)
    monkeypatch.setattr("web_access.views.AUDIT", setup.stores.audit)
    setup.stores.classes.set_enabled(True)
    cls = setup.stores.classes.add({"name": "Restricted", "approved_model_ids": []}, set())

    def make():
        spare = add_connection(setup, name="Spare", key=KEY)[1]
        used = add_connection(setup, name="Used", key=KEY)[1]
        add_model(setup, used["id"], "ergo", "a/b")
        dest = ApprovedDestination.objects.create(host="docs.example.test", created_by="t")
        return [
            f"/api/data-classes/{cls['id']}",
            "/api/models/ergo/setup",
            f"/api/connections/{spare['id']}",
            f"/api/web/destinations/{dest.pk}",
        ]

    return http.admin, make


def test_arc_01_the_request_the_buttons_send_is_accepted_on_each_route(routes):
    admin, make = routes
    content_type, action, body = sent_by_remove()
    for path in make():
        answer = admin.delete(
            path, body, content_type=content_type, HTTP_X_KEEPLANE_ACTION=action
        )
        assert answer.status_code == 200, (path, answer.status_code, answer.content)


def test_arc_02_the_old_request_with_only_the_action_header_is_refused(routes):
    admin, make = routes
    _, action, _ = sent_by_remove()
    for path in make():
        old = admin.delete(path, HTTP_X_KEEPLANE_ACTION=action)
        assert old.status_code == 403, path
        assert old.json()["error"] == "Changes require Keeplane's admin UI"
    # nothing was removed by the refused requests
    assert ApprovedDestination.objects.count() == 1


def test_arc_03_a_foreign_origin_is_still_refused(routes):
    admin, make = routes
    content_type, action, body = sent_by_remove()
    for path in make():
        answer = admin.delete(
            path, body, content_type=content_type, HTTP_X_KEEPLANE_ACTION=action,
            HTTP_ORIGIN="https://evil.test",
        )
        assert answer.status_code == 403, path
    assert ApprovedDestination.objects.count() == 1
