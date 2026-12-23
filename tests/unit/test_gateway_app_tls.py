"""The gateway's calls to the app over TLS: what is generated and read back.

Cases ATL-01 to ATL-08 in gateway-app-tls-cases.md. Nothing in the product
sets the option yet, so ATL-01 pins that an install without it is unchanged.
"""

import hashlib
import json
import subprocess
from copy import deepcopy
from pathlib import Path

import pytest
from integrations.gateway.agentgateway import admin_limit, runtime_readback
from integrations.gateway.agentgateway.runtime_config import overlay
from integrations.gateway.interface import AppTls, RuntimeInstallationUnavailable
from integrations.gateway.selection import configured_gateway
from model_registry.installed_runtime import digest

from tests.support.memory_gateway import MemoryGateway
from tests.unit import test_gateway_bytes as bytes_pin
from tests.unit.test_gateway_dump_1_8_1 import MODELS, TARGETS, recorded

# Taken from the code before the option existed: the shape the Docker preview
# generates (no copy name). The Kubernetes shape is pinned in
# test_gateway_bytes.py.
PREVIEW_BYTES = "2a8cdb41c2565793c2e83e945bb1171fe191438b745cc090d1b4fbbb5bcb2a06"
# Its file digest, as the guard records it.
PREVIEW_DIGEST = "565d0881dfc0d0cd597087cb79d2453caab38b036f9a0ad8a255ad0601514658"
NOT_APPLIED = "The native guard is not applied"


def certificate(path):
    """A throwaway CA certificate at ``path``; its text."""
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
         "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
         "-subj", "/CN=fixture-ca", "-keyout", str(path) + ".key", "-out", str(path)],
        check=True, capture_output=True,
    )  # fmt: skip
    return path.read_text()


@pytest.fixture
def app(tmp_path):
    certificate(tmp_path / "ca.pem")
    return AppTls("app-tls", "app.internal", str(tmp_path / "ca.pem"))


def generate(options=bytes_pin.OPTIONS, **more):
    targets = {model_id: "llm:model:" + model_id for model_id in bytes_pin.MODELS}
    return overlay(
        deepcopy(bytes_pin.BASE), bytes_pin.MODELS, targets, **options, **more
    )


def calls(config):
    """Every call to the app in a generated config, by kind."""
    route = config["binds"][-1]["listeners"][0]["routes"][0]
    found = {"entry": [route["policies"]["extAuthz"]], "selected": [], "exchange": []}
    for row in config["policies"]:
        if "extAuthz" in row["policy"]:
            found["selected"].append(row["policy"]["extAuthz"])
        elif "backendAuth" in row["policy"]:
            found["exchange"].append(row["policy"]["backendAuth"]["oauthTokenExchange"])
    return found


def test_atl_01_without_the_option_every_byte_is_as_before():
    plain = generate()
    assert generate(app_tls=None) == plain
    assert (
        hashlib.sha256(json.dumps(generate(app_tls=None)).encode()).hexdigest()
        == bytes_pin.CONFIG_ORDERED_BYTES
    )
    preview = generate(
        {"personal_providers": bytes_pin.OPTIONS["personal_providers"]}
    )
    assert hashlib.sha256(json.dumps(preview).encode()).hexdigest() == PREVIEW_BYTES
    assert digest(preview) == PREVIEW_DIGEST
    assert digest(generate(app_tls=None)) == bytes_pin.CONFIG_DIGEST
    assert "backendTLS" not in json.dumps([plain, preview])


def test_atl_02_each_call_goes_to_the_tls_port_and_nothing_else_changes(app):
    plain, tls = calls(generate()), calls(generate(app_tls=app))
    assert {kind: len(found) for kind, found in tls.items()} == {
        "entry": 1,
        "selected": 4,
        "exchange": 2,
    }
    for kind, found in tls.items():
        for call, before in zip(found, plain[kind]):
            assert call.pop("host") == "app-tls:3443"
            assert call["policies"].pop("backendTLS") == {
                "root": app.ca_file,
                "hostname": "app.internal",
            }
            assert before.pop("host") == "app:3000"
            assert call == before
    # Apart from those calls the two configurations are the same.
    both = [generate(), generate(app_tls=app)]
    for config in both:
        for found in calls(config).values():
            for call in found:
                call.clear()
    assert both[0] == both[1]
    # The CA is named in those calls and nowhere else.
    assert json.dumps(generate(app_tls=app)).count(app.ca_file) == 7


def test_atl_02_the_port_is_the_one_no_model_may_use():
    gateway = configured_gateway({})
    assert gateway.app_tls_port() == admin_limit.APP_TLS_PORT == 3443


