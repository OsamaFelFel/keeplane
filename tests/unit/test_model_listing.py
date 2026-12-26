"""Contract checks for the small model-listing use case and gateway read adapter."""

import json
from io import BytesIO
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import urlopen

sys.path.insert(
    0, str(Path(__file__).resolve().parents[2] / "components/control-plane")
)

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory

from integrations.gateway.agentgateway import adapter
from integrations.gateway.agentgateway.adapter import AgentgatewayModelAdapter
from integrations.gateway.agentgateway.strategy import AgentgatewayGateway
from model_registry import views
from model_registry.fingerprints import fingerprint
from model_registry.listing import list_models
from model_registry.management.commands import check_gateway_store


RESOURCE = {
    "id": "cloud-model",
    "revision": 1,
    "value": {
        "provider": "openAI",
        "params": {"model": "cloud-upstream"},
        "auth": {"key": {"value": "private-provider-secret"}},
    },
}


class Catalog:
    def __init__(self, approval):
        self.approval = approval

    def get(self, model_id):
        return self.approval if model_id == "cloud-model" else None


def listed(resources, catalog):
    return list_models(
        lambda: (200, {"data": [{"id": "cloud-model"}, {"id": "outside-model"}]}),
        lambda: (200, {"resources": resources}),
        catalog,
        None,
        set(),
    )


