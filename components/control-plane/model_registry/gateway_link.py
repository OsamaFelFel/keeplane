"""The state of the link from the gateway to the app, for the admin.

It is read from what the gateway's copies have loaded and from a handshake with
the app's own TLS listener, checked with the CA and name a copy uses. It holds
codes and certificate dates only: never a key, a path, a fingerprint or
anything the gateway wrote.
"""

import logging
import threading
import time
from datetime import datetime, timezone

from common.certificates import (
    WARNING_DAYS,
    describe,
    listener_presents,
    pem_certificates,
    plain_runtime_answer,
    status,
)
from config.app_tls import CERTIFICATE, ON, enabled
from integrations.gateway.selection import configured_gateway
from model_registry.copy_state import _parallel

# The CA of the app's certificate, the file the install gives the gateway.
CA_FILE = "KEEPLANE_APP_TLS_CA_FILE"
# Why the installer left the link off.
OFF_REASON = "KEEPLANE_APP_TLS_OFF"
OFF_REASONS = ("certificates", "no_answer")
CACHE_SECONDS = 30
PROBE_SECONDS = 2
READ_SECONDS = 5
# The port the app's plain server listens on (config/gunicorn.conf.py).
PLAIN_PORT = 3000
log = logging.getLogger("keeplane.app_tls")


def _file(path):
    try:
        with open(path, "rb") as source:
            return source.read().decode("ascii")
    except (OSError, UnicodeDecodeError):
        return None


def _dates(der, now):
    """What is shown of a certificate, or None when it cannot be read."""
    try:
        row = status(describe(der), now, WARNING_DAYS)
    except (IndexError, TypeError, UnicodeDecodeError, ValueError):
        return None
    return {key: row[key] for key in ("expires", "days_left", "status")}


def _first_certificate(text, now):
    try:
        der = pem_certificates((text or "").encode())[0]
    except (IndexError, ValueError):
        return None
    return _dates(der, now)


def _calls(gateway):
    """What this copy's loaded config calls the app with; None if unreadable."""
    try:
        loaded = gateway.read_loaded_models()
        if loaded.applied is None:
            return set()
        calls = gateway.loaded_app_calls(loaded.applied)
        # Anything but text would be a config nothing here can judge.
        if not all(isinstance(v, (str, type(None))) for call in calls for v in call):
            return None
        return calls
    except Exception:  # noqa: BLE001 - any failed read is "not known"
        return None


def _way(calls):
    if calls is None:
        return "unknown"
    if not calls:
        return "none"
    plain = {name is None or ca is None for name, ca in calls}
    return "mixed" if len(plain) > 1 else "plain" if plain.pop() else "tls"


def read_copies(install, gateway=None):
    """(rows, loaded calls) of every gateway copy; ``gateway`` without an install."""
    targets = install.targets if install else []
    if not targets and gateway is not None:
        targets = [(None, gateway)]
    reads = _parallel(targets, _calls, READ_SECONDS)
    rows = [
        {"name": name or "The gateway", "calls": _way(calls)}
        for (name, _), calls in zip(targets, reads, strict=True)
    ]
    return rows, reads


def every_copy_moved(rows):
    """Whether each copy, and there is at least one, calls over TLS only.

    The plain port may be closed only then: a copy that cannot be read, has
    nothing loaded or has one plain call counts as not moved.
    """
    return bool(rows) and all(row["calls"] == "tls" for row in rows)


