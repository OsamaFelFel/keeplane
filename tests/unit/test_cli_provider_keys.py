"""Actual HTTP key commands: hidden input, current identity and uncertain writes."""

import io
import json
import sys
import uuid
import warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from components.cli import keeplane, provider_keys
from components.cli.credential_profile import Credential, opened


@pytest.fixture
def api(tmp_path, monkeypatch):
    state = SimpleNamespace(
        actor=str(uuid.uuid4()),
        access="kpc_" + "a" * 43,
        refresh="kpr_" + "r" * 43,
        calls=[],
        model="provider/model ?&=#",
        stored=False,
        account_status=200,
        write_status=200,
        pending=False,
        response_fault=False,
        key_status=None,
        project=str(uuid.uuid4()),
        key_list=[],
        list_response=None,
        write_error=None,
        own_keys=True,
        support_calls=0,
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/api/runtime/provider-keys/support":
                # Counted apart, so the other cases' call lists stay as they were.
                state.support_calls += 1
                if state.own_keys is None:
                    return self.respond(404, {"error": "Not found"})
                return self.respond(200, {"own_keys": state.own_keys})
            state.calls.append((self.command, self.path, dict(self.headers), None))
            if self.path == "/api/runtime/session":
                self.respond(
                    state.account_status,
                    {"id": state.actor, "username": "developer", "role": "developer"},
                )
            elif self.path == f"/api/runtime/projects/{state.project}/provider-keys":
                self.respond(
                    200,
                    state.list_response
                    if state.list_response is not None
                    else {"project_id": state.project, "models": state.key_list},
                )
            else:
                assert parse_qs(urlsplit(self.path).query) == {
                    "model_id": [state.model]
                }
                self.respond(200, self.metadata())

        def do_PUT(self):
            self.mutate(True)

        def do_DELETE(self):
            self.mutate(False)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.calls.append((self.command, self.path, dict(self.headers), body))
            assert self.path == "/api/runtime/provider-keys/check"
            assert body == {"model_id": state.model}
            self.respond(state.write_status, self.metadata())

        def mutate(self, stored):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.calls.append((self.command, self.path, dict(self.headers), body))
            assert (
                self.path == "/api/runtime/provider-keys"
                and body["model_id"] == state.model
            )
            if state.write_error:
                return self.respond(state.write_status, {"error": state.write_error})
            state.stored = stored
            self.respond(
                state.write_status,
                {
                    **self.metadata(),
                    **({"extra": "must-not-print"} if state.response_fault else {}),
                },
            )

        def metadata(self):
            return {
                "model_id": state.model,
                "status": state.key_status or ("added" if state.stored else "missing"),
                "cleanup_pending": state.pending,
            }

        def respond(self, status, value):
            raw = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=http.serve_forever, daemon=True)
    thread.start()
    state.issuer, state.profile = (
        f"http://127.0.0.1:{http.server_port}",
        tmp_path / "profile",
    )
    with opened(state.profile, create=True) as profile:
        profile.save(Credential(state.issuer, state.actor, state.access, state.refresh))
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    try:
        yield state
    finally:
        http.shutdown()
        http.server_close()
        thread.join(timeout=3)


def command(api, monkeypatch, action, *extra):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "keeplane",
            "keys",
            action,
            "--profile",
            str(api.profile),
            "--model",
            api.model,
            *extra,
        ],
    )
    return keeplane.main()


def test_kc_01_hidden_key_set_status_remove_and_cleanup_metadata(
    api, monkeypatch, capsys
):
    secret = "synthetic-provider-key-12"
    monkeypatch.setattr(provider_keys.getpass, "getpass", lambda _: secret)
    assert command(api, monkeypatch, "set") == 0
    assert json.loads(capsys.readouterr().out)["status"] == "added"
    api.pending = True
    assert command(api, monkeypatch, "status") == 0
    assert json.loads(capsys.readouterr().out)["cleanup_pending"] is True
    assert command(api, monkeypatch, "remove") == 0
    assert json.loads(capsys.readouterr().out)["status"] == "missing"
    assert api.support_calls == 1
    assert [row[0] for row in api.calls] == [
        "GET",
        "PUT",
        "GET",
        "GET",
        "GET",
        "DELETE",
    ]
    assert api.calls[1][3] == {"model_id": api.model, "key": secret}
    assert api.calls[-1][3] == {"model_id": api.model}
    for _, path, headers, _ in api.calls:
        assert secret not in path + json.dumps(headers)
        assert (
            headers["Authorization"] == "Bearer " + api.access
            and "Cookie" not in headers
        )
    assert all(secret not in p.read_text() for p in api.profile.iterdir())
    output = capsys.readouterr()
    assert secret not in output.out + output.err