def over_tls(app):
    """The recorded dump and its config, with their checks moved to TLS."""
    dump, generated = recorded()
    pem = Path(app.ca_file).read_text()

    def configure(call):
        call["host"] = "app-tls:3443"
        call["policies"]["backendTLS"] = {"root": app.ca_file, "hostname": "app.internal"}

    def serve(call):
        call["inlineBackend"] = "app-tls:3443"
        call["policies"].insert(
            0, {"backendTLS": {"hostname": "app.internal", "root": pem}}
        )

    for found in (
        [generated["binds"][-1]["listeners"][0]["routes"][0]["policies"]["extAuthz"]]
        + [
            row["policy"]["extAuthz"]
            for row in generated["policies"]
            if "extAuthz" in row["policy"]
        ]
    ):
        configure(found)
    for call in served(dump):
        serve(call)
    return dump, generated


def served(dump):
    """The checks in a dump: each model's, then the entry check."""
    found = [
        row["policy"]["backend"]["extAuthz"]
        for row in dump["policies"]
        if "extAuthz" in row["policy"].get("backend", {})
    ]
    bind = next(row for row in dump["binds"] if row["key"] == "bind/5000")
    (listener,) = bind["listeners"].values()
    (route,) = listener["routes"].values()
    found += [row["extAuthz"] for row in route["inlinePolicies"] if "extAuthz" in row]
    return found


def read_back(dump, generated, app_tls):
    runtime_readback.require_applied_overlay(
        dump, generated, MODELS, TARGETS, app_tls=app_tls
    )


def test_atl_03_the_read_back_takes_exactly_the_tls_form(app):
    dump, generated = over_tls(app)
    assert len(served(dump)) == 4
    read_back(dump, generated, app)
    configured_gateway({}).verify_applied_config(
        dump, generated, MODELS, TARGETS, app_tls=app
    )


def with_exchange(app):
    """The TLS dump and config with one personal-key exchange added to both.

    The recorded gateway serves no personal model, so the row is made here.
    """
    dump, generated = over_tls(app)
    row = next(
        row for row in generate(app_tls=app)["policies"] if "backendAuth" in row["policy"]
    )
    exchange = row["policy"]["backendAuth"]["oauthTokenExchange"]
    name = row["name"]["name"]
    generated["policies"].append(row)
    served_row = {
        "key": "/" + name,
        "name": {"kind": "Local", "name": name, "namespace": ""},
        "target": row["target"],
        "policy": {
            "backend": {
                "backendAuth": {
                    "oauthTokenExchange": runtime_readback.compiled_exchange(exchange, app)
                }
            }
        },
    }
    dump["policies"].append(served_row)
    return dump, generated, served_row["policy"]["backend"]["backendAuth"]["oauthTokenExchange"]


def test_atl_03_a_served_key_exchange_over_tls_is_read_back(app):
    dump, generated, call = with_exchange(app)
    assert [list(row) for row in call["policies"]] == [["backendTLS"], ["backendAuth"]]
    read_back(dump, generated, app)


@pytest.mark.parametrize("change", ["plain", "another CA", "another name", "another port"])
def test_atl_04_a_served_key_exchange_that_differs_is_refused(app, change):
    dump, generated, call = with_exchange(app)
    CHANGES[change](call)
    with pytest.raises(RuntimeInstallationUnavailable, match=NOT_APPLIED):
        read_back(dump, generated, app)


def tls_row(call):
    return call["policies"][0]["backendTLS"]


# Each way a served check can differ. The first twelve are the other settings the
# pinned gateway (1.8.1) accepts under backendTLS, or shows for one.
CHANGES = {
    "insecure": lambda call: tls_row(call).update(insecure=True),
    "insecureHost": lambda call: tls_row(call).update(insecureHost=True),
    "subjectAltNames": lambda call: tls_row(call).update(subjectAltNames=["other"]),
    "keyExchangeGroups": lambda call: tls_row(call).update(keyExchangeGroups=["X25519"]),
    "alpn": lambda call: tls_row(call).update(alpn=["http/1.1"]),
    "spiffe": lambda call: tls_row(call).update(spiffe=True),
    "cert": lambda call: tls_row(call).update(cert="client certificate"),
    "key": lambda call: tls_row(call).update(key="client key"),
    "systemRoots": lambda call: tls_row(call).update(systemRoots=True),
    "certPath": lambda call: tls_row(call).update(certPath="/client.pem"),
    "keyPath": lambda call: tls_row(call).update(keyPath="/client.key"),
    "rootPath": lambda call: tls_row(call).update(rootPath="/other.pem"),
    "system roots instead of the CA": lambda call: (
        tls_row(call).pop("root"),
        tls_row(call).update(systemRoots=True),
    ),
    "another CA": lambda call: tls_row(call).update(root="another"),
    "another name": lambda call: tls_row(call).update(hostname="other.internal"),
    "no name": lambda call: tls_row(call).pop("hostname"),
    "another port": lambda call: call.update(inlineBackend="app-tls:3000"),
    "another host": lambda call: call.update(inlineBackend="other:3443"),
    "plain": lambda call: call["policies"].pop(0),
    "a second TLS row": lambda call: call["policies"].insert(0, call["policies"][0]),
    "a tunnel": lambda call: call["policies"].append({"backendTunnel": {}}),
}


