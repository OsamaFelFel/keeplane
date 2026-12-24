"""The temporary models a key replacement checks a key with, and their cleanup.

A replacement registers ``keeplane-keycheck-<32 hex>`` to prove a new key, then
removes it. The first 8 of the 32 are the Unix time it started, so that the
cleanup of one request never touches a check another may still be using. That removal goes through the gateway's address, so it can reach a
copy that cannot write the store just then; the row then stays. It is removed
here, only through the gateway's admin interface: rows with exactly that name
shape and no approval, with their key file when nothing else uses it.
"""

import logging
import re
import secrets
import time

from integrations.gateway.selection import as_gateway

from django.db.models import Q

from .models import DeveloperProviderKey, ProviderConnection

PREFIX = "keeplane-keycheck-"
CHECK_NAME = re.compile(PREFIX + "[0-9a-f]{32}")
# The waits between attempts at a gateway write that must not be lost: the
# gateway's address can reach a copy that cannot write just then.
ATTEMPT_WAITS = (0, 0.25, 0.5, 1.0, 2.0)
# A check younger than this may belong to a replacement still running.
RUNNING_SECONDS = 15 * 60
# How far another app replica's clock may be ahead of this one's.
CLOCK_AHEAD_SECONDS = 60
# What removing a request's own check came to.
REMOVED, GONE, LEFT = "removed", "gone", "left"
CHECK_GONE = (
    "The temporary check model was removed before Keeplane finished with it. "
    "Nothing was changed. Try again."
)

log = logging.getLogger(__name__)


def is_check_row(model_id):
    return bool(CHECK_NAME.fullmatch(model_id))


def new_check_name():
    return f"{PREFIX}{int(time.time()):08x}{secrets.token_hex(12)}"


def may_be_running(model_id, now):
    """A time further ahead than a clock's error counts as old: earlier names
    were wholly random."""
    started = int(model_id[len(PREFIX) : len(PREFIX) + 8], 16)
    return -CLOCK_AHEAD_SECONDS <= now - started < RUNNING_SECONDS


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


def remove_own_check(read, withdraw, expected, *, sleep=None):
    """Remove the caller's check model, knowing whether the caller removed it.

    ``read`` gives its stored definition, {} when there is none, or None when
    the store was not read; ``withdraw`` gives the delete's status. REMOVED
    only when this delete answered 200, or an earlier delete of ours had no
    clear answer and the row is gone. GONE when something else removed it
    first: its key file may be gone too, so the caller must change nothing.
    """
    unclear = False
    for pause in ATTEMPT_WAITS:
        (sleep or time.sleep)(pause)
        entry = read()
        if entry is None:
            continue
        if not entry:
            return REMOVED if unclear else GONE
        if entry != expected:
            return LEFT
        status = withdraw()
        if status == 200:
            return REMOVED
        unclear = unclear or status >= 500
    return LEFT


def remove_leftover_checks(
    connections, key_directory, approved, *, own=None, sleep=None
):
    """Remove leftover check rows seen through any of ``connections``.

    ``approved(model_id)`` says whether Keeplane holds an approval. A check that
    may still be running is left alone, unless it is ``own``, the caller's.
    Returns the names that could not be removed; they are logged and never
    block anything.
    """
    now = time.time()
    seen, rows_in_use = {}, []
    for connection in connections:
        rows = _rows(as_gateway(connection))
        if rows is None:
            continue
        for row in rows:
            identifier = row.get("id")
            if (
                isinstance(identifier, str)
                and is_check_row(identifier)
                and (identifier == own or not may_be_running(identifier, now))
            ):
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
        # Developers' own keys are in the same folder.
        if DeveloperProviderKey.objects.filter(
            Q(key_name=name) | Q(pending_key_name=name)
        ).exists():
            return
        gateway.remove_provider_key(key_directory, path)
    except Exception as error:  # noqa: BLE001 - cleanup never blocks
        log.warning("A leftover key file was kept (%s)", type(error).__name__)
