"""Install the fixed managed runtime guard after an operator starts a fresh gateway."""

import base64
import fcntl
import hashlib
import json
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from copy import deepcopy
from functools import partial
from pathlib import Path

from common.storage import storage_service
from django.conf import settings
from integrations.gateway.interface import (
    AppTls,
    MAX_CONFIG_BYTES,
    AdminAnswerUnusable,  # noqa: F401 - the commands take it from here
    RuntimeInstallationUnavailable,
)
from integrations.gateway.selection import as_gateway, configured_gateway

from .fingerprints import fingerprint
from .installed_runtime import (
    MODEL_ID,
    DjangoInstalledRuntimeGate,
    digest,
    unique_pairs,
)
from .models import ModelApproval
from .provider_keys import managed_key_digest


class AdminLimitMissing(RuntimeInstallationUnavailable):
    """The trusted base doesn't limit the gateway's admin writes as built here."""


# Beside the guard file: the bytes of the last guard written, and what the
# gateway showed when a guard was last confirmed. Both set-up scripts delete
# them at a fresh start (see guard_keeper).
KEPT_GUARD = "kept-guard.json"
CONFIRMED_GUARD = "confirmed-guard.json"


def private_bytes(value):
    """The bytes atomic_private writes for ``value``."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def atomic_private(path, value):
    atomic_private_bytes(path, private_bytes(value))


def atomic_private_bytes(path, content):
    descriptor, temporary = tempfile.mkstemp(prefix=".guard-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def keep_guard(directory, content, base, *, putting_back=False):
    """Keep the bytes of a guard, before it is written, for one trusted base."""
    value = {
        "content": base64.b64encode(content).decode("ascii"),
        "digest": hashlib.sha256(content).hexdigest(),
        "base": digest(base),
    }
    if putting_back:
        value["putting_back"] = True
    atomic_private(Path(directory) / KEPT_GUARD, value)


def record_confirmed(directory, guard, shown):
    """Keep what the gateway showed of ``guard`` when it was confirmed."""
    atomic_private(
        Path(directory) / CONFIRMED_GUARD, {"file": digest(guard), "applied": shown}
    )


@contextmanager
def private_lock(directory, trusted_file):
    """One installer or enroller at a time, on a private operator directory."""
    directory, trusted_file = Path(directory), Path(trusted_file)
    if not directory.is_absolute() or not trusted_file.is_absolute():
        raise RuntimeInstallationUnavailable("Private installation paths are required")
    metadata = directory.lstat()
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or metadata.st_uid not in (0, os.geteuid())
        or metadata.st_mode & 0o077
    ):
        raise RuntimeInstallationUnavailable(
            "The installation directory must be private"
        )
    descriptor = os.open(
        directory / ".installation.lock",
        os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
        0o600,
    )
    try:
        lock = os.fstat(descriptor)
        if (
            not stat.S_ISREG(lock.st_mode)
            or lock.st_uid not in (0, os.geteuid())
            or lock.st_mode & 0o077
        ):
            raise RuntimeInstallationUnavailable(
                "The installation lock must be private"
            )
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def trusted_base(trusted_file):
    """The installer's trusted base configuration, parsed and as raw bytes."""
    with Path(trusted_file).open("rb") as source:
        trusted_bytes = source.read(MAX_CONFIG_BYTES + 1)
    if len(trusted_bytes) > MAX_CONFIG_BYTES:
        raise RuntimeInstallationUnavailable("The trusted base is too large")
    try:
        trusted = json.loads(trusted_bytes, object_pairs_hook=unique_pairs)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise RuntimeInstallationUnavailable("The trusted base is malformed") from None
    if not isinstance(trusted, dict):
        raise RuntimeInstallationUnavailable("The trusted base is malformed")
    return trusted, trusted_bytes


def local_applied():
    """The installer runs in the gateway network namespace; admin stays loopback."""
    return configured_gateway().read_own_applied_config()


# The install's one value for the app's TLS listener (config.app_tls), and the CA
# of its certificate at the path the gateway reads it from.
APP_TLS_ON = "KEEPLANE_APP_TLS"
APP_TLS_CA_FILE = "KEEPLANE_APP_TLS_CA_FILE"


def gateway_app_tls(environ, callback_host):
    """The app's TLS listener as the guard's calls name it, or None without one.

    The install turns it on with the same setting as the app's listener, and
    gives the CA file at the path the gateway reads it from.
    """
    on = environ.get(APP_TLS_ON, "")
    if on in ("", "0"):
        return None
    if on != "1":
        raise RuntimeInstallationUnavailable("The app's TLS settings are not valid")
    host = callback_host.rsplit(":", 1)[0]
    return AppTls(host, host, environ.get(APP_TLS_CA_FILE, ""))