class ModelListingTests(unittest.TestCase):
    def test_ml_01_approved_and_outside_without_secrets(self):
        approval = {
            "gateway_fingerprint": fingerprint("cloud-model", [RESOURCE]),
            "key_choice": "shared",
            "approved_classes": ["Public"],
            "owned_by_keeplane": True,
        }
        status, result = listed([RESOURCE], Catalog(approval))
        self.assertEqual(status, 200)
        managed, outside = result["models"]
        self.assertEqual(
            (
                managed["provider"],
                managed["approved"],
                managed["key_choice"],
                managed["approved_classes"],
            ),
            ("OpenAI", True, "shared", ["Public"]),
        )
        self.assertEqual((outside["approved"], outside["kind"]), (False, "unknown"))
        self.assertNotIn("private-provider-secret", json.dumps(result))

    def test_ml_02_changed_revision_revokes_approval(self):
        approval = {
            "gateway_fingerprint": fingerprint("cloud-model", [RESOURCE]),
            "key_choice": "shared",
            "approved_classes": ["Public"],
            "owned_by_keeplane": True,
        }
        changed = dict(RESOURCE, revision=2)
        _, result = listed([changed], Catalog(approval))
        self.assertEqual(result["models"][0]["approved"], False)
        self.assertIsNone(result["models"][0]["key_choice"])

    def test_ml_03_gateway_failures_do_not_return_partial_lists(self):
        for failed in ("models", "resources"):
            reads = []

            def get_models():
                reads.append("models")
                return (
                    (503, {"error": "Gateway unavailable"})
                    if failed == "models"
                    else (200, {"data": []})
                )

            def get_resources():
                reads.append("resources")
                return 503, {"error": "Gateway unavailable"}

            status, result = list_models(
                get_models, get_resources, Catalog(None), None, set()
            )
            self.assertEqual((status, result), (503, {"error": "Gateway unavailable"}))
            self.assertEqual(
                reads, ["models"] if failed == "models" else ["models", "resources"]
            )

    def test_ml_04_runtime_and_admin_keys_are_separate(self):
        seen = []

        class Reply(BytesIO):
            status = 200

        def read(request, timeout):
            path = request.full_url.split("127.0.0.1", 1)[-1]
            seen.append((path, request.get_header("Authorization")))
            if (
                path.startswith("/api/")
                and len([p for p, _ in seen if p.startswith("/api/")]) == 1
            ):
                raise HTTPError(
                    request.full_url,
                    500,
                    "temporary",
                    {},
                    BytesIO(b'{"error":"temporary"}'),
                )
            data = {"data": []} if path == "/v1/models" else {"resources": []}
            return Reply(json.dumps(data).encode())

        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / "runtime"
            admin = Path(directory) / "admin"
            runtime.write_text("runtime-fixture")
            admin.write_text("admin-fixture")
            with patch("integrations.gateway.agentgateway.adapter.urlopen", read):
                reader = AgentgatewayModelAdapter("http://127.0.0.1", runtime, admin)
                self.assertEqual(reader.models()[0], 200)
                self.assertEqual(reader.resources()[0], 200)
        self.assertEqual(
            seen,
            [
                ("/v1/models", "Bearer runtime-fixture"),
                ("/api/config/resources/llm.model", "Bearer admin-fixture"),
                ("/api/config/resources/llm.model", "Bearer admin-fixture"),
            ],
        )

    def test_ml_05_allowed_runner_classification(self):
        resource = {
            "id": "local-model",
            "revision": 1,
            "value": {
                "provider": "openAICompatible",
                "params": {
                    "baseUrl": "http://custom-runner:8080/v1",
                    "model": "served",
                },
            },
        }
        status, result = list_models(
            lambda: (200, {"data": [{"id": "local-model"}]}),
            lambda: (200, {"resources": [resource]}),
            Catalog(None),
            None,
            {"http://custom-runner:8080"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            (result["models"][0]["provider"], result["models"][0]["kind"]),
            ("Local runner", "real-local"),
        )


def dropping_server(ending, error_read):
    """A gateway that reads each request and then drops or stalls the connection."""
    listener = socket.create_server(("127.0.0.1", 0))
    seen = []

    def serve():
        while True:
            try:
                connection = listener.accept()[0]
            except OSError:
                return
            with connection:
                request = b""
                while b"\r\n\r\n" not in request:
                    request += connection.recv(4096)
                seen.append(request.split(b" ", 2)[1].decode())
                if ending == "reset":
                    connection.setsockopt(
                        socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                    )
                elif ending != "no answer":
                    status = b"500 Error" if "error" in ending else b"200 OK"
                    connection.sendall(
                        b"HTTP/1.1 " + status + b"\r\nContent-Length: 100\r\n\r\n{"
                    )
                if ending == "reset error":
                    # Only once the client has the status, so its body read fails.
                    error_read.wait(5)
                    error_read.clear()
                    connection.setsockopt(
                        socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                    )
                elif ending == "stalled error":
                    connection.settimeout(10)
                    connection.recv(1)  # returns when the client gives up

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    return listener, seen


@pytest.mark.parametrize(
    "ending",
    [
        "no answer",
        "reset",
        "partial answer",
        "partial error",
        "reset error",
        "stalled error",
    ],
)
def test_ml_06_a_dropped_connection_reads_as_gateway_unavailable(ending, monkeypatch):
    error_read = threading.Event()

    def read(request, timeout, **options):
        try:
            limit = 0.5 if ending == "stalled error" else timeout
            return urlopen(request, timeout=limit, **options)
        except HTTPError:
            error_read.set()
            raise

    monkeypatch.setattr(adapter, "urlopen", read)
    listener, seen = dropping_server(ending, error_read)
    with listener:
        gateway = AgentgatewayGateway(
            f"http://127.0.0.1:{listener.getsockname()[1]}", "", ""
        )
        monkeypatch.setattr(check_gateway_store, "MODEL_GATEWAY", gateway)
        monkeypatch.setattr(views, "MODEL_GATEWAY", gateway)
        monkeypatch.setattr(views, "admin", lambda request: (SimpleNamespace(), None))
        with pytest.raises(CommandError) as stopped:
            call_command("check_gateway_store")
        assert str(stopped.value) == check_gateway_store.UNREADABLE
        response = views.models(RequestFactory().get("/api/models"))
        assert response.status_code == 503
        assert response.data == {"error": "Gateway unavailable"}
        listener.shutdown(socket.SHUT_RDWR)
    assert seen[0] == "/api/config/resources" and len(seen) >= 2


if __name__ == "__main__":
    unittest.main(verbosity=2)
