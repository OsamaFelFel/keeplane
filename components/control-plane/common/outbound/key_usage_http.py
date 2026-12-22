"""Owned worker that reads one key's own usage from its provider.

The secret arrives only on stdin. One GET on the connection's own scheme, host and
port plus the configured path; https only, no redirect, no proxy. Only two numbers
leave this process, on stdout; every failure is an exit code from a fixed list, never
text from the network layer. The parent imports the checks below, so setting time
and fetch time use one definition.
"""

import http.client
import json
import re
import ssl
import sys
from decimal import Decimal, InvalidOperation

MAX_ANSWER = 65536
MAX_TIMEOUT = 8
PATH = re.compile(r"/[A-Za-z0-9._/-]*")
PART = re.compile(r"[A-Za-z0-9_]{1,40}")
HOST = re.compile(r"[A-Za-z0-9.-]{1,253}")
# Exit codes: the fixed reason of a failure (0 is a reading).
REASONS = {
    2: "invalid_request",
    3: "unreachable",
    4: "not_ok",
    5: "too_large",
    6: "not_json",
    7: "no_usage",
}


def valid_path(value):
    """The path of a usage reading: one leading slash, plain characters, no query."""
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 200
        and PATH.fullmatch(value) is not None
        and ".." not in value
        and "//" not in value
    )


def valid_field(value):
    """A dotted field path: at most four parts of letters, digits and underscores."""
    if not isinstance(value, str):
        return False
    parts = value.split(".")
    return 1 <= len(parts) <= 4 and all(PART.fullmatch(part) for part in parts)


def valid_reading(value):
    """True for the stored setting: path, usage_field and an optional limit_field."""
    return (
        isinstance(value, dict)
        and set(value) <= {"path", "usage_field", "limit_field"}
        and {"path", "usage_field"} <= set(value)
        and valid_path(value["path"])
        and valid_field(value["usage_field"])
        and (value.get("limit_field") is None or valid_field(value["limit_field"]))
    )


def valid_key(value):
    return (
        isinstance(value, str)
        and 12 <= len(value) <= 512
        and all(33 <= ord(char) <= 126 for char in value)
    )


def number(value):
    """A finite, non-negative Decimal from a JSON number; None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return None
    try:
        found = Decimal(value)
    except InvalidOperation:
        return None
    if not found.is_finite() or found < 0:
        return None
    if found == 0:
        return Decimal(0)  # never "-0.0"
    if found.adjusted() > 15 or found.as_tuple().exponent < -20:
        return None
    return found


def reject(_):
    raise ValueError


def pick(answer, field):
    for part in field.split("."):
        if not isinstance(answer, dict) or part not in answer:
            return None
        answer = answer[part]
    return answer


def text(found):
    return format(found, "f")


def make_context():
    """The TLS context: certificate and host name checked, TLS 1.2 or later.

    The worker runs with ``-I`` and the parent strips ``SSLKEYLOGFILE``, so no key log
    is written.
    """
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def fetch(config):
    """``(code, usage, limit)``: 0 and two texts, or a failure code."""
    host, port, path = config.get("host"), config.get("port"), config.get("path")
    key = config.get("key")
    reading = {
        "path": path,
        "usage_field": config.get("usage_field"),
        "limit_field": config.get("limit_field"),
    }
    timeout = config.get("timeout", MAX_TIMEOUT)
    if (
        not isinstance(host, str)
        or HOST.fullmatch(host) is None
        or type(port) is not int
        or not 0 < port < 65536
        or not valid_reading(reading)
        or not valid_key(key)
        or type(timeout) not in (int, float)
        or not 0 < timeout <= MAX_TIMEOUT
    ):
        return 2, None, None
    try:
        context = make_context()
        connection = http.client.HTTPSConnection(
            host, port, timeout=timeout, context=context
        )
        try:
            connection.request(
                "GET",
                path,
                headers={
                    "Authorization": "Bearer " + key,
                    "Accept": "application/json",
                },
            )
            response = connection.getresponse()
            if response.status != 200:
                return 4, None, None
            kind = response.getheader("Content-Type", "").split(";")[0].strip().lower()
            if kind != "application/json" and not kind.endswith("+json"):
                return 6, None, None
            raw = response.read(MAX_ANSWER + 1)
        finally:
            connection.close()
    except Exception:
        return 3, None, None
    if len(raw) > MAX_ANSWER:
        return 5, None, None
    try:
        answer = json.loads(raw, parse_float=Decimal, parse_constant=reject)
    except Exception:
        return 6, None, None
    used = number(pick(answer, reading["usage_field"]))
    if used is None:
        return 7, None, None
    limit = None
    if reading["limit_field"] is not None:
        raw_limit = pick(answer, reading["limit_field"])
        if raw_limit is not None:
            limit = number(raw_limit)
            if limit is None:
                return 7, None, None
    return 0, text(used), None if limit is None else text(limit)


if __name__ == "__main__":
    try:
        code, used, limit = fetch(json.loads(sys.stdin.buffer.read(8193)))
    except Exception:
        code, used, limit = 2, None, None
    if code == 0:
        sys.stdout.write(json.dumps({"usage": used, "limit": limit}))
        sys.stdout.flush()
    sys.exit(code)
