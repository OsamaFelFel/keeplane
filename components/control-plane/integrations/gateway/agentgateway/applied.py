"""Private, bounded reads of the selected native gateway's applied configuration."""

import hashlib
import json
import re
import time
from copy import deepcopy
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from ..interface import (
    MAX_CONFIG_BYTES,
    AdminAnswerUnusable,
    AppliedStateUnavailable,
    RuntimeInstallationUnavailable,
)

APPLIED_PATH = "/internal/keeplane/applied"
MAX_APPLIED_BYTES = MAX_CONFIG_BYTES
APPLIED_TIMEOUT = 3


class AppliedRouteAbsent(AppliedStateUnavailable):
    """The copy answered that it has no applied route: nothing is enrolled on it."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def private_applied_route(api_key):
    """Only the existing private runtime credential can read loopback admin state."""
    if (
        not isinstance(api_key, dict)
        or api_key.get("mode") != "strict"
        or not api_key.get("keys")
    ):
        raise AppliedStateUnavailable("Private operator authentication is required")
    return {
        "gateways": "default",
        "name": "keeplane-applied-state",
        "matches": [{"method": "GET", "path": {"exact": APPLIED_PATH}}],
        "backends": [{"host": "127.0.0.1:15000"}],
        "policies": {
            "apiKey": deepcopy(api_key),
            "urlRewrite": {"path": {"full": "/config_dump"}},
        },
    }


def open_applied(opener, request):
    """Open the applied route, and once more only if the answer is 503.

    The gateway closes its inner connection after two seconds without use; a
    read sent at that moment is answered 503. The second try has only what the
    first left of the timeout.
    """
    deadline = time.monotonic() + APPLIED_TIMEOUT
    try:
        return opener.open(request, timeout=APPLIED_TIMEOUT)
    except HTTPError as error:
        left = deadline - time.monotonic()
        if error.code != 503 or left <= 0:
            raise
        error.close()
    return opener.open(request, timeout=left)


def read_applied(gateway):
    """Use a 3-second socket timeout, bounded body and no redirect.

    A 503 is tried once more, within the same 3 seconds; nothing else is.
    """
    try:
        if any(ord(char) < 33 or ord(char) > 126 for char in gateway.base_url):
            raise ValueError()
        origin = urlsplit(gateway.base_url)
        if (
            origin.scheme not in ("http", "https")
            or not origin.hostname
            or origin.username is not None
            or origin.password is not None
            or origin.path
            or origin.query
            or origin.fragment
        ):
            raise ValueError()
        path = Path(gateway.runtime_key_file)
        if not path.is_absolute():
            raise ValueError()
        with path.open("rb") as source:
            raw = source.read(259)
        if len(raw) > 258 or not re.fullmatch(rb"[A-Za-z0-9_-]{32,256}", raw.strip()):
            raise ValueError()
        request = Request(
            gateway.base_url + APPLIED_PATH,
            headers={"Authorization": "Bearer " + raw.strip().decode("ascii")},
        )
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with open_applied(opener, request) as response:
            if (
                response.status != 200
                or response.headers.get_content_type() != "application/json"
            ):
                raise ValueError()
            body = response.read(MAX_APPLIED_BYTES + 1)
        if len(body) > MAX_APPLIED_BYTES:
            raise ValueError()
        return json.loads(body, object_pairs_hook=unique_pairs)
    except HTTPError as error:
        error.close()
        # Without the route the request reaches the model listener, which
        # refuses a request that names no model.
        absent = error.code in (400, 404)
        raise (AppliedRouteAbsent if absent else AppliedStateUnavailable)(
            "Applied runtime configuration is unavailable"
        ) from None
    except (
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        RecursionError,
        HTTPException,
    ):
        raise AppliedStateUnavailable(
            "Applied runtime configuration is unavailable"
        ) from None


def read_local_applied():
    """The installer runs in the gateway network namespace; admin stays loopback."""
    unreachable = "The applied gateway is unavailable"
    unusable = "The applied gateway answered, but its answer cannot be used"
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open("http://127.0.0.1:15000/config_dump", timeout=3) as response:
            if (
                response.status != 200
                or response.headers.get_content_type() != "application/json"
            ):
                raise AdminAnswerUnusable(unusable)
            raw = response.read(MAX_APPLIED_BYTES + 1)
    except AdminAnswerUnusable:
        raise
    except HTTPError as error:
        error.close()
        raise AdminAnswerUnusable(unusable) from None
    except (OSError, ValueError, HTTPException):
        raise RuntimeInstallationUnavailable(unreachable) from None
    try:
        if len(raw) > MAX_APPLIED_BYTES:
            raise ValueError()
        value = json.loads(raw, object_pairs_hook=unique_pairs)
        applied_fingerprint(value)
        return value
    except (ValueError, TypeError, RecursionError):
        raise AdminAnswerUnusable(unusable) from None


def unique_pairs(pairs):
    value = {}
    for key, row in pairs:
        if key in value:
            raise ValueError()
        value[key] = row
    return value


def drop_start_times(backend):
    """Each routed model's `created` is the second the gateway started (1.8.1).

    Left in, a plain restart would look like a changed gateway. Only a whole
    number in the router's two model lists is left out; any other form, a
    missing value or a missing list is refused.
    """
    router = backend.get("backend", {}).get("llmRouter")
    if router is None:
        return
    target = router["target"]
    for model in [*target["models"], *target["virtualModels"]]:
        if type(model["created"]) is not int:
            raise ValueError()
        del model["created"]


# Where the applied dump holds a call to the app.
APP_CALLS = ("extAuthz", "oauthTokenExchange")


def app_calls(value):
    """``(name, ca)`` of each call to the app; ``(None, None)`` for plain HTTP."""
    found, waiting = set(), [value]
    while waiting:
        item = waiting.pop()
        if isinstance(item, list):
            waiting.extend(item)
            continue
        if not isinstance(item, dict):
            continue
        for key, child in item.items():
            if key not in APP_CALLS or not (
                isinstance(child, dict) and "inlineBackend" in child
            ):
                waiting.append(child)
                continue
            rows = child.get("policies")
            tls = next(
                (
                    row["backendTLS"]
                    for row in (rows if isinstance(rows, list) else [])
                    if isinstance(row, dict)
                    and isinstance(row.get("backendTLS"), dict)
                ),
                {},
            )
            found.add((tls.get("hostname"), tls.get("root")))
    return found


def guard_fingerprint(value):
    """The dump's listeners, policies and start-up settings.

    Stored models don't change them, and only a start sets the last.
    """
    parts = {name: value[name] for name in ("binds", "policies", "config")}
    return hashlib.sha256(
        json.dumps(
            parts, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def applied_fingerprint(value):
    """Bind the complete dump, except request measurements and start times."""
    try:
        if not isinstance(value, dict) or set(value) != {
            "workloads",
            "services",
            "binds",
            "routes",
            "policies",
            "backends",
            "models",
            "version",
            "config",
        }:
            raise ValueError()
        result = deepcopy(value)
        for backend in result["backends"]:
            drop_start_times(backend)
            ai = backend.get("backend", {}).get("ai")
            if ai is None:
                continue
            for provider in ai["target"]["providers"]:
                for endpoint in provider["active"].values():
                    info = endpoint["info"]
                    health = info["health"]
                    failures = info["consecutiveFailures"]
                    if (
                        type(health) not in (int, float)
                        or not 0 <= health <= 1  # Also rejects NaN and infinities.
                        or type(failures) is not int
                        or not 0 <= failures <= 2**64 - 1
                    ):
                        raise ValueError()
                    # These change when requests finish. Eviction state, membership,
                    # capacity, destinations, policies and unknown fields stay bound.
                    for field in (
                        "requestLatency",
                        "pendingRequests",
                        "totalRequests",
                        "health",
                        "consecutiveFailures",
                    ):
                        del info[field]
        canonical = json.dumps(
            result, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        return hashlib.sha256(canonical.encode()).hexdigest()
    except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
        raise AppliedStateUnavailable(
            "Applied runtime configuration is malformed"
        ) from None
