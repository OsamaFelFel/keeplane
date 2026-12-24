"""What each managed gateway copy shows now, for Ask and the admin's view.

Both read each copy through its own address with the app's own reads: the
stored rows, the models it has loaded and, once models are enrolled, its
applied config, and its confirmed guard declaration (the guard-status row, or
the Docker preview's declaration file). Nothing is written to the gateway.

Ask uses a model only when ``ready_everywhere``. The view (``report``) puts
each copy in one state. Copies are named, never addressed, and nothing a
gateway answers is passed on except model names.

Customer-run mode, and a managed gateway with no guard to compare with, never
reach these reads: see ``protected_install``.
"""

import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import DatabaseError
from django.utils import timezone
from integrations.gateway.selection import as_gateway

from .fingerprints import fingerprint
from .guard_status import copy_declaration, per_copy_check
from .installed_runtime import MODEL_ID, manifest, supported_format
from .key_checks import is_check_row
from .loaded_confirm import copy_name
from .models import ModelApproval, ModelChange
from .policy import ModelPolicyUnavailable

# A request waits this long for the copies; a copy that has not answered by
# then counts as not read.
ASK_SECONDS = 8.0
# Long enough for three store reads that each run into the read's own limit.
VIEW_SECONDS = 22.0
# A copy that fails this many reads of the store in a row, this far apart,
# cannot read the store.
STORE_READS = 3
STORE_PAUSE = 1.0
# The longest a fingerprint may take to move after a change before the copy is
# shown as behind. The enroller's own hold is shorter (ADR 027).
FINGERPRINT_SECONDS = 300
# A change that every copy has shown stays listed this long.
RECENT_SECONDS = 24 * 60 * 60
CACHE_SECONDS = 5.0
# What a copy may list. More, or anything that isn't a name, is not read.
MAX_NAMES = 1000
MAX_NAME = 256

UP_TO_DATE = "up_to_date"
NOT_YET_SHOWN = "not_yet_shown"
BEHIND = "behind"
UNREADABLE = "unreadable"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProtectedInstall:
    """The copies to read and how each one's confirmed declaration is read."""

    # ``(name, connection)``; the name is None for the preview's one gateway.
    targets: list
    declaration: object


def protected_install(gateway_mode, gateway, copies):
    """The install these reads apply to, or None where nothing changes.

    With the per-copy check on, a missing or unusable copy list gives no
    targets: no model is then ready on every copy. The Docker preview lists no
    copy and reads its one gateway.
    """
    if gateway_mode != "managed":
        return None
    listed = list(getattr(copies, "copies", ()))
    misconfigured = getattr(copies, "misconfigured", False)
    if per_copy_check():
        targets = (
            []
            if misconfigured
            else [
                (copy_name(copy, position), copy)
                for position, copy in enumerate(listed, start=1)
            ]
        )

        def declared(name):
            return _declaration(copy_declaration(name))

    elif settings.RUNTIME_GUARD_MANIFEST_FILE and not listed and not misconfigured:
        targets = [(None, gateway)]

        def declared(name):
            return _declaration(
                lambda: manifest(settings.RUNTIME_GUARD_MANIFEST_FILE)
            )

    else:
        return None
    return ProtectedInstall(targets, declared)


def _declaration(read):
    try:
        return read()
    except ModelPolicyUnavailable:
        return None


def _named(names):
    """``names`` when they are a believable list of model names, else an error."""
    names = list(names)
    if len(names) > MAX_NAMES or not all(
        isinstance(name, str) and len(name) <= MAX_NAME for name in names
    ):
        raise ValueError("The copy's model names cannot be read")
    return set(names)


def _stored(gateway):
    """The copy's stored model rows, or None when it cannot read them."""
    try:
        status, body = gateway.current_model_definitions()
        if status != 200:
            return None
        rows = body["resources"]
        _named(row["id"] for row in rows)
        return rows
    except Exception as error:  # noqa: BLE001 - unread is unread
        log.warning("A gateway copy's store read failed (%s)", type(error).__name__)
        return None


