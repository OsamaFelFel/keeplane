"""Re-enrol the managed gateway's protected checks from confirmed approvals.

ADR 027. The enroller is a private process, separate from the web-facing app.
It reads model approvals only (the app saves an add or a widening only after
every gateway copy confirms it, so a saved approval is a confirmed one), works
out which models the protected runtime may serve, and replaces the guard on a
running gateway copy without a restart:

1. Nothing changes when the enabled declaration already matches the plan and
   still verifies against the gateway (idempotent).
2. Otherwise the copy must first show every planned model as loaded (see
   enroller_wake, which runs at the start of every pass and reloads a copy
   that is behind). Then the declaration is disabled, so every protected call is
   refused while the guard is replaced. Nothing is ever served from a guard
   that has not been read back.
3. The new guard is written, read back from the applied gateway state, and only
   then is the declaration enabled again for exactly the planned models.

Before all of that, each pass puts back a guard file that differs from the one
the enroller wrote (see guard_keeper).

A withdrawal needs no enroller: the app refuses a removed or narrowed model as
soon as the change is saved. The enroller then drops its guard.

The guard binds every model's final check to that model's definition
fingerprint. A request already in flight under an older guard carries the older
fingerprint, which no longer matches the saved approval, so it is refused.

The pinned gateway reads routing and a model's backend policy at different
stages, and a request keeps the model's name through its retries, not its
address: each attempt looks the address and key up again, then reads the
model's guard, then runs the final check. So the old guard must stay in place
until every request begun before a change has finished its retries. When the
plan would change or remove the guard of a model that is being served, the
enroller first waits that long (HOLD_SECONDS). Meanwhile the old guard stays
as it is and the app refuses the changed or removed model. The other models do
not wait: each pass of the wait that passes every check of the guard in place
confirms that guard again for the unchanged models only (_confirm_unchanged).
The guard file, not the declaration, says which models are guarded, so a
declaration that lists fewer never ends or shortens a wait. Adding a model
changes no existing guard and is enrolled at once.

In Kubernetes the app cannot read the copy's private declaration, so the
enroller also records it in the copy's guard-status row (see guard_status):
before the guard moves the row says nothing is confirmed, and only after the
new guard reads back does it list the enrolled models again. A pass that fails
after that point leaves nothing confirmed; one that fails before touching the
guard keeps the last confirmation. The Docker preview keeps no row.
"""

import json
import logging
import time
from dataclasses import dataclass
from functools import partial

from common.storage import storage_service
from integrations.gateway.interface import RuntimeInstallationUnavailable
from integrations.gateway.selection import as_gateway, configured_gateway

from .enroller_wake import UNREADABLE_READS, GatewayWake
from .fingerprints import fingerprint
from .guard_keeper import GuardKeeper
from .installed_runtime import (
    MODEL_ID,
    DjangoInstalledRuntimeGate,
    ModelPolicyUnavailable,
    digest,
    manifest,
)
from .models import ModelApproval
from .runtime_installation import (
    DjangoRuntimeInstallation,
    atomic_private,
    keep_guard,
    private_bytes,
    private_lock,
    record_confirmed,
    trusted_base,
)

MAX_MODELS = 32
DISABLED = {"version": 2, "enabled": False}
RECORD = "served.json"
# The longest a request, which keeps the model's name through its retries and
# not its address, can take to reach its last final check: each native attempt
# may wait for the provider's headers, plus the backoffs between attempts and a
# margin for the entry check.
ATTEMPT_TIMEOUT, RETRY_ATTEMPTS, RETRY_BACKOFF = configured_gateway().retry_policy()
if ATTEMPT_TIMEOUT != "60s" or RETRY_BACKOFF != "500ms":
    raise ImportError("Recalculate the enroller's hold for the new retry policy")
HOLD_SECONDS = (RETRY_ATTEMPTS + 1) * 60 + RETRY_ATTEMPTS * 0.5 + 15

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Enrolment:
    # "unchanged", "enrolled", "withdrawn" (no model is enrolled), "held"
    # (a change waits for requests under the old guard, which is left as is) or
    # "restoring" (the gateway is not yet shown to have taken a put-back guard).
    state: str
    models: tuple