@pytest.mark.parametrize("change", list(CHANGES))
@pytest.mark.parametrize("which", [0, 3], ids=["model-check", "entry-check"])
def test_atl_04_a_served_check_that_differs_is_refused(app, which, change):
    dump, generated = over_tls(app)
    call = served(dump)[which]
    CHANGES[change](call)
    with pytest.raises(RuntimeInstallationUnavailable):
        read_back(dump, generated, app)


def test_atl_05_a_plain_gateway_is_refused_when_tls_is_asked_for(app):
    dump, generated = recorded()
    read_back(dump, generated, None)
    with pytest.raises(RuntimeInstallationUnavailable, match=NOT_APPLIED):
        read_back(dump, generated, app)
    # Nor is a TLS gateway taken by a caller that did not ask for TLS.
    with pytest.raises(RuntimeInstallationUnavailable, match=NOT_APPLIED):
        read_back(*over_tls(app), None)


def tls_setting(name, value):
    return lambda call: call["policies"]["backendTLS"].update({name: value})


def beside_tls(name):
    return lambda call: call["policies"].update({name: {}})


# Each way a configured check can differ. Every other key the pinned gateway
# accepts under backendTLS, and every other policy it accepts beside it.
CONFIGURED = {
    "insecure": tls_setting("insecure", True),
    "insecureHost": tls_setting("insecureHost", True),
    "subjectAltNames": tls_setting("subjectAltNames", ["other"]),
    "keyExchangeGroups": tls_setting("keyExchangeGroups", ["X25519"]),
    "alpn": tls_setting("alpn", ["http/1.1"]),
    "spiffe": tls_setting("spiffe", {}),
    "cert": tls_setting("cert", "/client.pem"),
    "key": tls_setting("key", "/client.key"),
    "another CA path": tls_setting("root", "/other.pem"),
    "another name": tls_setting("hostname", "other"),
    "another port": lambda call: call.update(host="app-tls:3000"),
    "backendTunnel": beside_tls("backendTunnel"),
    "tcp": beside_tls("tcp"),
    "http": beside_tls("http"),
    "requestHeaderModifier": beside_tls("requestHeaderModifier"),
    "transformations": beside_tls("transformations"),
    "the gateway's other spelling": lambda call: call["policies"].update(
        tls=call["policies"].pop("backendTLS")
    ),
    "plain": lambda call: call["policies"].pop("backendTLS"),
}


@pytest.mark.parametrize("change", list(CONFIGURED))
@pytest.mark.parametrize("kind", ["entry", "selected", "exchange"])
def test_atl_06_each_call_is_compiled_only_in_the_exact_form(app, kind, change):
    compile_call = (
        runtime_readback.compiled_exchange
        if kind == "exchange"
        else runtime_readback.compiled_callback
    )
    call = calls(generate(app_tls=app))[kind][0]
    CONFIGURED[change](call)
    with pytest.raises(RuntimeInstallationUnavailable, match=NOT_APPLIED):
        compile_call(call, app)


@pytest.mark.parametrize("kind", ["entry", "selected", "exchange"])
def test_atl_06_each_call_reads_back_with_the_tls_row_first(app, kind):
    compile_call = (
        runtime_readback.compiled_exchange
        if kind == "exchange"
        else runtime_readback.compiled_callback
    )
    applied = compile_call(calls(generate(app_tls=app))[kind][0], app)
    assert applied["inlineBackend"] == "app-tls:3443"
    assert [list(row) for row in applied["policies"]] == [["backendTLS"], ["backendAuth"]]
    assert applied["policies"][0]["backendTLS"] == {
        "hostname": "app.internal",
        "root": Path(app.ca_file).read_text(),
    }


@pytest.mark.parametrize("kind", ["entry", "selected", "exchange"])
def test_atl_06_a_tls_call_is_refused_when_tls_was_not_asked_for(app, kind):
    compile_call = (
        runtime_readback.compiled_exchange
        if kind == "exchange"
        else runtime_readback.compiled_callback
    )
    with pytest.raises(RuntimeInstallationUnavailable, match=NOT_APPLIED):
        compile_call(calls(generate(app_tls=app))[kind][0], None)