def _loaded(gateway):
    try:
        loaded = gateway.read_loaded_models(timeout=3)
        _named(loaded.names)
        return loaded
    except Exception as error:  # noqa: BLE001 - unread is unread
        log.warning("A gateway copy could not be read (%s)", type(error).__name__)
        return None


def _parallel(targets, read, seconds):
    """``read(gateway)`` for each target; None for one that did not finish."""
    pool = ThreadPoolExecutor(max_workers=max(1, len(targets)))
    try:
        futures = [pool.submit(read, as_gateway(copy)) for _, copy in targets]
        done, _ = wait(futures, timeout=seconds)
        return [future.result() if future in done else None for future in futures]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _shows(declaration, loaded, model_id, approval):
    """Whether the copy's guard carries the approval, for the state it has now."""
    if not declaration or loaded.applied is None:
        return False
    row = declaration["models"].get(model_id)
    return bool(
        row
        and declaration["applied_digest"] == loaded.digest
        and row["fingerprint"] == approval["gateway_fingerprint"]
        and row["key_choice"] == approval["key_choice"]
    )


def ready_everywhere(install, model_id, approval, file_config):
    """Whether every copy shows this model as it is approved, read now.

    A copy counts only when it reads the approved definition from the store,
    has the model loaded and its confirmed guard carries the approved
    fingerprint and key choice for the applied state it has now. A model that
    only the gateway's own file defines is never enrolled, so each copy has to
    read the store and list it. No copy to read is never ready.
    """
    if not install.targets:
        return False

    def read(gateway):
        rows = _stored(gateway)
        if rows is None:
            return None
        return rows, _loaded(gateway)

    for (name, _), result in zip(
        install.targets,
        _parallel(install.targets, read, ASK_SECONDS),
        strict=True,
    ):
        if result is None or result[1] is None:
            return False
        rows, loaded = result
        revision = fingerprint(model_id, rows, file_config)
        if revision != approval["gateway_fingerprint"] or model_id not in loaded.names:
            return False
        if revision.startswith("file-owned:"):
            continue
        if not _shows(install.declaration(name), loaded, model_id, approval):
            return False
    return True


# -- the admin's view --------------------------------------------------------


@dataclass
class CopyRead:
    loaded: object = None
    rows: list | None = None
    file_models: set | None = None
    reload_failed: bool = False


def _file_models(gateway):
    """The models of the copy's own configuration file, or None when unread."""
    try:
        status, body = gateway.loaded_config()
        if status != 200:
            return None
        return _named(row["name"] for row in (body.get("llm") or {}).get("models") or [])
    except Exception as error:  # noqa: BLE001 - unread is unread
        log.warning("A gateway copy's file was not read (%s)", type(error).__name__)
        return None


def _reload_failed(gateway):
    """A reload the copy reports as failed. Its text goes to the log only."""
    try:
        status, body = gateway.runtime_health()
        reload = body["configReload"] if status == 200 else None
        if reload is None or reload["synchronized"] is True:
            return False
        log.warning("A gateway copy reports a failed reload: %r", reload.get("lastError"))
        return True
    except Exception as error:  # noqa: BLE001 - not a proof of anything
        log.warning("A gateway copy's health was not read (%s)", type(error).__name__)
        return False


def _read_copy(gateway, sleep):
    loaded = _loaded(gateway)
    if loaded is None:
        return CopyRead()
    rows = _stored(gateway)
    for _ in range(STORE_READS - 1):
        if rows is not None:
            break
        sleep(STORE_PAUSE)
        rows = _stored(gateway)
    return CopyRead(loaded, rows, _file_models(gateway), _reload_failed(gateway))


def _definition_matches(gateway, loaded, value):
    try:
        return gateway.loaded_definition_matches(loaded, value)
    except Exception:  # noqa: BLE001 - an unexpected shape is not a match
        return False


# By copy and model: the state a wait with no time of its own is waiting from,
# and when this process first saw it.
_seen = {}


