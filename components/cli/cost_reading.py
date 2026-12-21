"""Ask the server for the usage reading of the key behind a model (a run counts it).

``read`` asks ``GET /api/runtime/usage/reading`` the way the CLI asks its other runtime
routes. It answers a ``RunReading`` or None, and never raises: a refusal, an outage, a
transport error or any answer that is not exactly what the route gives is None. Money
is ``Decimal``, read from text, never a float.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

if __package__:
    from . import server_connection
    from .cost_source import Reading
else:
    import server_connection
    from cost_source import Reading

FIELDS = {"key_id", "usage_usd", "limit_usd", "taken_at"}
KEY_ID = re.compile(r"[0-9a-f]{16}")
MONEY = re.compile(r"[0-9]{1,15}(\.[0-9]{1,20})?")


@dataclass(frozen=True)
class RunReading:
    """``key_id`` names the key without naming the connection: two models on one key
    have the same one."""

    key_id: str
    reading: Reading


def money(value):
    if not isinstance(value, str) or MONEY.fullmatch(value) is None:
        return None
    try:
        found = Decimal(value)
    except InvalidOperation:
        return None
    return found if found.is_finite() and found >= 0 else None


def parse(body):
    data = json.loads(body)
    if not isinstance(data, dict) or set(data) != FIELDS:
        return None
    key_id = data["key_id"]
    usage = money(data["usage_usd"])
    limit = None if data["limit_usd"] is None else money(data["limit_usd"])
    taken = data["taken_at"]
    if (
        not isinstance(key_id, str)
        or KEY_ID.fullmatch(key_id) is None
        or usage is None
        or (data["limit_usd"] is not None and limit is None)
        or not isinstance(taken, str)
        or len(taken) > 64
    ):
        return None
    when = datetime.fromisoformat(taken)
    if when.tzinfo is None or when.utcoffset() is None:
        return None
    return RunReading(key_id, Reading(usage, limit, when, None))


def lookup(session, model, project_id):
    """``(reading or None, off)``: ``off`` is True when the server answered that there is
    no reading for this model (its one 404: the setting is off or not for runs, no such
    model, none offered), so a run need not ask again. One request, the reading GET."""
    try:
        body = server_connection.request(
            session.issuer,
            "/api/runtime/usage/reading",
            session.access_token,
            query={"model": model, "project_id": project_id},
        )
        return parse(body), False
    except server_connection.ConnectionError as error:
        return None, getattr(error, "status", None) == 404
    except Exception:  # noqa: BLE001 - no reading, whatever the reason
        return None, False


def read(session, model, project_id):
    """The reading for ``model`` in ``project_id``, or None. ``session`` has ``issuer``
    (the server's address) and ``access_token`` (the runtime bearer)."""
    return lookup(session, model, project_id)[0]
