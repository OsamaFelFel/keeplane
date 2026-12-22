"""Internal owner-scoped key storage; no HTTP admission or dispatch selection."""

from pathlib import Path

from accounts.models import User
from common.errors import StorageUnavailable
from common.storage import storage_service
from django.db import DatabaseError, transaction
from integrations.gateway.selection import configured_gateway

from .key_validation import ProviderKeyRefused, VerifiedProviderKey
from .models import DeveloperProviderKey
from .provider_keys import managed_key_available
from .resolved_keys import read_private_key


class DeveloperKeyMissing(StorageUnavailable):
    """No current bound key registration exists for this owner and model."""

    def __init__(self):
        super().__init__("Provider key is unavailable")


class DeveloperKeyError(Exception):
    pass


class DeveloperKeyRefused(DeveloperKeyError):
    pass


class DeveloperKeyUnverified(DeveloperKeyError):
    pass


@storage_service
class DjangoDeveloperKeyStore:
    def __init__(self, owner_id, directory, *, validate_key, reauthenticate=None):
        if not callable(validate_key) or not callable(
            getattr(validate_key, "require_current", None)
        ):
            raise DeveloperKeyError("Configure a server provider-key validator")
        if not directory or not Path(directory).is_absolute():
            raise StorageUnavailable("Provider key storage is unavailable")
        if reauthenticate is not None and not callable(reauthenticate):
            raise DeveloperKeyError("Configure current runtime authentication")
        self.reauthenticate = reauthenticate
        self.owner_id, self.directory = owner_id, directory
        self.validate_key = validate_key
        self.gateway = configured_gateway()

    def _owner(self, lock=False, active=True):
        owners = User.objects.select_for_update() if lock else User.objects
        owners = owners.filter(pk=self.owner_id)
        owner = owners.first()
        if lock and active and self.reauthenticate:
            self.reauthenticate(owner)
        if owner is None or (active and not owner.is_active):
            raise DeveloperKeyError("This account is unavailable")
        return owner

    def _model(self, model_id):
        if not isinstance(model_id, str) or not 0 < len(model_id) <= 256:
            raise DeveloperKeyError("Choose a model")
        return model_id

    def _path(self, name):
        if not self.gateway.names_provider_key(name):
            raise StorageUnavailable("Provider key metadata is unavailable")
        return str(Path(self.directory) / name)

    def _remove(self, name):
        path = self._path(name)
        try:
            return (
                self.gateway.remove_provider_key(self.directory, path)
                or not Path(path).exists()
            )
        except OSError:
            return False

    def _drain(self, row):
        if row.pending_key_name:
            if not self._remove(row.pending_key_name):
                return False
            row.pending_key_name = ""
            row.save(update_fields=["pending_key_name"])
        return True

    def _status(self, model_id, row, *, registration_only=False):
        present = bool(row and row.key_name)
        if present and not registration_only and not row.validation_fingerprint:
            raise StorageUnavailable("This provider key requires validation")
        if present and not registration_only and not managed_key_available(self.directory, self._path(row.key_name)):
            raise StorageUnavailable("Provider key file is unavailable")
        status = "refused" if present and row.refused else "added" if present else "missing"
        return {"model_id": model_id, "status": status,
                "cleanup_pending": bool(row and row.pending_key_name)}

    def status(self, model_id, *, registration_only=False):
        model_id = self._model(model_id)
        with transaction.atomic():
            self._owner(lock=True)
            row = DeveloperProviderKey.objects.filter(owner_id=self.owner_id, model_id=model_id).first()
            return self._status(model_id, row, registration_only=registration_only)

    def resolve(self, model_id, *, expected_definition_fingerprint):
        """Resolve only for a trusted server caller; this is no dispatch permit."""
        try:
            model_id = self._model(model_id)
            digest = expected_definition_fingerprint
            if (
                not isinstance(digest, str) or len(digest) != 64
                or any(char not in "0123456789abcdef" for char in digest)
            ):
                raise ValueError
            # The same owner lock orders put/remove/account withdrawal. Reject
            # outer transactions so this method completes its own read decision.
            with transaction.atomic(durable=True):
                owner = self._owner(lock=True)
                self.validate_key.require_current(
                    VerifiedProviderKey(str(owner.pk), model_id, digest)
                )
                row = DeveloperProviderKey.objects.select_for_update().filter(
                    owner=owner, model_id=model_id, validation_fingerprint=digest,
                    refused=False,
                ).first()
                if not row or not row.key_name:
                    raise DeveloperKeyMissing
                return read_private_key(self.directory, row.key_name)
        except DeveloperKeyMissing:
            raise
        except Exception:  # noqa: BLE001 -- credential boundary hides all underlying failures
            raise StorageUnavailable("Provider key is unavailable") from None

    def _finish(self, model_id):
        try:
            with transaction.atomic(durable=True):
                owner = self._owner(lock=True, active=False)
                row = DeveloperProviderKey.objects.filter(owner=owner, model_id=model_id).first()
                if row:
                    self._drain(row)
                    if not row.key_name and not row.pending_key_name:
                        row.delete()
                        row = None
                return self._status(model_id, row)
        except DatabaseError:
            raise StorageUnavailable("Key state changed; cleanup status is unavailable") from None

    def _validate(self, model_id, value):
        try:
            accepted = self.validate_key(str(self.owner_id), model_id, value)
        except ProviderKeyRefused:
            raise DeveloperKeyRefused("The provider refused the key") from None
        except Exception:
            raise DeveloperKeyUnverified("The provider key could not be checked") from None
        if (
            not isinstance(accepted, VerifiedProviderKey)
            or accepted.owner_id != str(self.owner_id)
            or accepted.model_id != model_id
            or not isinstance(accepted.definition_fingerprint, str)
            or len(accepted.definition_fingerprint) != 64
            or any(c not in "0123456789abcdef" for c in accepted.definition_fingerprint)
        ):
            raise DeveloperKeyUnverified("The provider key could not be checked")
        return accepted

    def _require_current(self, verification):
        try:
            self.validate_key.require_current(verification)
        except Exception:
            raise DeveloperKeyUnverified(
                "The current model could not be verified; check the key again"
            ) from None

    def check(self, model_id):
        """Explicitly recheck the saved key; status/list never contact a provider.

        The owner lock orders checks with replacements and removal. Verify the
        saved definition before secret contact and after the provider responds,
        including refusals; a timeout or changed definition records no verdict.
        """
        model_id = self._model(model_id)
        with transaction.atomic(durable=True):
            owner = self._owner(lock=True)
            row = DeveloperProviderKey.objects.select_for_update().filter(
                owner=owner, model_id=model_id
            ).first()
            if not row or not row.key_name:
                return self._status(model_id, row, registration_only=True)
            digest = row.validation_fingerprint
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise DeveloperKeyUnverified("This provider key requires validation")
            verification = VerifiedProviderKey(str(owner.pk), model_id, digest)
            self._require_current(verification)
            credential = read_private_key(self.directory, row.key_name)
            try:
                accepted = self._validate(model_id, credential.for_provider())
            except DeveloperKeyRefused:
                self._require_current(verification)
                refused = True
            else:
                if accepted != verification:
                    raise DeveloperKeyUnverified("The current model changed")
                self._require_current(accepted)
                refused = False
            row.refused = refused
            row.save(update_fields=["refused"])
            return self._status(model_id, row, registration_only=True)

    def put(self, model_id, value):
        """Add/replace only after server-issued, definition-bound verification.

        The owner lock covers current runtime authentication, provider validation
        and storage. Runtime callers must configure the authentication recheck.
        """
        model_id = self._model(model_id)
        try:
            valid = (isinstance(value, str) and 12 <= len(value) <= 512 and value == value.strip()
                     and all(byte >= 32 and byte != 127 for byte in value.encode("utf-8")))
        except UnicodeError:
            valid = False
        if not valid:
            raise DeveloperKeyError("Enter a valid provider key")
        new_name = None
        try:
            # Own the commit: nested caller transactions cannot later roll it back
            # after the file lifecycle has advanced. User locks serialize writers.
            with transaction.atomic(durable=True):
                owner = self._owner(lock=True)
                accepted = self._validate(model_id, value)
                self._require_current(accepted)
                row, _ = DeveloperProviderKey.objects.get_or_create(owner=owner, model_id=model_id)
                if not self._drain(row):
                    raise StorageUnavailable("Previous provider key cleanup is pending")
                saved = self.gateway.save_provider_key(self.directory, value)
                new_name = Path(saved).name
                row.pending_key_name, row.key_name = row.key_name, new_name
                row.validation_fingerprint = accepted.definition_fingerprint
                row.refused = False
                row.save(
                    update_fields=["key_name", "pending_key_name", "validation_fingerprint", "refused"]
                )
        except BaseException as error:
            if new_name and not self._remove(new_name):
                raise StorageUnavailable("The key was not saved; temporary-key cleanup failed") from None
            if isinstance(error, OSError):
                raise StorageUnavailable("Provider key file storage is unavailable") from None
            raise
        return self._finish(model_id)

    def remove(self, model_id):
        model_id = self._model(model_id)
        with transaction.atomic(durable=True):
            owner = self._owner(lock=True)
            row = DeveloperProviderKey.objects.filter(owner=owner, model_id=model_id).first()
            if row:
                if not self._drain(row):
                    raise StorageUnavailable("Previous provider key cleanup is pending")
                row.pending_key_name, row.key_name = row.key_name, ""
                row.refused = False
                row.save(update_fields=["key_name", "pending_key_name", "refused"])
        return self._finish(model_id)