@pytest.mark.parametrize("withdrawal", ["actor", "401", "503"])
@pytest.mark.parametrize("action", ["set", "status", "check", "remove"])
def test_recheck_precedes_prompt_and_key_contact(
    api, monkeypatch, capsys, withdrawal, action
):
    def forbidden(_):
        pytest.fail("A withdrawn account must not be prompted for a key")

    monkeypatch.setattr(provider_keys.getpass, "getpass", forbidden)
    if withdrawal == "actor":
        api.actor = str(uuid.uuid4())
    else:
        api.account_status = int(withdrawal)
    assert command(api, monkeypatch, action) == 1
    assert len(api.calls) == 1 and api.calls[0][1] == "/api/runtime/session"
    output = capsys.readouterr()
    assert (
        api.access not in output.out + output.err
        and api.refresh not in output.out + output.err
    )


@pytest.mark.parametrize("action", ["set", "remove"])
@pytest.mark.parametrize("fault", ["503", "response"])
def test_ambiguous_write_is_not_retried_and_status_reconciles(
    api, monkeypatch, capsys, action, fault
):
    monkeypatch.setattr(
        provider_keys.getpass, "getpass", lambda _: "synthetic-provider-key-12"
    )
    api.write_status, api.response_fault = (
        (503, False) if fault == "503" else (200, True)
    )
    assert command(api, monkeypatch, action) == 1
    assert "may have completed" in capsys.readouterr().err
    assert len(api.calls) == 2
    assert command(api, monkeypatch, "status") == 0
    assert json.loads(capsys.readouterr().out)["status"] == (
        "added" if action == "set" else "missing"
    )
    assert sum(row[0] in {"PUT", "DELETE"} for row in api.calls) == 1


def test_kc_02_hidden_input_cannot_fall_back_to_echo(api, monkeypatch, capsys):
    def unavailable(_):
        warnings.warn(
            "hidden input unavailable",
            provider_keys.getpass.GetPassWarning,
            stacklevel=1,
        )
        pytest.fail("GetPassWarning must stop before fallback input")

    monkeypatch.setattr(provider_keys.getpass, "getpass", unavailable)
    assert command(api, monkeypatch, "set") == 1
    assert "hidden" in capsys.readouterr().err and len(api.calls) == 1


@pytest.mark.parametrize("attribute", ["access", "refresh"])
def test_profile_credential_cannot_be_submitted_as_provider_key(
    api, monkeypatch, capsys, attribute
):
    secret = getattr(api, attribute)
    monkeypatch.setattr(provider_keys.getpass, "getpass", lambda _: secret)
    assert command(api, monkeypatch, "set") == 1
    assert len(api.calls) == 1
    output = capsys.readouterr()
    assert secret not in output.out + output.err


def test_explicit_pipe_is_bounded_and_private(api, monkeypatch, capsys):
    secret = b"synthetic-provider-key-12"
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(secret + b"\r\n")))
    assert command(api, monkeypatch, "set", "--key-stdin") == 0
    assert api.calls[-1][3]["key"] == secret.decode()
    assert secret.decode() not in capsys.readouterr().out
    assert all(secret not in p.read_bytes() for p in api.profile.iterdir())


def test_kr_01_check_sends_no_key_and_status_displays_refusal(api, monkeypatch, capsys):
    monkeypatch.setattr(
        provider_keys.getpass,
        "getpass",
        lambda _: pytest.fail("Never prompt for saved key"),
    )
    original = {p.name: p.read_bytes() for p in api.profile.iterdir()}
    api.stored, api.key_status = True, "refused"
    assert command(api, monkeypatch, "check") == 0
    assert json.loads(capsys.readouterr().out)["status"] == "refused"
    assert api.calls[-1][0:2] == ("POST", "/api/runtime/provider-keys/check")
    assert api.calls[-1][3] == {"model_id": api.model}
    assert command(api, monkeypatch, "status") == 0
    assert json.loads(capsys.readouterr().out)["status"] == "refused"
    assert original == {p.name: p.read_bytes() for p in api.profile.iterdir()}