def report(install, file_config, *, now=None, sleep=time.sleep, seen=None):
    """Each copy's state, from reads made now. Names only: see the module note."""
    now = now or timezone.now()
    seen = _seen if seen is None else seen
    approvals = {
        row["model_id"]: row
        for row in ModelApproval.objects.values(
            "model_id", "key_choice", "gateway_fingerprint"
        )
    }
    changes = {
        row["model_id"]: row
        for row in ModelChange.objects.values("model_id", "kind", "changed_at")
    }
    reads = _parallel(
        install.targets, lambda gateway: _read_copy(gateway, sleep), VIEW_SECONDS
    )
    declarations = [install.declaration(name) for name, _ in install.targets]
    # The store is shared: any copy's read of it tells what should be there.
    stored = next(
        (read.rows for read in reads if read and read.rows is not None), None
    )
    never, unenrolled, leftover = [], set(), []
    if stored is not None:
        values = {row["id"]: row.get("value") for row in stored}
        for model_id, approval in approvals.items():
            revision = fingerprint(model_id, stored, file_config)
            if revision != approval["gateway_fingerprint"]:
                # Changed or gone in the gateway: set it up again in Models.
                unenrolled.add(model_id)
            elif revision.startswith("file-owned:"):
                unenrolled.add(model_id)
            elif not MODEL_ID.fullmatch(model_id) or not supported_format(
                model_id, values[model_id]
            ):
                unenrolled.add(model_id)
                never.append(model_id)
        leftover = sorted(
            model_id
            for model_id in values
            if is_check_row(model_id) and model_id not in approvals
        )
    copies, waiting = [], set()
    # The enroller's hold starts again at every change, of any model.
    latest = max((row["changed_at"] for row in changes.values()), default=None)
    for number, ((name, copy), read, declaration) in enumerate(
        zip(install.targets, reads, declarations, strict=True), start=1
    ):
        problems, pending = [], []
        if read is None or read.loaded is None or read.file_models is None:
            state = UNREADABLE
            waiting.update(changes)
        else:
            gateway = as_gateway(copy)
            loaded = read.loaded
            if read.reload_failed:
                problems.append({"kind": "reload_failed"})
            if read.rows is None:
                problems.append({"kind": "store"})
                waiting.update(changes)
            else:
                values = {row["id"]: row.get("value") for row in read.rows}
                expected = set(values) | read.file_models
                for model_id in sorted(expected - loaded.names):
                    problems.append({"kind": "not_loaded", "model": model_id})
                for model_id in sorted(loaded.names - expected):
                    problems.append({"kind": "still_loaded", "model": model_id})
                for model_id in sorted(set(values) & loaded.names):
                    if loaded.applied is not None and (
                        _definition_matches(gateway, loaded, values[model_id])
                        is False
                    ):
                        problems.append(
                            {"kind": "old_definition", "model": model_id}
                        )
            waiting.update(
                item["model"] for item in problems if item.get("model") is not None
            )
            found = _pending(approvals, unenrolled, declaration, loaded, changes)
            awaited = _awaited(found, approvals, declaration, loaded)
            pending = _timed(name, awaited, latest, seen, now)
            waiting.update(item["model"] for item in pending if item["model"])
            if any(item["model"] is None for item in pending):
                # The guard is for another state: nothing is shown yet.
                waiting.update(changes)
            late = any(item["seconds_left"] == 0 for item in pending)
            if problems or late:
                state = BEHIND
            elif pending:
                state = NOT_YET_SHOWN
            else:
                state = UP_TO_DATE
        copies.append(
            {
                "name": name or "The gateway",
                "state": state,
                "problems": problems,
                "changes": pending,
            }
        )
    recent = [
        {
            "model": model_id,
            "kind": change["kind"],
            "since": change["changed_at"].isoformat(),
        }
        for model_id, change in sorted(changes.items())
        if (now - change["changed_at"]).total_seconds() < RECENT_SECONDS
        and model_id not in waiting
        and model_id not in unenrolled
    ]
    return {
        "applies": True,
        "copies": copies,
        # Shown by every copy only when there is a copy to show it.
        "shown": recent if install.targets else [],
        "never_enrolled": sorted(never),
        "leftover_checks": leftover,
    }


