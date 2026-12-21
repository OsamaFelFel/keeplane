"""``GET /api/usage/reading``: a connection key's own usage, read from its provider.

Whoever may manage connections (a signed-in admin) may read; nobody else. Nothing is
stored: the last answer of each connection is kept in memory for five seconds, so the
route can not be used to hammer a provider. The figure covers the whole key, so it
also moves with other people's use of the same key.
"""

import logging
import os
import threading
import time
import uuid

from common import cost_source
from common.api import admin, failure
from common.errors import StorageUnavailable
from django.db import DatabaseError
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from model_registry import cost_key_usage
from model_registry.models import ProviderConnection
from model_registry.resolved_keys import read_private_key
from rest_framework.decorators import api_view
from rest_framework.response import Response

log = logging.getLogger(__name__)
WINDOW = 5
UNKNOWN = "Connection not found"
NO_READING = "The provider did not give a reading"
_kept = {}
_locks = {}
_guard = threading.Lock()


def reset():
    with _guard:
        _kept.clear()
        _locks.clear()


def find(selector):
    """The connection a request names by id or by name, or None."""
    if not isinstance(selector, str) or not 0 < len(selector) <= 80:
        return None
    try:
        identifier = uuid.UUID(selector)
    except ValueError:
        return ProviderConnection.objects.filter(name=selector).first()
    return ProviderConnection.objects.filter(pk=identifier).first()


def runs_connection(model_id):
    """The model's connection when its usage reading is on and shown to runs, else None."""
    record = ProviderConnection.objects.filter(models__pk=model_id).first()
    if (
        record is None
        or not record.key_name
        or not record.usage_reading
        or cost_key_usage.shown_to(record.usage_reading) != "runs"
    ):
        return None
    return record


def key_id(record):
    """An opaque 16-hex-character name of the connection's key, for a run to tell two
    models on one key apart from two keys. A keyed hash (with the server's secret) of
    the connection's id and its key's fingerprint: it changes when the key is replaced,
    can not be worked out from the id and says nothing about the connection."""
    return salted_hmac(
        "keeplane.usage-reading.key-id",
        str(record.pk) + ":" + record.key_fingerprint,
        algorithm="sha256",
    ).hexdigest()[:16]


def connection_of(record):
    directory, name = os.environ.get("PROVIDER_KEY_DIR", ""), record.key_name
    return cost_source.Connection(
        base_url=record.base_url,
        usage_reading=record.usage_reading,
        key=lambda: read_private_key(directory, name),
    )


def read(record):
    """``(reading or None, reason)``; at most one fetch per connection every WINDOW seconds."""
    token = (
        str(record.pk),
        record.base_url,
        repr(record.usage_reading),
        record.key_name,
    )
    with _guard:
        lock = _locks.setdefault(token[0], threading.Lock())
    with lock:
        held = _kept.get(token[0])
        if held and held[0] == token and time.monotonic() - held[1] < WINDOW:
            return held[2], held[3]
        answer, reason = cost_key_usage.fetch(connection_of(record))
        _kept[token[0]] = (token, time.monotonic(), answer, reason)
        return answer, reason


@never_cache
@api_view(["GET"])
def reading(request):
    _, denied = admin(request)
    if denied:
        return denied
    try:
        record = find(request.query_params.get("connection"))
    except (DatabaseError, StorageUnavailable):
        return failure(503, "Keeplane settings storage is unavailable")
    if record is None or not record.usage_reading or not record.key_name:
        return failure(404, UNKNOWN)
    found, reason = read(record)
    if found is None:
        log.warning("usage reading failed: %s", reason)
        return failure(503, NO_READING)
    return Response(
        {
            "connection": str(record.pk),
            "usage_usd": format(found.usage_usd, "f"),
            "limit_usd": None
            if found.limit_usd is None
            else format(found.limit_usd, "f"),
            "taken_at": found.taken_at.isoformat(),
        }
    )
