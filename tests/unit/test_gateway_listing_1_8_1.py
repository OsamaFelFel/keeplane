"""The gateway's resource listings, as 1.8.1 serves them, read as the app expects.

From gateway 1.7 a listing also names what the gateway's configuration file
defines (`"source": "file"`, no revision). The enroller refuses a listing with a
row of another kind, and the per-copy read-back expects a file-owned model to be
absent, so the adapter leaves those rows out and passes everything else on.
"""

from copy import deepcopy

import pytest
from integrations.gateway.adapter import AgentgatewayModelAdapter, stored_rows

MODEL = {"name": "m", "provider": "openAI", "params": {"model": "upstream"}}
FILE_ROWS = [
    {"kind": "llm.model", "id": "local-fixture", "source": "file", "value": MODEL},
    {"kind": "llm.apiKey", "id": "@index:0", "source": "file", "value": {}},
    {"kind": "llm.policy", "id": "apiKey", "source": "file", "value": {}},
    {"kind": "traffic.gateway", "id": "default", "source": "file", "value": {}},
    {"kind": "traffic.route", "id": "keeplane-applied-state", "source": "file", "value": {}},
    {"kind": "ui.policy", "id": "apiKey", "source": "file", "value": {}},
]
STORED = [
    {"kind": "llm.model", "id": name, "source": "database", "revision": 1, "value": MODEL}
    for name in ("an-haiku", "cu-mock")
]
EARLIER = [
    {key: value for key, value in row.items() if key != "source"} for row in STORED
]


@pytest.mark.parametrize("path", ["/api/config/resources", "/api/config/resources/llm.model"])
def test_file_rows_are_left_out_of_both_listings(path):
    body = {"resources": FILE_ROWS[:1] + STORED + FILE_ROWS[1:]}
    assert stored_rows(path, "GET", 200, body) == {"resources": STORED}


@pytest.mark.parametrize("path", ["/api/config/resources", "/api/config/resources/llm.model"])
def test_a_listing_from_the_earlier_gateway_is_unchanged(path):
    body = {"resources": deepcopy(EARLIER), "total": 2}
    assert stored_rows(path, "GET", 200, body) == body


@pytest.mark.parametrize(
    "case",
    ["other-path", "write", "error", "not-a-listing", "no-list", "row-not-a-dict"],
)
def test_nothing_else_is_touched(case):
    path, method, status = "/api/config/resources/llm.model", "GET", 200
    body = {"resources": FILE_ROWS + STORED}
    if case == "other-path":
        path = "/api/config/effective"
    elif case == "write":
        method = "PUT"
    elif case == "error":
        status = 503
    elif case == "not-a-listing":
        body = ["x"]
    elif case == "no-list":
        body = {"resources": "x"}
    else:
        body = {"resources": ["text", *STORED]}
    assert stored_rows(path, method, status, body) == body


def test_the_adapter_applies_it_to_what_the_gateway_returns(monkeypatch):
    served = {"resources": FILE_ROWS + STORED}
    calls = []

    def fake(self, path, body=None, method=None, connection_retries=0, timeout=120):
        calls.append((path, method))
        return 200, deepcopy(served)

    monkeypatch.setattr(AgentgatewayModelAdapter, "_request", fake)
    adapter = AgentgatewayModelAdapter("http://gateway.invalid", "", "")
    assert adapter.request("/api/config/resources") == (200, {"resources": STORED})
    assert adapter.resources() == (200, {"resources": STORED})
    assert adapter.request("/api/config/effective") == (200, served)
    assert adapter.request(
        "/api/config/resources/llm.model", {"resources": []}, "PUT"
    ) == (200, served)
    assert len(calls) == 4
