"""Strict applied native readback for the opt-in managed installation."""

import base64
import re
from copy import deepcopy
from fractions import Fraction
from urllib.parse import urlsplit

from .admin_limit import LOGGING, PINS
from .runtime_config import (
    MARKER,
    RuntimeInstallationUnavailable,
    app_tls_address,
    app_tls_policy,
    model_backends,
)

MAX_CA_BYTES = 256 * 1024
# As the pinned gateway loads them: no tab after the BEGIN line, and no
# whitespace but ASCII's inside.
CERTIFICATE = re.compile(
    r"^-----BEGIN CERTIFICATE----- *\r?\n([A-Za-z0-9+/=\s]+)"
    r"^-----END CERTIFICATE-----[ \t]*\r?$",
    re.MULTILINE | re.ASCII,
)


def whole_certificate(body):
    """Whether a PEM body is one complete DER sequence, as a certificate is."""
    der = base64.b64decode("".join(body.split()), validate=True)
    if len(der) < 2 or der[0] != 0x30:
        return False
    length, start = der[1], 2
    if length & 0x80:
        start += length & 0x7F
        length = int.from_bytes(der[2:start], "big")
    return start + length == len(der)


def ca_text(path):
    """The CA file as the gateway shows it applied; refused unless it holds one."""
    try:
        with open(path, "rb") as source:
            raw = source.read(MAX_CA_BYTES + 1)
        if len(raw) > MAX_CA_BYTES:
            raise ValueError()
        # As the gateway shows it: comments need not be ASCII, or even UTF-8.
        text = raw.decode("utf-8", "replace")
        bodies = CERTIFICATE.findall(text)
        # Every PEM block is a certificate on lines of its own: a block the
        # gateway would skip, or a key it would show in its running state, is
        # refused.
        if not bodies or text.count("-----BEGIN ") != len(bodies):
            raise ValueError()
        # A damaged file loads in the gateway, and every call then fails.
        if not all(map(whole_certificate, bodies)):
            raise ValueError()
    except (OSError, ValueError):
        raise RuntimeInstallationUnavailable(
            "The app's CA file cannot be used"
        ) from None
    return text


def compiled_tls(config, app_tls):
    """The TLS rows the running state must hold before a call's key policy.

    Without ``app_tls`` there are none, and a configuration that asks for TLS
    is refused. With it, the configuration must name exactly that listener,
    name and CA file, and nothing else about TLS.
    """
    if app_tls is None:
        if "backendTLS" in config["policies"]:
            raise RuntimeInstallationUnavailable("The native guard is not applied")
        return []
    policies = config["policies"]
    if (
        config["host"] != app_tls_address(app_tls)
        or set(policies) != {"backendAuth", "backendTLS"}
        or policies["backendTLS"] != app_tls_policy(app_tls)
    ):
        raise RuntimeInstallationUnavailable("The native guard is not applied")
    # The running state shows the file's text, not its path.
    return [
        {
            "backendTLS": {
                "hostname": app_tls.server_name,
                "root": ca_text(app_tls.ca_file),
            }
        }
    ]


def compiled_callback(config, app_tls=None):
    """Expected pinned-native serialization; secrets stay redacted in readback."""
    tls = compiled_tls(config, app_tls)
    result = deepcopy(config)
    result["inlineBackend"] = result.pop("host")
    auth = result["policies"]["backendAuth"]
    auth["key"]["value"] = "<redacted>"
    result["policies"] = [*tls, {"backendAuth": auth}]
    result["protocol"]["http"]["redirect"] = None
    return result


def compiled_exchange(config, app_tls=None):
    if (
        config.get("cache") != {"maxEntries": 0}
        or type(config["cache"]["maxEntries"]) is not int
    ):
        raise RuntimeInstallationUnavailable("Personal key caching is unsupported")
    tls = compiled_tls(config, app_tls)
    result = deepcopy(config)
    # The pinned native serializer omits cache entirely. Its configured zero
    # limit is bound by the complete file/effective digests, not this snapshot.
    del result["cache"]
    result["inlineBackend"] = result.pop("host")
    auth = result["policies"]["backendAuth"]
    auth["key"]["value"] = "<redacted>"
    result["policies"] = [*tls, {"backendAuth": auth}]
    bearer = {"header": {"name": "authorization", "prefix": "Bearer "}}
    location = result.get("authorizationLocation", bearer)
    if location not in (bearer, {"header": {"name": "x-api-key", "prefix": ""}}):
        raise RuntimeInstallationUnavailable("The Personal key location is unsupported")
    result.update(
        grantType="tokenExchange",
        subjectToken={
            "source": bearer,
            "tokenType": "urn:ietf:params:oauth:token-type:access_token",
        },
        authorizationLocation=deepcopy(location),
    )
    return result


