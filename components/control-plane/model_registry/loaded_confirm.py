"""What each managed gateway copy has loaded, after a model change.

The copy check in ``GatewayCopies.confirm`` reads the shared model store, which
shows a change even on a copy that has not loaded it. This step runs after it,
for the managed gateway only, and reads what each copy itself has loaded:

- A missing model name proves that a copy lacks an added model, or has dropped a
  removed one. A name that is present proves nothing about an addition, so the
  stored definition is compared with the copy's applied read.
- A key cannot be read from a copy, and with nothing enrolled only names can.
  There the proof is the copy's own confirmed declaration (its guard-status
  row, or the preview's declaration file): the expected fingerprint, taken
  from the applied state the copy has now. The declaration is written only
  after the approval is saved.

A copy therefore *contradicts* a change (the model is absent, its definition is
the old one, it is still there, or the copy cannot be read), has *shown* it, or
has *not yet shown* it. A change is confirmed only when at least one copy was
read and every copy has shown it.

Customer-run mode never reaches this module's step: see ``managed_step``.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from ipaddress import ip_address
from urllib.parse import urlsplit

from django.conf import settings
from integrations.gateway.interface import AppliedStateUnavailable
from integrations.gateway.selection import as_gateway

from .guard_status import copy_declaration, per_copy_check, valid_copy_name
from .installed_runtime import manifest
from .policy import ModelPolicyUnavailable

NOT_LOADED = "not loaded"
OLD_DEFINITION = "old definition"
STILL_LOADED = "still loaded"
UNREADABLE = "cannot be read"
NOT_YET = "not yet shown"
# How long a request waits for the copies to stop contradicting a change, and
# for an added model's declaration after its approval. Both are counted from
# the step's first read, so that the admin dialog is not kept waiting.
DEADLINE_SECONDS = 4.0
SETTLE_SECONDS = 6.0
PAUSE_SECONDS = 0.5
READ_SECONDS = 3.0

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Expected:
    """One model as every copy should have it."""

    model_id: str
    # The stored definition; None for a model the gateway's own file defines,
    # of which only the name can be checked, and for a removed model.
    definition: dict | None = None
    fingerprint: str = ""
    key_choice: str = "none"
    removed: bool = False
    # A model being added: the only change a copy that shows names alone may
    # leave unshown while another copy shows its applied configuration.
    added: bool = False

    @property
    def needs_declaration(self):
        """Whether the change carries what the applied read never shows: a key."""
        return self.key_choice != "none" or bool((self.definition or {}).get("auth"))


@dataclass(frozen=True)
class Shown:
    """What the copies showed. Copies are named, never addressed."""

    total: int
    # ``(copy name or None, reason)``: loaded state that contradicts the change.
    behind: tuple = ()
    # The same, for copies that contradict nothing but have not shown it.
    pending: tuple = ()

    @property
    def confirmed(self):
        return self.total > 0 and not self.behind and not self.pending


def copy_name(copy, position):
    """The copy's own name, its number in the list, or None for the only gateway."""
    if position is None:
        return None
    try:
        host = urlsplit(copy.base_url).hostname or ""
    except (AttributeError, ValueError):
        host = ""
    try:
        ip_address(host)
    except ValueError:
        name = host.split(".", 1)[0]
        if valid_copy_name(name):
            return name
    return str(position)


def assess(expected, loaded, declaration, gateway):
    """One copy and one model: None when shown, else ``(reason, contradicts)``."""
    listed = expected.model_id in loaded.names
    if expected.removed:
        return (STILL_LOADED, True) if listed else None
    if not listed:
        return NOT_LOADED, True
    if expected.definition is None:
        return None
    matches = gateway.loaded_definition_matches(loaded, expected.definition)
    if matches is False:
        return OLD_DEFINITION, True
    if matches and not expected.needs_declaration:
        return None
    # A declaration counts only for the applied state the copy has now.
    if declaration and loaded.digest and declaration["applied_digest"] == loaded.digest:
        row = declaration["models"].get(expected.model_id)
        if (
            row
            and row["fingerprint"] == expected.fingerprint
            and row["key_choice"] == expected.key_choice
        ):
            return None
    return NOT_YET, False


