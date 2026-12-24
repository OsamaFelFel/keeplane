"""The temporary models a key replacement checks a key with, and their cleanup.

A replacement registers ``keeplane-keycheck-<32 hex>`` to prove a new key, then
removes it. That removal goes through the gateway's address, so it can reach a
copy that cannot write the store just then; the row then stays. It is removed
here, only through the gateway's admin interface: rows with exactly that name
shape and no approval, with their key file when nothing else uses it.
"""

import logging
import re
import time

from integrations.gateway.selection import as_gateway

from .models import ProviderConnection

PREFIX = "keeplane-keycheck-"
CHECK_NAME = re.compile(PREFIX + "[0-9a-f]{32}")
# The waits between attempts at a gateway write that must not be lost: the
# gateway's address can reach a copy that cannot write just then.
ATTEMPT_WAITS = (0, 0.25, 0.5, 1.0, 2.0)

log = logging.getLogger(__name__)


def is_check_row(model_id):
    return bool(CHECK_NAME.fullmatch(model_id))


def persist(attempt, *, sleep=None):
    """``attempt()`` until it answers true, a few times; its last answer."""
    for wait in ATTEMPT_WAITS:
        (sleep or time.sleep)(wait)
        if attempt():
            return True
    return False


def _rows(gateway):
    try:
        status, body = gateway.list_model_definitions()
        return body["resources"] if status == 200 else None
    except Exception:  # noqa: BLE001 - a copy that cannot be read is skipped
        return None


def remove_leftover_checks(connections, key_directory, approved, *, sleep=None):
    """Remove leftover check rows seen through any of ``connections``.

    ``approved(model_id)`` says whether Keeplane holds an approval. Returns the
    names that could not be removed; they are logged and never block anything.
    """
    seen, rows_in_use = {}, []
    for connection in connections:
        rows = _rows(as_gateway(connection))
        if rows is None:
            continue
        for row in rows:
            identifier = row.get("id")
            if isinstance(identifier, str) and is_check_row(identifier):
                if not approved(identifier):
                    seen.setdefault(identifier, row.get("value") or {})
            else:
                rows_in_use.append(row.get("value") or {})
    if not seen:
        return []
    kept = []
    for identifier, value in sorted(seen.items()):

        def gone():
            for connection in connections:
                gateway = as_gateway(connection)
                try:
                    status, _ = gateway.withdraw_model(identifier)
                except Exception:  # noqa: BLE001 - try the next copy
                    continue
                if status == 200:
                    return True
            return False

        if not persist(gone, sleep=sleep):
            kept.append(identifier)
            log.warning("A leftover key check model was not removed: %s", identifier)
            continue
        _remove_unused_key(
            as_gateway(connections[0]), key_directory, value, rows_in_use
        )
    return kept


def _remove_unused_key(gateway, key_directory, value, rows_in_use):
    """Delete the removed row's key file unless a model or connection uses it."""
    try:
        path = gateway.provider_key_file(value)
        if not path or not gateway.manages_provider_key(key_directory, path):
            return
        if any(gateway.provider_key_file(other) == path for other in rows_in_use):
            return
        name = str(path).rsplit("/", 1)[-1]
        if ProviderConnection.objects.filter(key_name=name).exists():
            return
        gateway.remove_provider_key(key_directory, path)
    except Exception as error:  # noqa: BLE001 - cleanup never blocks
        log.warning("A leftover key file was kept (%s)", type(error).__name__)