DURATION = re.compile(r"(\d+(?:\.\d+)?)(ns|us|µs|ms|s|m|h)")
UNITS = {
    "ns": Fraction(1, 10**9),
    "us": Fraction(1, 10**6),
    "µs": Fraction(1, 10**6),
    "ms": Fraction(1, 1000),
    "s": Fraction(1),
    "m": Fraction(60),
    "h": Fraction(3600),
}


def seconds(value):
    """Normalise a native duration ("500ms", "0.5s", "1m0s", {secs, nanos})."""
    if isinstance(value, dict) and set(value) == {"secs", "nanos"}:
        if all(type(part) is int and part >= 0 for part in value.values()):
            return value["secs"] + Fraction(value["nanos"], 10**9)
    elif isinstance(value, str) and value:
        parts = DURATION.findall(value)
        if parts and "".join(a + b for a, b in parts) == value:
            return sum(Fraction(number) * UNITS[unit] for number, unit in parts)
    raise RuntimeInstallationUnavailable("The outage retry is not applied")


def status_code(value):
    """Normalise a native status code (503, "503" or "503 Service Unavailable")."""
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"\d{3}( [^\n]*)?", value):
        return int(value[:3])
    raise RuntimeInstallationUnavailable("The outage retry is not applied")


def require_retry(served, generated):
    """The served retry and timeout must equal what Keeplane generated."""

    def refuse():
        raise RuntimeInstallationUnavailable("The outage retry is not applied")

    retry, wanted = served["retry"], generated["retry"]
    if not isinstance(retry, dict) or set(retry) != {"attempts", "codes", "backoff"}:
        refuse()
    codes = retry["codes"]
    if type(retry["attempts"]) is not int or retry["attempts"] != wanted["attempts"]:
        refuse()
    if not isinstance(codes, list) or len(codes) != len(wanted["codes"]):
        refuse()
    if sorted(status_code(code) for code in codes) != sorted(wanted["codes"]):
        refuse()
    if seconds(retry["backoff"]) != seconds(wanted["backoff"]):
        refuse()
    timeout, wanted = served["timeout"], generated["timeout"]
    if not isinstance(timeout, dict):
        refuse()
    # Unset native timeouts serialize as null; only the generated ones may be set.
    if any(value is not None for key, value in timeout.items() if key not in wanted):
        refuse()
    for key, value in wanted.items():
        if key not in timeout or seconds(timeout[key]) != seconds(value):
            refuse()


def route_guard(inline, entry, generated):
    """Return the entry guard after checking the route's outage retry is applied.

    The entry check, the retry and the per-attempt timeout must each appear
    exactly once, and the retry and timeout must equal the generated policies
    after normalising the native spelling of durations and status codes.
    """
    if not isinstance(inline, list) or not all(
        isinstance(row, dict) and len(row) == 1 for row in inline
    ):
        raise RuntimeInstallationUnavailable("The native guard is not applied")
    kinds = sorted(next(iter(row)) for row in inline)
    if kinds != ["extAuthz", "retry", "timeout"]:
        raise RuntimeInstallationUnavailable("The native guard is not applied")
    by_kind = {next(iter(row)): row[next(iter(row))] for row in inline}
    require_retry(by_kind, generated)
    if by_kind["extAuthz"] != entry:
        raise RuntimeInstallationUnavailable("The native guard is not applied")
    return [{"extAuthz": entry}]


# The rows the pinned frontend settings become in the running state. Built here,
# never copied from the configuration file.
PINNED_APPLIED = {
    "connect": {"mode": "deny"},
    "networkAuthorization": {"rules": {"allow": ["true"]}},
    "http": {
        "maxBufferSize": None,
        "http1MaxHeaders": None,
        "http1IdleTimeout": "10m0s",
        "http1HeaderCase": "lowercase",
        "http2WindowSize": None,
        "http2ConnectionWindowSize": None,
        "http2FrameSize": None,
        "http2MaxHeaderSize": None,
        "http2KeepaliveInterval": None,
        "http2KeepaliveTimeout": None,
        "maxConnectionDuration": None,
    },
    "accessLog": {"remove": ["error"]},
}