@pytest.mark.parametrize(
    "fault",
    [
        "missing",
        "empty",
        "damaged",
        "not base64",
        "a key",
        "with a key",
        "joined without a newline",
        "a good one then a damaged one",
        "a byte order mark",
        "a tab after BEGIN",
        "a no-break space",
        "too large",
    ],
)
def test_atl_07_an_unusable_ca_file_is_refused(app, fault):
    dump, generated = over_tls(app)
    path = app.ca_file
    text = Path(path).read_text()
    if fault == "missing":
        Path(path).unlink()
    else:
        Path(path).write_text(
            {
                "empty": "",
                "damaged": text[:80] + "\n-----END CERTIFICATE-----\n",
                "not base64": text[:40] + "=" + text[41:],
                "a key": Path(path + ".key").read_text(),
                "with a key": text + Path(path + ".key").read_text(),
                "joined without a newline": text.strip() + text,
                "a good one then a damaged one": text
                + text[:80]
                + "\n-----END CERTIFICATE-----\n",
                "a byte order mark": "\ufeff" + text,
                "a tab after BEGIN": text.replace("CERTIFICATE-----\n", "CERTIFICATE-----\t\n", 1),
                "a no-break space": text[:80] + "\u00a0" + text[80:],
                "too large": text * (runtime_readback.MAX_CA_BYTES // len(text) + 1),
            }[fault]
        )
    with pytest.raises(RuntimeInstallationUnavailable, match="CA file"):
        read_back(dump, generated, app)


@pytest.mark.parametrize(
    "accepted", ["two", "two, the other order", "CRLF", "comments", "not UTF-8 comment"]
)
def test_atl_07_a_file_of_whole_certificates_is_accepted(app, tmp_path, accepted):
    first = Path(app.ca_file).read_bytes()
    second = certificate(tmp_path / "second.pem").encode()
    raw = {
        "two": first + second,
        "two, the other order": second + first,
        "CRLF": first.replace(b"\n", b"\r\n"),
        "comments": "# f\u00fcr die App\n".encode() + first + b"# end\n",
        "not UTF-8 comment": b"# f\xfcr\n" + first,
    }[accepted]
    Path(app.ca_file).write_bytes(raw)
    # The running state shows the file's text as the gateway decodes it.
    assert runtime_readback.ca_text(app.ca_file) == raw.decode("utf-8", "replace")


@pytest.mark.parametrize(
    "values",
    [
        ("", "app", "/ca.pem"),
        ("app_tls", "app", "/ca.pem"),
        ("app..x", "app", "/ca.pem"),
        ("app", "a..b", "/ca.pem"),
        ("app", "a-.b", "/ca.pem"),
        ("app", "app", "/certs/../ca.pem"),
        ("app", "app", "/.."),
        ("app:3443", "app", "/ca.pem"),
        ("https://app", "app", "/ca.pem"),
        ("app/x", "app", "/ca.pem"),
        ("app", "", "/ca.pem"),
        ("app", "*.internal", "/ca.pem"),
        ("app", "app", ""),
        ("app", "app", "ca.pem"),
        ("app", "app", "/ca.pem\n"),
        ("app", None, "/ca.pem"),
    ],
)
def test_atl_08_settings_that_cannot_be_used_are_refused(values):
    with pytest.raises(RuntimeInstallationUnavailable):
        AppTls(*values)


def test_atl_08_names_the_pinned_gateway_takes_are_accepted():
    # "_" in a certificate name; dots that are not a ".." segment in a path.
    AppTls("app-tls", "app_internal", "/certs_1/..ca/ca..pem")


def test_atl_08_the_in_memory_gateway_follows_the_same_interface(app):
    gateway = MemoryGateway()
    plain = gateway.guarded_config({}, {}, {})
    gateway.verify_applied_config(plain, plain, {}, {})
    with pytest.raises(ValueError):
        gateway.verify_applied_config(plain, plain, {}, {}, app_tls=app)
    tls = gateway.guarded_config({}, {}, {}, app_tls=app)
    gateway.verify_applied_config(tls, tls, {}, {}, app_tls=app)
    with pytest.raises(ValueError):
        gateway.verify_applied_config(tls, tls, {}, {})
    address = f"app-tls:{gateway.app_tls_port()}"
    assert gateway.entry_check("app:3000", "/x", "m", app_tls=app) == {
        "ask": address + "/x"
    }
    asked = gateway.developer_key_exchange("app:3000", "m", "f", "openAI", app_tls=app)
    assert asked["ask"] == address
