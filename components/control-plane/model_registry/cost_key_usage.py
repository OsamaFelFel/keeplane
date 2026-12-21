"""The ``key-usage-endpoint`` cost source: question 2, the key's own usage.

A provider can say what a key has spent: one GET on its own address answers a usage
figure and sometimes a limit. The fetch runs in its own worker process
(``key_usage_http.py``); the key reaches it only on stdin. The figure covers the whole
key, so it also moves with other people's use of the same key.
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

from common import cost_source

from .key_usage_http import REASONS, valid_reading

TIMEOUT = 8
LIMIT = 8192
# Kinds that send the key as ``Authorization: Bearer``, as the gateway does for them.
BEARER_KINDS = ("openai", "openai_compatible")


def setting_refusal(reading, keyed, address, kind):
    """A plain message when ``reading`` may not be set on this connection, else None."""
    if reading is None:
        return None
    if not valid_reading(reading):
        return (
            "Give the usage reading as a path starting with /, a usage field and "
            "optionally a limit field"
        )
    if (
        not keyed
        or not isinstance(address, str)
        or not address.startswith("https://")
        or target(address) is None
    ):
        return "The usage reading needs a connection with a key and an https:// address"
    if kind not in BEARER_KINDS:
        return "The usage reading is not available for this kind of connection"
    return None


def target(address):
    """``(host, port)`` of an https address, or None."""
    try:
        parts = urlsplit(address)
        port = 443 if parts.port is None else parts.port
    except (ValueError, AttributeError, TypeError):
        return None
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or not 0 < port < 65536
    ):
        return None
    return parts.hostname, port


def decimal(text):
    try:
        found = Decimal(text)
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not found.is_finite() or found < 0:
        return None
    return Decimal(0) if found == 0 else found


def fetch(connection, timeout=TIMEOUT):
    """``(Reading or None, reason)``: the reason is a fixed code, never network text."""
    if not isinstance(connection, cost_source.Connection):
        return None, "invalid_request"
    reading, where = connection.usage_reading, target(connection.base_url)
    if where is None or not valid_reading(reading) or connection.key is None:
        return None, "invalid_request"
    try:
        key = connection.key().for_provider()
    except Exception:
        return None, "key_unavailable"
    config = {
        "host": where[0],
        "port": where[1],
        "path": reading["path"],
        "usage_field": reading["usage_field"],
        "limit_field": reading.get("limit_field"),
        "timeout": timeout,
        "key": key,
    }
    worker = Path(__file__).with_name("key_usage_http.py")
    # The worker gets the server's environment without Python's own switches and
    # without a TLS key log; the certificate trust variables stay.
    environment = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith("PYTHON") and name != "SSLKEYLOGFILE"
    }
    try:
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", str(worker)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            env=environment,
        )
    except OSError:
        return None, "unreachable"
    try:
        out, _ = process.communicate(json.dumps(config).encode(), timeout=timeout + 2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=1)
        return None, "timeout"
    except BaseException:
        process.kill()
        process.wait(timeout=1)
        raise
    if process.returncode != 0:
        return None, REASONS.get(process.returncode, "unreachable")
    try:
        answer = json.loads(out[:LIMIT])
        usage = decimal(answer["usage"])
        limit = None if answer["limit"] is None else decimal(answer["limit"])
        if usage is None or (answer["limit"] is not None and limit is None):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return None, "no_usage"
    return (
        cost_source.Reading(usage, limit, datetime.now(timezone.utc), None),
        "ok",
    )


class KeyUsageEndpoint(cost_source.Source):
    id = "key-usage-endpoint"
    answers = frozenset({cost_source.READING})

    def reading(self, connection):
        """The key's own usage, or None when the connection has no reading or it failed."""
        return fetch(connection)[0]