def pinned_rows(generated):
    """One expected row for each setting the configuration pins exactly."""
    frontend = generated.get("frontendPolicies") or {}
    return {
        "frontend/" + name: {
            "key": "frontend/" + name,
            "name": None,
            "target": {
                "gateway": {
                    "gatewayName": "default",
                    "gatewayNamespace": "default",
                    "listenerName": None,
                }
            },
            "policy": {"frontend": {name: PINNED_APPLIED[name]}},
        }
        for name, value in PINS.items()
        if frontend.get(name) == value
    }


def require_applied_overlay(dump, generated, models, targets, *, app_tls=None):
    """Prove exact serving entry/final guards before creating an active manifest."""

    def same(actual, expected):
        if actual != expected:
            raise RuntimeInstallationUnavailable("The native guard is not applied")

    same(model_backends(dump, models), targets)
    # The logging settings are no row: the running state shows them under its
    # config, the database as null when it is off.
    logging = (dump.get("config") or {}).get("logging") or {}
    same(logging.get("level"), LOGGING["level"])
    same(logging.get("database", "not shown"), None)
    policies = {row["key"]: row for row in dump["policies"]}
    same(len(policies), len(dump["policies"]))
    expected_keys = set()
    for config in generated["policies"]:
        name = config["name"]["name"]
        key = "/" + name
        expected_keys.add(key)
        selected = "extAuthz" in config["policy"]
        if selected:
            policy = {
                "extAuthz": compiled_callback(config["policy"]["extAuthz"], app_tls)
            }
        elif "backendAuth" in config["policy"]:
            policy = {
                "backendAuth": {
                    "oauthTokenExchange": compiled_exchange(
                        config["policy"]["backendAuth"]["oauthTokenExchange"], app_tls
                    )
                }
            }
        else:
            policy = {
                "transformation": {
                    "request": config["policy"]["transformations"]["request"],
                    "response": None,
                }
            }
        same(
            policies.get(key),
            {
                "key": key,
                "name": {"kind": "Local", "name": name, "namespace": ""},
                "target": config["target"],
                "policy": {"backend": policy},
            },
        )
    for listener, value, key in (
        ("default", '"operator"', "gateway/default/0"),
        (
            "keeplane-runtime",
            '"1"',
            "listener/default/default/bind/5000/keeplane-runtime/0",
        ),
    ):
        expected_keys.add(key)
        same(
            policies.get(key),
            {
                "key": key,
                "name": None,
                "target": {
                    "gateway": {
                        "gatewayName": "default",
                        "gatewayNamespace": "default",
                        "listenerName": listener,
                    }
                },
                "policy": {
                    "traffic": {
                        "phase": "gateway",
                        "transformation": {
                            "request": {"set": [[MARKER, value]]},
                            "response": None,
                        },
                    }
                },
            },
        )
    for key, row in pinned_rows(generated).items():
        expected_keys.add(key)
        same(policies.get(key), row)
    same(set(policies), expected_keys)
    binds = [row for row in dump["binds"] if row["key"] == "bind/5000"]
    if len(binds) != 1:
        raise RuntimeInstallationUnavailable("The protected listener is unavailable")
    bind = binds[0]
    if bind["address"] not in ("[::]:5000", "0.0.0.0:5000"):
        raise RuntimeInstallationUnavailable("The protected listener is unsupported")
    listener_key = "default/default/bind/5000/keeplane-runtime"
    route_key = listener_key + "/default/keeplane-chat"
    route = generated["binds"][-1]["listeners"][0]["routes"][0]
    bind = deepcopy(bind)
    served = (
        bind.get("listeners", {}).get(listener_key, {}).get("routes", {}).get(route_key)
    )
    if not isinstance(served, dict):
        raise RuntimeInstallationUnavailable("The native guard is not applied")
    served["inlinePolicies"] = route_guard(
        served.get("inlinePolicies"),
        compiled_callback(route["policies"]["extAuthz"], app_tls),
        route["policies"],
    )
    same(
        bind,
        {
            "key": "bind/5000",
            "address": bind["address"],
            "protocol": "http",
            "tunnelProtocol": "direct",
            "mode": "standard",
            "listeners": {
                listener_key: {
                    "key": listener_key,
                    "gatewayName": "default",
                    "gatewayNamespace": "default",
                    "listenerName": "keeplane-runtime",
                    "hostname": "",
                    "protocol": "HTTP",
                    "routes": {
                        route_key: {
                            "key": route_key,
                            "name": "keeplane-chat",
                            "namespace": "default",
                            "matches": route["matches"],
                            "backends": [{"weight": 1, "backend": "/llm:router"}],
                            "inlinePolicies": [
                                {
                                    "extAuthz": compiled_callback(
                                        route["policies"]["extAuthz"], app_tls
                                    )
                                }
                            ],
                        }
                    },
                }
            },
        },
    )

    raw = next(row for row in dump["binds"] if row["key"] == "bind/4000")
    routes = raw["listeners"]["gateway/default"]["routes"]
    private = [
        row for row in routes.values() if row["name"] == "keeplane-applied-state"
    ]
    if len(private) != 1:
        raise RuntimeInstallationUnavailable(
            "The private applied-state route is unavailable"
        )
    private = private[0]
    # The pinned gateway (1.8.1) names its key policy `apiKey`; 1.6.0 said
    # `aPIKey`. Only the pinned name is accepted.
    native_key_policy = {
        "apiKey": {
            "users": "<redacted>",
            "mode": "strict",
            "location": {
                "header": {"name": "authorization", "prefix": "Bearer "},
            },
        }
    }
    same(
        private["matches"],
        [{"path": {"exact": "/internal/keeplane/applied"}, "method": "GET"}],
    )
    same(
        private["inlinePolicies"],
        [
            {"urlRewrite": {"path": {"full": "/config_dump"}}},
            native_key_policy,
            {"budget": {}},
        ],
    )
    ref = "/gateway/default/default/keeplane-applied-state/backend0"
    same(private["backends"], [{"weight": 1, "backend": ref}])
    private_backends = [
        row
        for row in dump["backends"]
        if row.get("backend", {}).get("host", {}).get("name") == ref[1:]
    ]
    same(
        private_backends,
        [
            {
                "backend": {
                    "host": {
                        "name": ref[1:],
                        "namespace": "",
                        "target": "127.0.0.1:15000",
                    }
                }
            }
        ],
    )
    llm = next(row for row in routes.values() if row["name"] == "llm:request")
    same(llm["backends"], [{"weight": 1, "backend": "/llm:router"}])
    same(llm["inlinePolicies"], [native_key_policy, {"budget": {}}])