def test_failed_check_is_not_retried_or_reported_as_a_key_replacement(
    api, monkeypatch, capsys
):
    api.write_status = 503
    assert command(api, monkeypatch, "check") == 1
    output = capsys.readouterr()
    assert not output.out and "may have completed" not in output.err
    assert len(api.calls) == 2 and api.calls[-1][0] == "POST"


@pytest.mark.parametrize(
    "raw", [b"x" * 515, b"synthetic\nheader-injection", b"synthetic-key-\xff"]
)
def test_invalid_pipe_never_contacts_key_endpoint(api, monkeypatch, capsys, raw):
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
    assert command(api, monkeypatch, "set", "--key-stdin") == 1
    assert len(api.calls) == 1
    assert "valid provider key" in capsys.readouterr().err


def test_kc_03_customer_run_gateway_refuses_before_the_key_prompt(
    api, monkeypatch, capsys
):
    """Spec 004 D110: `keys set` asks the server first and never prompts for a key."""
    from model_registry.registration import EXISTING_GATEWAY_KEYS

    assert provider_keys.OWN_KEYS_UNSUPPORTED == EXISTING_GATEWAY_KEYS["personal"]
    monkeypatch.setattr(
        provider_keys.getpass,
        "getpass",
        lambda _: pytest.fail("No key prompt on a customer-run gateway"),
    )
    api.own_keys = False
    assert command(api, monkeypatch, "set") == 1
    output = capsys.readouterr()
    assert output.err.strip() == (
        "Keeplane can't use developers' own keys with this installation's gateway, "
        f"so your key for {api.model} wasn't saved. Ask your Keeplane admin which "
        "models you can use."
    )
    assert output.out == ""
    assert [row[1] for row in api.calls] == ["/api/runtime/session"]
    assert api.support_calls == 1
    # Listing, status and removal don't ask and still work.
    assert command(api, monkeypatch, "status") == 0
    assert command(api, monkeypatch, "remove") == 0
    assert api.support_calls == 1


def test_kc_04_the_server_refusal_is_explained_after_the_prompt_too(
    api, monkeypatch, capsys
):
    """The PUT refusal stays the backstop, as for a server that can't be asked first."""
    secret = "synthetic-provider-key-12"
    monkeypatch.setattr(provider_keys.getpass, "getpass", lambda _: secret)
    api.own_keys = None  # A server from before the check: 404, so the CLI prompts.
    api.write_status, api.write_error = 403, provider_keys.OWN_KEYS_UNSUPPORTED
    assert command(api, monkeypatch, "set") == 1
    output = capsys.readouterr()
    assert output.err.strip() == (
        "Keeplane can't use developers' own keys with this installation's gateway, "
        f"so your key for {api.model} wasn't saved. Ask your Keeplane admin which "
        "models you can use."
    )
    assert secret not in output.out + output.err
    assert sum(row[0] == "PUT" for row in api.calls) == 1
    # A server that answers the check but still refuses the PUT reads the same.
    api.own_keys = True
    assert command(api, monkeypatch, "set") == 1
    assert "wasn't saved" in capsys.readouterr().err
    # Any other refusal keeps the generic message.
    api.write_error = "This model does not accept developer keys"
    assert command(api, monkeypatch, "set") == 1
    assert capsys.readouterr().err.strip() == "The requested action is unavailable."


@pytest.mark.parametrize("answer", ["no", 0, []])
def test_an_invalid_support_answer_stops_before_the_prompt(
    api, monkeypatch, capsys, answer
):
    monkeypatch.setattr(
        provider_keys.getpass, "getpass", lambda _: pytest.fail("No key prompt")
    )
    api.own_keys = answer
    assert command(api, monkeypatch, "set") == 1
    assert "invalid key answer" in capsys.readouterr().err
    assert not any(row[0] == "PUT" for row in api.calls)