def _pending(approvals, unenrolled, declaration, loaded, changes):
    """What this copy's guard does not carry yet: ``(model, saved change)``.

    The model is None when the guard is for another state of the gateway and
    nothing Keeplane saved explains it.
    """
    listed = declaration["models"] if declaration else {}
    pending, other = [], False
    for model_id, approval in sorted(approvals.items()):
        if model_id in unenrolled:
            continue
        row = listed.get(model_id)
        if (
            row is None
            or row["fingerprint"] != approval["gateway_fingerprint"]
            or row["key_choice"] != approval["key_choice"]
        ):
            pending.append((model_id, changes.get(model_id)))
        elif loaded.applied is None or declaration["applied_digest"] != loaded.digest:
            other = True
    # A removed model the guard still lists.
    for model_id in sorted(set(listed) - set(approvals)):
        change = changes.get(model_id)
        pending.append(
            (model_id, change if change and change["kind"] == "removed" else None)
        )
    if other and not pending:
        pending.append((None, None))
    return pending


def _awaited(found, approvals, declaration, loaded):
    """Each wait as ``(model, saved change, state waited for)``.

    The state is what the guard has to carry, and is None for a wait counted
    from a saved change alone. It is set where no saved change tells when the
    wait began: none was recorded, or the copy has no confirmed guard just now,
    as while its enroller replaces one.
    """
    waits = []
    for model_id, change in found:
        state = None
        if change is None or declaration is None:
            approval = approvals.get(model_id)
            state = (
                loaded.digest,
                approval and approval["gateway_fingerprint"],
                approval and approval["key_choice"],
            )
        waits.append((model_id, change, state))
    return waits


def _timed(name, found, latest, seen, now):
    """Each wait with its own "since" and the time left of the common wait.

    The wait is counted from the latest saved change of any model. A wait with a
    ``state`` is also not late until that same state has been seen that long:
    nobody knows when it began.
    """
    waits, watched = [], set()
    for model_id, change, state in found:
        started = latest
        if state is not None:
            watched.add((name, model_id))
            before, first = seen.get((name, model_id), (None, now))
            if before != state:
                first = now
            seen[(name, model_id)] = (state, first)
            started = max(first, latest) if latest else first
        left = math.ceil(FINGERPRINT_SECONDS - (now - started).total_seconds())
        waits.append(
            {
                "model": model_id,
                "kind": change["kind"] if change else None,
                "since": change["changed_at"].isoformat() if change else None,
                "seconds_left": max(0, min(FINGERPRINT_SECONDS, left)),
            }
        )
    for key in [key for key in seen if key[0] == name and key not in watched]:
        del seen[key]
    return waits


def _forget_shown_removals(result, now):
    """Drop a removed model's saved time once every copy has shown it gone.

    It stays listed as shown for a day first, so the table holds the models set
    up and the removals of the last day.
    """
    if not result["copies"] or any(
        row["state"] != UP_TO_DATE for row in result["copies"]
    ):
        return
    ModelChange.objects.filter(
        kind=ModelChange.REMOVED,
        changed_at__lt=now - timedelta(seconds=RECENT_SECONDS),
    ).delete()


_cache_lock = threading.Lock()
_cache = {}


def cached_report(install, file_config, *, clock=time.monotonic):
    """``report``, at most once every few seconds; one reader at a time."""
    key = tuple(name for name, _ in install.targets)
    with _cache_lock:
        found = _cache.get(key)
        if found and clock() - found[0] < CACHE_SECONDS:
            return found[1]
        try:
            result = report(install, file_config)
        except DatabaseError:
            return None
        try:
            _forget_shown_removals(result, timezone.now())
        except DatabaseError:
            log.warning("Old removal times were not dropped")
        _cache[key] = (clock(), result)
        return result