@storage_service
class DjangoRuntimeInstallation:
    def __init__(
        self,
        gateway,
        directory,
        trusted_file,
        key_directory,
        *,
        gateway_mode="managed",
        callback_host="app:3000",
        read_applied=local_applied,
        gateway_copy=None,
        app_tls=None,
    ):
        self.gateway, self.directory, self.trusted_file, self.key_directory = (
            gateway,
            Path(directory),
            Path(trusted_file),
            key_directory,
        )
        self.gateway_mode, self.callback_host, self.read_applied = (
            gateway_mode,
            callback_host,
            read_applied,
        )
        # Kubernetes (ADR 027): this copy's StatefulSet Pod name, sent with
        # every protected check so the app reads this copy's guard status.
        self.gateway_copy = gateway_copy
        # Given to the guard and to its read-back alike; nothing without it.
        self.tls = {} if app_tls is None else {"app_tls": app_tls}

    def _read(self, read):
        status, value = read()
        if status != 200 or not isinstance(value, dict):
            raise RuntimeInstallationUnavailable("Runtime management is unavailable")
        return value

    def _models(self, identifiers, resources):
        result = {}
        for identifier in identifiers:
            approval = ModelApproval.objects.filter(pk=identifier).first()
            row = next((row for row in resources if row.get("id") == identifier), None)
            if (
                approval is None
                or row is None
                or approval.key_choice not in ("none", "shared", "personal")
            ):
                raise RuntimeInstallationUnavailable(
                    "Choose a current approved supported model"
                )
            key_name, key_digest = "", ""
            if approval.key_choice == "shared":
                try:
                    path = row["value"]["auth"]["key"]["value"]["file"]
                except (KeyError, TypeError):
                    raise RuntimeInstallationUnavailable(
                        "The shared key is unavailable"
                    ) from None
                if not isinstance(path, str):
                    raise RuntimeInstallationUnavailable(
                        "The shared key is unavailable"
                    )
                key_name, key_digest = (
                    Path(path).name,
                    managed_key_digest(self.key_directory, path),
                )
                if not key_digest:
                    raise RuntimeInstallationUnavailable(
                        "The shared key is unavailable"
                    )
            result[identifier] = {
                "fingerprint": fingerprint(identifier, resources),
                "key_choice": approval.key_choice,
                "key_name": key_name,
                "key_digest": key_digest,
            }
        return result

    def require_admin_limit(self, base):
        """Enrol only a base that limits the gateway's admin writes (ValueError)."""
        try:
            as_gateway(self.gateway).require_admin_limit(
                base, key_directory=self.key_directory
            )
        except ValueError as error:
            raise AdminLimitMissing(str(error)) from None

    def install(self, identifiers):
        if (
            self.gateway_mode != "managed"
            or not as_gateway(self.gateway).is_own_loopback()
        ):
            raise RuntimeInstallationUnavailable("Use the managed gateway installer")
        with private_lock(self.directory, self.trusted_file):
            # Before anything changes: an older base keeps what it served.
            try:
                base = trusted_base(self.trusted_file)[0]
            except RuntimeInstallationUnavailable:
                pass  # _install withdraws the declaration, then refuses it.
            else:
                self.require_admin_limit(base)
            return self._install(identifiers)

    def _install(self, identifiers):
        active = self.directory / "manifest.json"
        atomic_private(active, {"version": 2, "enabled": False})
        if (
            not 1 <= len(identifiers) <= 32
            or len(set(identifiers)) != len(identifiers)
            or any(not MODEL_ID.fullmatch(identifier) for identifier in identifiers)
        ):
            raise RuntimeInstallationUnavailable("Declare up to 32 exact model IDs")
        config_file = self.directory / "gateway.json"
        trusted, trusted_bytes = trusted_base(self.trusted_file)
        if config_file.read_bytes() != trusted_bytes:
            raise RuntimeInstallationUnavailable(
                "Start a fresh gateway with the trusted base first"
            )
        gateway = as_gateway(self.gateway)
        base = self._read(gateway.loaded_config)
        if digest(base) != digest(trusted):
            raise RuntimeInstallationUnavailable(
                "The loaded base differs from the trusted file"
            )
        initial = self.read_applied()
        if any(bind["key"] == "bind/5000" for bind in initial["binds"]):
            raise RuntimeInstallationUnavailable(
                "Start a fresh gateway before enrollment"
            )
        stored = partial(gateway.list_stored_rows, timeout=5, connection_retries=0)
        resources = self._read(stored)["resources"]
        if any(row.get("kind") != "llm.model" for row in resources):
            raise RuntimeInstallationUnavailable(
                "This fixed installation supports model resources only"
            )
        file_models = {row["name"] for row in base.get("llm", {}).get("models", [])}
        if file_models & set(identifiers):
            raise RuntimeInstallationUnavailable("File-owned models cannot be enrolled")
        expected = deepcopy(base)
        expected["llm"]["models"].extend(deepcopy([row["value"] for row in resources]))
        if digest(self._read(gateway.effective_config)) != digest(expected):
            raise RuntimeInstallationUnavailable(
                "The complete desired baseline changed"
            )
        models = self._models(identifiers, resources)
        return self.publish(base, resources, models, initial)

    def publish(self, base, resources, models, initial):
        """Write the guard for `models`, read it back, then enable the declaration.

        The caller holds the private lock and has already written a disabled
        declaration, so every protected call is refused until this returns.
        """
        self.require_admin_limit(base)
        active = self.directory / "manifest.json"
        config_file = self.directory / "gateway.json"
        identifiers = list(models)
        gate = DjangoInstalledRuntimeGate(self.gateway, str(active), self.key_directory)
        for identifier, model in models.items():
            gate.require_definition(identifier, model)
        gateway = as_gateway(self.gateway)
        targets = gateway.model_targets(initial, identifiers)
        providers = {
            row["id"]: row["value"]["provider"]
            for row in resources
            if row["id"] in models and models[row["id"]]["key_choice"] == "personal"
        }
        generated = gateway.guarded_config(
            base,
            models,
            targets,
            callback_host=self.callback_host,
            personal_providers=providers,
            send_messages=settings.PERSONAL_DATA_DETECTION_INSTALLED,
            gateway_copy=self.gateway_copy,
            # D108: Docker preview only; Kubernetes copies are named.
            prompt_cache_check=self.gateway_copy is None,
            # Custom (OpenAI-compatible, self-hosted) routes only.
            session_routed={
                row["id"]
                for row in resources
                if row["id"] in models
                and isinstance(row["value"]["provider"], dict)
                # A model with a key is a provider's server, not the
                # organisation's own: it gets no session header.
                and not row["value"].get("auth")
            },
            **self.tls,
        )
        keep_guard(self.directory, private_bytes(generated), base)
        atomic_private(config_file, generated)
        applied, declaration = self.read_back(
            resources, models, generated, targets, wait=15
        )
        record_confirmed(self.directory, generated, gateway.applied_guard_digest(applied))
        try:
            atomic_private(active, declaration)
        except OSError:
            # replace() can succeed before fsync(directory) fails. Do not leave
            # an unconfirmed enabled file without attempting to disable it.
            try:
                atomic_private(active, {"version": 2, "enabled": False})
            except OSError:
                pass
            raise RuntimeInstallationUnavailable(
                "Enrollment did not complete; access state could not be confirmed"
            ) from None
        return {"models": list(identifiers)}

    def read_back(self, resources, models, generated, targets, *, wait):
        """Every check of the guard `generated`, in place on the gateway.

        Returns the applied state read and the declaration that guard allows
        for `models`, all of which it must protect. Writes no confirmation:
        the caller does that. Waits up to `wait` seconds for the gateway to
        show the guard.
        """
        gateway = as_gateway(self.gateway)
        expected = deepcopy(generated)
        expected["llm"]["models"].extend(deepcopy([row["value"] for row in resources]))
        deadline = time.monotonic() + wait
        while True:
            try:
                applied = self.read_applied()
                gateway.verify_applied_config(
                    applied, generated, models, targets, **self.tls
                )
                gateway.verify_applied_models(applied, resources, models, targets)
                break
            except (RuntimeInstallationUnavailable, KeyError, TypeError, StopIteration):
                if time.monotonic() >= deadline:
                    raise RuntimeInstallationUnavailable(
                        "The complete guard has not applied"
                    ) from None
                time.sleep(0.1)
        if digest(self._read(gateway.loaded_config)) != digest(generated) or digest(
            self._read(gateway.effective_config)
        ) != digest(expected):
            raise RuntimeInstallationUnavailable(
                "The published desired topology changed"
            )
        declaration = {
            "version": 2,
            "enabled": True,
            "file_digest": digest(generated),
            "effective_digest": digest(expected),
            "applied_digest": gateway.applied_config_digest(applied),
            "models": models,
        }
        candidate = self.directory / "candidate.json"
        atomic_private(candidate, declaration)
        try:
            final = DjangoInstalledRuntimeGate(
                self.gateway, str(candidate), self.key_directory
            )
            for identifier in models:
                final.require_installed(identifier)
        finally:
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass  # An unused private candidate is not inference authority.
        return applied, declaration