def report(environ, install, gateway=None, *, now=None):
    """The link's state now.

    ``install`` is the protected install, or None; ``gateway`` is then the one
    read, so that a gateway left calling over TLS is still seen.
    """
    if environ.get("GATEWAY_MODE", "managed") == "existing":
        return {"applies": False}
    now = now or datetime.now(timezone.utc)
    result = {
        "applies": True,
        # What the port does now, not what the setting says.
        "plain_port": plain_runtime_answer(PLAIN_PORT, PROBE_SECONDS) or "unknown",
        "app_certificate": None,
        "authority": None,
        "problems": [],
        "copies": [],
        "read_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    copies, reads = read_copies(install, gateway)
    if not enabled(environ, ON):
        # A copy that calls over TLS finds nothing listening.
        if any(copy["calls"] in ("tls", "mixed") for copy in copies):
            return {
                **result,
                "copies": copies,
                "state": "error",
                "encrypted": False,
                "off_reason": "app_not_listening",
                "problems": ["listener_off"],
            }
        reason = environ.get(OFF_REASON)
        return {
            **result,
            "state": "off",
            "encrypted": False,
            "off_reason": reason if reason in OFF_REASONS else "not_set_up",
        }
    result["copies"] = copies
    trusted = sorted(
        {
            (name, ca)
            for calls in reads
            for name, ca in calls or ()
            if name is not None and ca is not None
        }
    )
    mounted = _file(environ.get(CA_FILE, ""))
    port = configured_gateway(environ).app_tls_port()
    problems, served = set(), None
    for name, ca in trusted or [(None, mounted)]:
        problem, der = listener_presents(port, name, ca, PROBE_SECONDS)
        problems.add(problem)
        served = served or der
    problems.discard(None)

    result["app_certificate"] = (
        _dates(served, now)
        if served
        else _first_certificate(_file(environ.get(CERTIFICATE, "")), now)
    )
    authorities = [
        _first_certificate(ca, now) for ca in [ca for _, ca in trusted] or [mounted]
    ]
    # The one that ends first.
    result["authority"] = min(
        filter(None, authorities), key=lambda row: row["expires"], default=None
    )
    rows = (
        ("app_certificate", result["app_certificate"]),
        ("authority", result["authority"]),
    )
    for label, row in rows:
        if row is None:
            problems.add(label + "_unreadable")
        elif row["status"] == "expired":
            problems.add(label + "_expired")
        elif row["status"] == "not yet valid":
            problems.add("not_yet_valid")

    ways = {copy["calls"] for copy in result["copies"]}
    if ways & {"plain", "mixed"}:
        encrypted, state, reason = False, "off", "gateway_not_moved"
    else:
        moved = every_copy_moved(result["copies"])
        encrypted, state, reason = (True if moved else None), None, None
    if problems:
        state = "error"
    elif state is None:
        if any(row["status"] == "expires soon" for _, row in rows if row):
            state = "warning"
        else:
            state = "unknown" if encrypted is None else "ok"
    return {
        **result,
        "state": state,
        "encrypted": encrypted,
        "off_reason": reason,
        "problems": sorted(problems),
    }


_state_lock = threading.Lock()
_cache = {}
_reading = set()
# The answer to a reader who arrives while the first read is still running.
READING = {"applies": True, "state": "reading"}


def cached_report(
    environ, install, gateway=None, *, fresh=False, clock=time.monotonic
):
    """``report``, at most once every half minute unless ``fresh``.

    One read runs at a time, and nobody waits for it: a reader who arrives
    meanwhile gets the last answer, which says when it was read. So the view
    holds at most one of the server's threads for as long as a read takes.
    """
    if environ.get("GATEWAY_MODE", "managed") == "existing":
        return report(environ, install)
    key = tuple(name for name, _ in install.targets) if install else ()
    with _state_lock:
        found = _cache.get(key)
        if found and not fresh and clock() - found[0] < CACHE_SECONDS:
            return found[1]
        if key in _reading:
            return found[1] if found else READING
        _reading.add(key)
    try:
        result = report(environ, install, gateway)
        with _state_lock:
            _cache[key] = (clock(), result)
        return result
    finally:
        with _state_lock:
            _reading.discard(key)


def expiry_warnings(environ, now=None):
    """A sentence for each of the link's certificates near or past its end."""
    now = now or datetime.now(timezone.utc)
    found = []
    for setting, label in (
        (CERTIFICATE, "The app's certificate for the gateway's calls"),
        (CA_FILE, "The certificate authority of the gateway's link"),
    ):
        row = _first_certificate(_file(environ.get(setting, "")), now)
        if row and row["status"] == "expires soon":
            found.append(
                f"{label} expires on {row['expires']} ({row['days_left']} days left)."
            )
        elif row and row["status"] == "expired":
            found.append(f"{label} expired on {row['expires']}.")
    return found


def log_expiry_daily(environ, *, sleep=time.sleep):
    """Run in the app's own server process: warn once a day, from the start."""
    while True:
        for sentence in expiry_warnings(environ):
            log.warning("%s", sentence)
        sleep(24 * 60 * 60)