@storage_service
class DjangoModelEnroller:
    """The only writer of one gateway copy's private guard directory."""

    def __init__(
        self,
        installation,
        *,
        deadline=15.0,
        sleep=time.sleep,
        now=time.monotonic,
        status=None,
    ):
        if not isinstance(installation, DjangoRuntimeInstallation):
            raise TypeError("A managed runtime installation is required")
        if (status is None) != (installation.gateway_copy is None) or (
            status is not None and status.copy_name != installation.gateway_copy
        ):
            raise TypeError("Record guard status for exactly this gateway copy")
        self.installation = installation
        self.deadline, self.sleep, self.now = deadline, sleep, now
        # Kubernetes only: this copy's guard-status recorder (ADR 027).
        self.status = status
        self.wake = GatewayWake(
            installation.directory,
            as_gateway(installation.gateway),
            lambda: installation.read_applied(),
            save=atomic_private,
            now=lambda: self.now(),
            sleep=lambda seconds: self.sleep(seconds),
            source=lambda: self.keeper.content(self.wake.base),
        )
        self.keeper = GuardKeeper(
            installation.directory,
            as_gateway(installation.gateway),
            lambda: installation.read_applied(),
            wake=self.wake,
            now=lambda: self.now(),
            write_base=self._write_base,
        )

    @property
    def directory(self):
        return self.installation.directory

    @property
    def facade(self):
        return as_gateway(self.installation.gateway)

    def _read(self, read):
        return self.installation._read(read)

    def plan(self, resources, file_models):
        """The guard declaration rows for every model that may be enrolled now.

        A model is left out (and so refused) when its approval no longer matches
        the gateway's definition, its definition is unsupported, or its shared
        key is unavailable. Leaving one model out never blocks the others.
        """
        planned = {}
        gate = DjangoInstalledRuntimeGate(
            self.installation.gateway,
            str(self.directory / "manifest.json"),
            self.installation.key_directory,
        )
        for approval in ModelApproval.objects.order_by("model_id"):
            identifier = approval.model_id
            if (
                not MODEL_ID.fullmatch(identifier)
                or identifier in file_models
                or approval.gateway_fingerprint != fingerprint(identifier, resources)
            ):
                continue
            try:
                row = self.installation._models([identifier], resources)[identifier]
                gate.require_definition(identifier, row)
            except (
                RuntimeInstallationUnavailable,
                ModelPolicyUnavailable,
                KeyError,
                TypeError,
                ValueError,
            ):
                log.warning("A saved model was left out of the protected runtime")
                continue
            planned[identifier] = row
        if len(planned) > MAX_MODELS:
            raise RuntimeInstallationUnavailable(
                "More models are approved than the protected runtime can enrol"
            )
        return planned

    def _current(self, planned):
        """The enabled declaration when it is exactly the plan and still holds."""
        active = self.directory / "manifest.json"
        try:
            declaration = manifest(active)
        except ModelPolicyUnavailable:
            return None
        if declaration["models"] != planned:
            return None
        # Every protected check must name exactly this copy (none in Docker).
        config = self._guard_file()
        if config is None:
            return None
        if self.facade.checked_copies(config) != {self.installation.gateway_copy}:
            return None
        # The guard in place must protect exactly these models: a declaration
        # written during a wait lists fewer than the guard does.
        wanted = {key: row["fingerprint"] for key, row in planned.items()}
        if self.facade.checked_models(config) != wanted:
            return None
        gate = DjangoInstalledRuntimeGate(
            self.installation.gateway, str(active), self.installation.key_directory
        )
        try:
            for identifier in planned:
                gate.require_installed(identifier)
        except ModelPolicyUnavailable:
            return None
        return declaration

    def _guard_file(self):
        """The guard file as written, or None when it cannot be read."""
        try:
            return json.loads((self.directory / "gateway.json").read_bytes())
        except (OSError, ValueError, RecursionError):
            return None

    def _confirm_unchanged(self, base, resources, planned):
        """During a wait, confirm the guard in place for the unchanged models.

        The guard file is not written. A model is unchanged when its whole
        entry equals the one in the confirmation being replaced and the guard
        has its final check. Nothing is written unless every check made after
        a guard write passes; the next pass tries again.
        """
        if self.wake.wake is not None:
            return  # The copy is still being woken.
        active = self.directory / "manifest.json"
        try:
            previous = manifest(active)
        except ModelPolicyUnavailable:
            return
        guard = self._guard_file()
        if (
            guard is None
            or digest(guard) != previous["file_digest"]
            or self.facade.checked_copies(guard) != {self.installation.gateway_copy}
        ):
            return
        checked = self.facade.checked_models(guard) or {}
        models = {
            key: row
            for key, row in planned.items()
            if previous["models"].get(key) == row
            and checked.get(key) == row["fingerprint"]
        }
        if not models:
            return
        try:
            self.installation.require_admin_limit(base)
            targets = self.facade.model_targets(
                self.installation.read_applied(), list(models)
            )
            _, declaration = self.installation.read_back(
                resources, models, guard, targets, wait=0
            )
        except (
            RuntimeInstallationUnavailable,
            ModelPolicyUnavailable,
            KeyError,
            TypeError,
            ValueError,
            StopIteration,
        ):
            return
        # The row first: without it, nothing new is admitted in Kubernetes.
        self._confirmed(declaration)
        if declaration != previous:
            atomic_private(active, declaration)

    def _withdrawn(self, base):
        """With nothing to enrol, serve only the trusted base: no protected port."""
        config_file = self.directory / "gateway.json"
        try:
            if json.loads(config_file.read_bytes()) == base and digest(
                self._read(self.facade.loaded_config)
            ) == digest(base):
                applied = self.installation.read_applied()
                if not self.facade.serves_protected(applied):
                    return False
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self._write_base(base)
        end = time.monotonic() + self.deadline
        while True:
            try:
                applied = self.installation.read_applied()
                if not self.facade.serves_protected(applied) and digest(
                    self._read(self.facade.loaded_config)
                ) == digest(base):
                    record_confirmed(
                        self.directory,
                        base,
                        self.facade.applied_guard_digest(applied),
                    )
                    return True
            except (RuntimeInstallationUnavailable, KeyError, TypeError):
                pass
            if time.monotonic() >= end:
                raise RuntimeInstallationUnavailable(
                    "The gateway has not dropped the protected runtime"
                )
            self.sleep(0.1)

    def _write_base(self, base):
        self.wake.settle()
        keep_guard(self.directory, private_bytes(base), base)
        atomic_private(self.directory / "gateway.json", base)
        self.wake.wrote()

    def _restart_wait(self):
        """A waiting change waits its full time again, from now."""
        record = self._record()
        if record and record.get("pending"):
            pending = {**record["pending"], "since": self.now()}
            atomic_private(self.directory / RECORD, {**record, "pending": pending})

    def reconcile(self):
        # Set once this pass starts to disable or change the guard.
        self._moving = False
        try:
            return self._reconcile()
        except Exception:
            # ADR 027 "Failure": a pass that failed before touching the guard
            # keeps the copy's last confirmation; one that disabled or changed
            # it leaves nothing confirmed (the row was cleared first; this
            # repeats that in case a later write moved it on).
            if self._moving:
                self._unconfirmed()
            raise

    def _unconfirmed(self):
        if self.status is None:
            return
        try:
            self.status.clear()
        except Exception:  # noqa: BLE001 - the pass already failed; keep its error
            log.warning("This gateway copy's guard status could not be cleared")

    def _confirmed(self, declaration):
        if self.status is not None:
            self.status.confirm(declaration)

    def _reconcile(self):
        installation = self.installation
        if (
            installation.gateway_mode != "managed"
            or not self.facade.is_own_loopback()
        ):
            raise RuntimeInstallationUnavailable("Use the managed gateway enroller")
        with private_lock(self.directory, installation.trusted_file):
            base, trusted_bytes = trusted_base(installation.trusted_file)
            record = self._record()
            step = self.keeper.step(
                base,
                trusted_bytes,
                settled=record is not None
                and not record.get("pending")
                and not record.get("unknown"),
            )
            if step == "restoring":
                return Enrolment("restoring", ())
            if step == "shown":
                self._restart_wait()
                self.keeper.done(base)
            file_models = {row["name"] for row in base.get("llm", {}).get("models", [])}
            resources = self._stored_rows()
            # Before anything that needs Keeplane's database, so that a copy
            # is kept in step while that database is out of reach.
            self.wake.step(resources, base)
            if any(row.get("kind") != "llm.model" for row in resources):
                raise RuntimeInstallationUnavailable(
                    "This fixed installation supports model resources only"
                )
            planned = self.plan(resources, file_models)
            wanted = {key: row["fingerprint"] for key, row in planned.items()}
            record = self._record()
            current = self._current(planned) if planned else None
            if current is not None:
                self._save(record, {"served": wanted, "pending": None})
                # Read back just now; record it if the row says otherwise
                # (a first pass after the operator's enrolment or a restart).
                self._confirmed(current)
                return Enrolment("unchanged", tuple(planned))
            active = self.directory / "manifest.json"
            try:
                previous = manifest(active)
            except ModelPolicyUnavailable:
                previous = None
            guard = self._guard_file()
            guarded = None if guard is None else self.facade.checked_models(guard)
            served = self._served(record, previous, guarded)
            if served is None or any(
                wanted.get(key) != value for key, value in served.items()
            ):
                # A served model's guard would change or go: wait out requests
                # begun before the change.
                pending = record.get("pending") if record else None
                key = digest(wanted)
                now = self.now()
                # A start in the future means the monotonic clock restarted
                # (a reboot); start the hold again rather than trust it.
                if (
                    pending is None
                    or pending.get("plan") != key
                    or pending["since"] > now
                ):
                    value = {
                        "served": served or {},
                        "pending": {"plan": key, "since": now},
                    }
                    if served is None:
                        value["unknown"] = True
                    self._save(record, value)
                    if served is not None:
                        self._confirm_unchanged(base, resources, planned)
                    return Enrolment("held", ())
                if now - pending["since"] < HOLD_SECONDS:
                    if served is not None:
                        self._confirm_unchanged(base, resources, planned)
                    return Enrolment("held", ())
            if planned:
                # A base that doesn't limit the admin interface is not
                # enrolled; the guard it has stays as it is.
                self._require_admin_limit(base)
            # A rewrite and a guard write are kept apart, and a copy that has
            # not loaded a planned model keeps its guard as it is.
            self.wake.settle()
            if planned:
                initial = installation.read_applied()
                try:
                    self.facade.model_targets(initial, list(planned))
                except RuntimeInstallationUnavailable:
                    log.warning(
                        "This gateway copy has not loaded every saved model; "
                        "its guard is left as it is."
                    )
                    raise
            # Refuse every protected call before the guard moves. In
            # Kubernetes the app reads the row, so it goes first: if it cannot
            # be written, the guard is not touched.
            self._moving = True
            if self.status is not None:
                self.status.clear()
            atomic_private(active, DISABLED)
            if not planned:
                changed = self._withdrawn(base)
                self._save(record, {"served": {}, "pending": None})
                state = "withdrawn" if changed or previous else "unchanged"
                return Enrolment(state, ())
            try:
                result = installation.publish(base, resources, planned, initial)
            finally:
                self.wake.wrote()
            self._save(record, {"served": wanted, "pending": None})
            # Only now, with the new guard read back and enabled.
            self._confirmed(manifest(active))
            return Enrolment("enrolled", tuple(result["models"]))

    def _stored_rows(self):
        """Every stored row, read through this copy."""
        stored = partial(self.facade.list_stored_rows, timeout=5, connection_retries=0)
        try:
            rows = self._read(stored)["resources"]
            if not isinstance(rows, list) or any(
                not isinstance(row, dict) for row in rows
            ):
                raise RuntimeInstallationUnavailable("The stored models cannot be read")
        except (*UNREADABLE_READS, RuntimeInstallationUnavailable):
            self.wake.unreadable()
            raise
        return rows

    def _require_admin_limit(self, base):
        try:
            self.installation.require_admin_limit(base)
        except RuntimeInstallationUnavailable as error:
            log.warning("No model was enrolled. %s", error)
            raise

    def _record(self):
        """What the enabled guard last served, and any change being held."""
        path = self.directory / RECORD
        try:
            value = json.loads(path.read_bytes())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, RecursionError):
            return None
        pending = value.get("pending") if isinstance(value, dict) else None
        if (
            not isinstance(value, dict)
            or not isinstance(value.get("served"), dict)
            or any(not isinstance(row, str) for row in value["served"].values())
            or (
                pending is not None
                and (
                    not isinstance(pending, dict)
                    or not isinstance(pending.get("plan"), str)
                    or type(pending.get("since")) not in (int, float)
                )
            )
        ):
            return None
        return value

    @staticmethod
    def _served(record, previous, guarded):
        """Models with a guard in place; None when that cannot be known.

        Without a record beside an enabled declaration they are those the
        guard file protects (``guarded``), never those the declaration lists.
        """
        if record is None or record.get("unknown"):
            return None
        if "served" in record:
            return dict(record["served"])
        if previous is not None:
            return None if guarded is None else dict(guarded)
        return {}

    def _save(self, record, value):
        current = (
            {"served": record.get("served"), "pending": record.get("pending")}
            if record
            else None
        )
        if record and record.get("unknown"):
            current["unknown"] = True
        if current != value:
            atomic_private(self.directory / RECORD, value)
