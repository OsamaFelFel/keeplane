"""The private model enroller for a managed gateway copy (ADR 027).

It runs beside one gateway copy, in that copy's network namespace, and is the
only process that writes the copy's private guard directory. It has no
listener, takes no request from the app and reads approvals only.
"""

import logging
import os
import time
from pathlib import Path

from common.api import MODEL_GATEWAY
from common.errors import StorageUnavailable
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import Error, connections
from integrations.gateway.interface import RuntimeInstallationUnavailable

from model_registry.guard_status import (
    STATUS_DATABASE,
    GuardStatusRecorder,
    valid_copy_name,
)
from model_registry.installed_runtime import ModelPolicyUnavailable
from model_registry.model_enroller import DjangoModelEnroller
from model_registry.runtime_installation import (
    AdminAnswerUnusable,
    DjangoRuntimeInstallation,
    gateway_app_tls,
)

FAILURES = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    StopIteration,
    ModelPolicyUnavailable,
    StorageUnavailable,
)
FAILED = (
    "Model enrolment did not complete. Protected model access stays refused "
    "until the next attempt succeeds."
)

# Docker preview only: the enroller shares the gateway container's network and
# keeps the one it started in, so a restarted gateway is out of its reach until
# the enroller restarts too. After this many failed passes in a row that cannot
# read the loopback admin service (about half a minute) it exits, and Docker
# starts it again. A Kubernetes copy shares its Pod's network, which a container
# restart keeps, so it never exits for this.
UNREACHABLE_PASSES = 15
UNUSABLE = (
    "The gateway's admin service answered, but its answer cannot be used (it is "
    "malformed or larger than 1 MiB). Protected model access stays refused. The "
    "model enroller keeps running and tries again."
)
UNREACHABLE = (
    "The gateway's admin service is out of reach. The model enroller stops so "
    "that it can be started again."
)

log = logging.getLogger(__name__)
POSTGRESQL = ("common.postgresql", "django.db.backends.postgresql")


def guard_status_recorder(databases=None):
    """This copy's name and guard-status recorder in Kubernetes; else (None, None).

    ADR 027: in Kubernetes the enroller names its copy (``KEEPLANE_GATEWAY_COPY``,
    the StatefulSet Pod name) and records that copy's confirmed guard on a
    separate PostgreSQL connection (``KEEPLANE_GUARD_STATUS_DATABASE_USER`` and
    ``..._PASSWORD_FILE``). Approval reads stay on the read-only connection
    (``KEEPLANE_DATABASE_READ_ONLY=1``). The Docker preview sets none of these.
    """
    databases = settings.DATABASES if databases is None else databases
    copy_name = os.environ.get("KEEPLANE_GATEWAY_COPY", "")
    configured = STATUS_DATABASE in databases
    if not copy_name and not configured:
        return None, None
    if not copy_name or not configured:
        raise CommandError(
            "Set both the gateway copy name and the guard status database, or neither"
        )
    if not valid_copy_name(copy_name):
        raise CommandError("The gateway copy name is not a valid Pod name")
    default, status = databases["default"], databases[STATUS_DATABASE]
    if (
        default["ENGINE"] not in POSTGRESQL
        or status["ENGINE"] not in POSTGRESQL
        or "default_transaction_read_only=on"
        not in default.get("OPTIONS", {}).get("options", "")
        or default.get("USER") == status.get("USER")
    ):
        raise CommandError(
            "Guard status needs PostgreSQL, a read-only approvals connection and "
            "a separate status role"
        )
    return copy_name, GuardStatusRecorder(copy_name)


def drop_database_connections():
    """After a failed pass, so that the next one connects to the database again.

    A long-running command has no request cycle to replace a lost connection.
    This covers the approvals connection and the guard status one.
    """
    for connection in connections.all(initialized_only=True):
        try:
            connection.close()
        except Error:
            log.warning("A database connection could not be closed")


def changed_report(last, result):
    """Whether the loop reports this pass after the one before it (``last``).

    A pass that finds nothing new stays quiet, but the end of a hold or of a
    put-back is always reported, even when it leaves the same models or none
    (#253): otherwise the last line would still say it goes on.
    """
    if result == last:
        return False
    return not (
        last is not None
        and last.state not in ("held", "restoring")
        and result.state == "unchanged"
        and result.models == last.models
    )


class Command(BaseCommand):
    help = "Keep the managed gateway's protected checks in step with saved models"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")
        parser.add_argument("--interval", type=float, default=2.0)
        parser.add_argument("--directory", default="/installed")
        parser.add_argument("--trusted-file", default="/installed/trusted.json")
        parser.add_argument("--callback-host", default="app:3000")

    def handle(self, *args, **options):
        directory = Path(options["directory"])
        if (
            str(directory) != "/installed"
            or settings.RUNTIME_GUARD_MANIFEST_FILE != str(directory / "manifest.json")
            or settings.RUNTIME_AUTHORIZER_KEY_FILE != str(directory / "callback-key")
        ):
            raise CommandError("Configure the private managed installation volume")
        if not 1.0 <= options["interval"] <= 60.0:
            raise CommandError("Choose an interval from 1 to 60 seconds")
        copy_name, status = guard_status_recorder()
        try:
            app_tls = gateway_app_tls(os.environ, options["callback_host"])
        except RuntimeInstallationUnavailable:
            raise CommandError("The app's TLS settings are not valid") from None
        enroller = DjangoModelEnroller(
            DjangoRuntimeInstallation(
                MODEL_GATEWAY,
                directory,
                options["trusted_file"],
                os.environ.get("PROVIDER_KEY_DIR", ""),
                gateway_mode=os.environ.get("GATEWAY_MODE", "managed"),
                callback_host=options["callback_host"],
                gateway_copy=copy_name,
                app_tls=app_tls,
            ),
            status=status,
        )
        if options["once"]:
            try:
                result = enroller.reconcile()
            except FAILURES:
                raise CommandError(FAILED) from None
            self.stdout.write(self._summary(result))
            return
        last, unreachable = None, 0
        while True:
            try:
                result = enroller.reconcile()
            except FAILURES:
                log.warning(FAILED)
                drop_database_connections()
                last = None
                lost = copy_name is None and not self._admin_readable(enroller)
                unreachable = unreachable + 1 if lost else 0
                if unreachable >= UNREACHABLE_PASSES:
                    raise CommandError(UNREACHABLE) from None
            else:
                unreachable = 0
                if changed_report(last, result):
                    self.stdout.write(self._summary(result))
                    self.stdout.flush()
                last = result
            time.sleep(options["interval"])

    @staticmethod
    def _admin_readable(enroller):
        """False only when the service gives no answer: a restart can cure that."""
        try:
            enroller.installation.read_applied()
        except AdminAnswerUnusable:
            log.warning(UNUSABLE)
            return True
        except FAILURES:
            return False
        return True

    @staticmethod
    def _summary(result):
        count = len(result.models)
        if result.state == "restoring":
            return (
                "The guard file was put back; the gateway is not yet shown to "
                "have taken it."
            )
        if result.state == "held":
            return (
                "A model change is waiting for requests already under way to "
                "finish. Changed or removed models stay refused until then."
            )
        if result.state == "withdrawn" or not count:
            return "No model is enrolled for protected access."
        noun = "model is" if count == 1 else "models are"
        if result.state == "unchanged":
            return f"Protected access is up to date: {count} {noun} enrolled."
        return f"Protected access is ready: {count} {noun} enrolled."