def require_applied_models(dump, resources, models, targets):
    """Match concrete native endpoints to the complete approved raw definitions."""
    for model_id, target in targets.items():
        value = next(row["value"] for row in resources if row["id"] == model_id)
        rows = [
            row
            for row in dump["backends"]
            if row.get("backend", {}).get("ai", {}).get("name") == target
        ]
        if len(rows) != 1:
            raise RuntimeInstallationUnavailable("The applied provider is unavailable")
        row = rows[0]
        provider = value["provider"]
        provider = (
            {provider: {"model": value["params"]["model"]}}
            if isinstance(provider, str)
            else {
                "custom": {
                    "model": value["params"]["model"],
                    "formats": [{"type": "completions", "path": None}],
                }
            }
        )
        host, prefix = None, None
        if "baseUrl" in value["params"]:
            url = urlsplit(value["params"]["baseUrl"])
            host = url.hostname
            if ":" in host:
                host = "[" + host + "]"
            host += ":" + str(
                url.port
                if url.port is not None
                else (443 if url.scheme == "https" else 80)
            )
            prefix = url.path.rstrip("/") or "/"
        groups = row["backend"]["ai"]["target"]["providers"]
        if (
            len(groups) != 1
            or set(groups[0]) != {"active", "rejected"}
            or set(groups[0]["active"]) != {model_id}
            or groups[0]["rejected"]
        ):
            raise RuntimeInstallationUnavailable(
                "The applied provider group is unsupported"
            )
        expected = {
            "name": model_id,
            "provider": provider,
            "hostOverride": host,
            "pathOverride": None,
            "pathPrefix": prefix,
            "tokenize": False,
        }
        if (
            groups[0]["active"][model_id]["endpoint"] != expected
            or groups[0]["active"][model_id]["capacity"] != 1
        ):
            raise RuntimeInstallationUnavailable(
                "The applied provider definition changed"
            )
        expected_policies = []
        if (
            "baseUrl" in value["params"]
            and urlsplit(value["params"]["baseUrl"]).scheme == "https"
        ):
            expected_policies.append({"backendTLS": {"systemRoots": True}})
        if models[model_id]["key_choice"] == "shared":
            expected_policies.append({"backendAuth": {"key": {"value": "<redacted>"}}})
        expected_policies.append({"ai": {}})
        if row.get("inlinePolicies", []) != expected_policies:
            raise RuntimeInstallationUnavailable(
                "The applied provider authentication changed"
            )