class LoadedConfirm:
    """The step, for one admin request."""

    def __init__(
        self, targets, declaration, *, sleep=time.sleep, clock=time.monotonic
    ):
        # ``(name, connection)`` for each copy; ``declaration(name)`` answers
        # the copy's confirmed declaration or None.
        self.targets, self.declaration = list(targets), declaration
        self.sleep, self.clock = sleep, clock
        self.begun = None

    def check(self, expected, *, wait_for_copies=True):
        """Read until no copy contradicts the change, or the time ends."""
        return self._until(
            expected,
            DEADLINE_SECONDS if wait_for_copies else 0,
            lambda shown: not shown.behind,
        )

    def settle(self, expected):
        """After the approval is saved: give each copy's declaration time to show."""
        return self._until(expected, SETTLE_SECONDS, lambda shown: shown.confirmed)

    def _until(self, expected, seconds, done):
        if self.begun is None:
            self.begun = self.clock()
        end = self.begun + seconds
        pool = ThreadPoolExecutor(max_workers=max(1, len(self.targets)))
        try:
            while True:
                shown = self._read(pool, expected)
                if done(shown) or end - self.clock() <= PAUSE_SECONDS:
                    return shown
                self.sleep(PAUSE_SECONDS)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def _read(self, pool, expected):
        gateways = [as_gateway(connection) for _, connection in self.targets]
        futures = [
            pool.submit(gateway.read_loaded_models, timeout=READ_SECONDS)
            for gateway in gateways
        ]
        done, _ = wait(futures, timeout=READ_SECONDS)
        behind, pending = [], []
        read = []
        for future in futures:
            loaded = None
            if future in done:
                try:
                    loaded = future.result()
                except AppliedStateUnavailable:
                    pass
                except Exception as error:  # noqa: BLE001 - unread is unconfirmed
                    log.warning(
                        "A gateway copy could not be read (%s)", type(error).__name__
                    )
            read.append(loaded)
        # Another copy shows its definitions, so they can be shown: a change to
        # an existing model is then not taken on a copy that shows names only.
        shown_elsewhere = any(
            loaded is not None and loaded.applied is not None for loaded in read
        )
        changed = any(not (item.added or item.removed) for item in expected)
        for (name, _), gateway, loaded in zip(
            self.targets, gateways, read, strict=True
        ):
            declaration = self.declaration(name)
            # A copy with a confirmed declaration has models enrolled, so it
            # has an applied read; without one here it has not been read.
            if loaded is None or (
                loaded.applied is None
                and (declaration or (changed and shown_elsewhere))
            ):
                behind.append((name, UNREADABLE))
                continue
            try:
                found = [
                    result
                    for item in expected
                    if (result := assess(item, loaded, declaration, gateway))
                ]
            except AppliedStateUnavailable:
                behind.append((name, UNREADABLE))
                continue
            contradicting = [reason for reason, contradicts in found if contradicts]
            if contradicting:
                behind.append((name, contradicting[0]))
            elif found:
                pending.append((name, found[0][0]))
        return Shown(len(self.targets), tuple(behind), tuple(pending))


def _declared(read):
    try:
        return read()
    except ModelPolicyUnavailable:
        return None


def managed_step(gateway_mode, gateway, copies):
    """The step for this install, or None where nothing changes.

    It runs on the managed gateway where a guard exists to compare with: with
    the per-copy check (Kubernetes), and in the Docker preview, which lists no
    copies and keeps its declaration in a private file. It is never run for a
    customer-run gateway, nor without either.
    """
    if gateway_mode != "managed" or getattr(copies, "misconfigured", False):
        return None
    listed = list(getattr(copies, "copies", ()))
    if per_copy_check():

        def declaration(name):
            return _declared(copy_declaration(name)) if name else None

    elif settings.RUNTIME_GUARD_MANIFEST_FILE and not listed:

        def declaration(name):
            return _declared(lambda: manifest(settings.RUNTIME_GUARD_MANIFEST_FILE))

    else:
        return None
    targets = [
        (copy_name(copy, position), copy)
        for position, copy in enumerate(listed, start=1)
    ] or [(None, gateway)]
    return LoadedConfirm(targets, declaration)
