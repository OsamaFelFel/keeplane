"""Provider connections: one address and at most one key for many models (ADR 035).

A connection is a name, a kind, an address and at most one key. The key lives in
one file under PROVIDER_KEY_DIR, as a shared key does; the database keeps only
its file name and a short fingerprint, and no route, log or audit record ever
carries it. A model added on a connection gets its own gateway resource that
uses the connection's address and key file.
"""

import hashlib
import json
import re
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit

from common.errors import StorageUnavailable
from common.storage import settings_change, storage_service
from django.db.models import ProtectedError

from model_registry.key_checks import CHECK_GONE, GONE, REMOVED, new_check_name
from model_registry.copy_messages import (
    behind_refused,
    key_not_changed,
    key_stored,
    not_yet_confirmed,
)
from model_registry.cost_key_usage import setting_refusal, shown_to
from model_registry.loaded_confirm import Expected
from model_registry.models import ConnectionKind, ModelApproval, ProviderConnection

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,79}")
# A Keeplane model id on a connection (ADR 035 section 2). Models added without
# a connection keep the wider rule they were added under.
MODEL_ID = re.compile(r"[a-z0-9][a-z0-9.-]{0,62}")
RATE_FIELDS = (
    ("input", "rate_input"),
    ("output", "rate_output"),
    ("cache_read", "rate_cache_read"),
    ("cache_write", "rate_cache_write"),
)
KEYED_ON_CUSTOMER_GATEWAY = (
    "Keeplane can't pass a key to a gateway it doesn't run yet, so use a "
    "connection with no key. Nothing was saved."
)
GATEWAY_PROVIDERS = {
    "openai_compatible": {"custom": {"formats": [{"type": "completions"}]}},
    "openai": "openAI",
    "anthropic": "anthropic",
}


class ConnectionRefused(Exception):
    """A refusal with its HTTP status."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def plain_text(value, limit):
    """Admin text that may reach the runtime: printable, with no braces.

    The coding runtime expands `{env:...}` and `{file:...}` in its settings, so
    any text containing braces is refused rather than passed on.
    """
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and value == value.strip()
        and all(32 <= ord(char) < 127 or ord(char) > 159 for char in value)
        and "{" not in value
        and "}" not in value
    )


UNLISTED_ADDRESS = (
    "An http:// address must be on this installation's list of model addresses. "
    "Use an https address, or add this one to the list, then make a new trusted base, "
    "restart the gateway and enrol again."
)


def check_address(value, keyed, runner_urls):
    """The address as it is stored, or raise ConnectionRefused.

    A connection with a key is https only, so the key is sent only over a
    protected connection. A keyless one may use http only for an address that
    is an enabled runner address, as local runners are. No user or password,
    query or fragment. The stored form has no trailing slash.
    """
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= 2048
        or any(ord(char) < 33 or ord(char) > 126 for char in value)
        or "{" in value
        or "}" in value
    ):
        raise ConnectionRefused(400, "Enter the connection's address")
    try:
        parts = urlsplit(value)
        _ = parts.port
    except ValueError:
        raise ConnectionRefused(400, "Enter the connection's address") from None
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or "?" in value
        or "#" in value
    ):
        raise ConnectionRefused(
            400,
            "The address must start with https:// and hold no user, password, "
            "query or fragment",
        )
    address = value.rstrip("/")
    if parts.scheme == "https":
        return address
    if keyed:
        raise ConnectionRefused(
            400, "A connection with a key must use an https:// address"
        )
    runner = address[:-3] if address.endswith("/v1") else address
    if address not in runner_urls and runner not in runner_urls:
        raise ConnectionRefused(400, UNLISTED_ADDRESS)
    return address


def require_listed(mgmt, address):
    """Refuse, before any write, an address the running gateway would not take."""
    if mgmt.unlisted_address(address):
        raise ConnectionRefused(400, UNLISTED_ADDRESS)


def key_text(value):
    if (
        not isinstance(value, str)
        or not 12 <= len(value) <= 512
        or "\n" in value
        or "\r" in value
    ):
        raise ConnectionRefused(400, "Enter a valid provider key")
    return value


def key_fingerprint(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def parse_rates(value):
    """The model's own rates from a request, or None when none were given."""
    if value is None:
        return None
    wrong = ConnectionRefused(
        400,
        "Give the input and output rates in US dollars per million tokens, "
        "with the date and the source you copied them from",
    )
    if (
        not isinstance(value, dict)
        or set(value) - {name for name, _ in RATE_FIELDS} - {"date", "source"}
        or value.get("input") is None
        or value.get("output") is None
    ):
        raise wrong
    rates = {}
    for name, column in RATE_FIELDS:
        raw = value.get(name)
        if raw is None:
            rates[column] = None
            continue
        if isinstance(raw, bool) or not isinstance(raw, (str, int)):
            raise wrong
        try:
            number = Decimal(str(raw))
        except InvalidOperation:
            raise wrong from None
        if (
            not number.is_finite()
            or not 0 <= number < 100000
            or number != number.quantize(Decimal("0.0001"))
        ):
            raise wrong
        rates[column] = number
    try:
        rates["rate_date"] = date.fromisoformat(value.get("date"))
    except (TypeError, ValueError):
        raise wrong from None
    source = value.get("source")
    if not plain_text(source, 200):
        raise wrong
    rates["rate_source"] = source
    return rates


def gateway_resource(connection, name, provider_model, key_path):
    """The gateway model resource for one model on a connection."""
    resource = {
        "id": name,
        "name": name,
        "provider": json.loads(json.dumps(GATEWAY_PROVIDERS[connection["kind"]])),
        "params": {"model": provider_model, "baseUrl": connection["base_url"]},
    }
    if key_path:
        resource["auth"] = {"key": {"value": {"file": key_path}}}
    return resource


def shown_text(setting):
    """The audit words for a reading shown to runs; nothing for the default."""
    return ", shown to runs" if shown_to(setting) == "runs" else ""


def key_path(directory, key_name):
    return str(Path(directory) / key_name) if key_name else None


def public(row, models):
    """What a route may say about a connection: never its key or key file."""
    return {
        "id": str(row["id"]),
        "name": row["name"],
        "kind": row["kind"],
        "base_url": row["base_url"],
        "has_key": bool(row["key_name"]),
        "usage_reading": row.get("usage_reading"),
        "models": sorted(models),
    }


def _row(record):
    return {
        "id": str(record.pk),
        "name": record.name,
        "kind": record.kind,
        "base_url": record.base_url,
        "key_name": record.key_name,
        "key_fingerprint": record.key_fingerprint,
        "usage_reading": record.usage_reading,
    }


@storage_service
class DjangoConnections:
    """Connection records. Rows returned here carry the key's file name, so
    only `public` output may leave the server."""

    def __init__(self, audit=None):
        self.audit = audit

    def _audit(self, actor, text):
        if actor and self.audit:
            self.audit.record_in_transaction("settings", *actor, text)

    def list(self):
        rows = [_row(item) for item in ProviderConnection.objects.order_by("name")]
        used = {}
        for connection_id, model_id in ModelApproval.objects.filter(
            connection__isnull=False
        ).values_list("connection_id", "model_id"):
            used.setdefault(str(connection_id), []).append(model_id)
        return [(row, used.get(row["id"], [])) for row in rows]

    def get(self, connection_id):
        try:
            record = ProviderConnection.objects.filter(
                pk=uuid.UUID(str(connection_id))
            ).first()
        except (ValueError, AttributeError):
            return None
        return _row(record) if record else None

    def models_of(self, connection_id):
        return sorted(
            ModelApproval.objects.filter(connection_id=connection_id).values_list(
                "model_id", flat=True
            )
        )

    def provider_model_used(self, connection_id, provider_model):
        return ModelApproval.objects.filter(
            connection_id=connection_id, provider_model=provider_model
        ).exists()

    def create(
        self, name, kind, base_url, key_name, fingerprint, actor, usage_reading=None
    ):
        with settings_change():
            if ProviderConnection.objects.filter(name__iexact=name).exists():
                raise ConnectionRefused(
                    409, "A connection with this name already exists"
                )
            record = ProviderConnection.objects.create(
                name=name,
                kind=kind,
                base_url=base_url,
                key_name=key_name,
                key_fingerprint=fingerprint,
                usage_reading=usage_reading,
            )
            self._audit(
                actor,
                f"Added connection {name}; kind: {kind}; "
                f"key: {'yes' if key_name else 'no'}"
                + (
                    "; usage reading: on" + shown_text(usage_reading)
                    if usage_reading
                    else ""
                ),
            )
        return _row(record)

    def update(self, connection_id, actor, base_url=None, key=None, **options):
        """Change the address and/or the key (file name and fingerprint), or, alone,
        the usage reading (``usage_reading=`` a setting, or None to turn it off)."""
        with settings_change():
            record = ProviderConnection.objects.select_for_update().get(
                pk=connection_id
            )
            changes = []
            if base_url is not None and base_url != record.base_url:
                record.base_url = base_url
                changes.append("address changed")
            if key is not None:
                record.key_name, record.key_fingerprint = key
                changes.append("replaced the key")
            if "usage_reading" in options:
                record.usage_reading = options["usage_reading"]
                changes.append(
                    "usage reading: "
                    + ("on" + shown_text(record.usage_reading) if record.usage_reading else "off")
                )
            record.save()
            if changes:
                self._audit(
                    actor, f"Changed connection {record.name}: " + "; ".join(changes)
                )
        return _row(record)

    def delete(self, connection_id, actor):
        """Remove a connection no model uses; returns its last row."""
        try:
            with settings_change():
                record = ProviderConnection.objects.select_for_update().get(
                    pk=connection_id
                )
                row = _row(record)
                if ModelApproval.objects.filter(connection=record).exists():
                    raise ProtectedError("in use", [])
                from usage.models import ProviderReportDay

                held = ProviderReportDay.objects.filter(connection=record)
                days = held.values("day").distinct().count()
                record.delete()
                self._audit(
                    actor,
                    f"Removed connection {row['name']}"
                    + (f"; its cost report ({days} days) was removed too" if days else ""),
                )
        except ProviderConnection.DoesNotExist:
            raise ConnectionRefused(404, "Connection not found") from None
        except ProtectedError:
            raise ConnectionRefused(
                409,
                "Models still use this connection. Remove them first.",
            ) from None
        return row


class ConnectionManagement:
    """Add, change and remove connections, through a model registrar's gateway
    checks (``mgmt`` is the ModelManagement of the same request)."""

    def __init__(self, mgmt):
        self.mgmt = mgmt
        self.store = mgmt.connections

    def reply(self, status, body):
        return status, body

    def refuse_key_on_customer_gateway(self):
        if self.mgmt.gateway_mode == "existing":
            raise ConnectionRefused(422, KEYED_ON_CUSTOMER_GATEWAY)

    def listing(self):
        return 200, {
            "connections": [public(row, models) for row, models in self.store.list()]
        }

    def read(self, connection_id):
        row = self.store.get(connection_id)
        if row is None:
            return 404, {"error": "Connection not found"}
        return 200, public(row, self.store.models_of(row["id"]))

    def add(self, body):
        try:
            if set(body) - {"name", "kind", "base_url", "key", "usage_reading"}:
                raise ConnectionRefused(
                    400, "Send a name, kind, address and optional key"
                )
            name, kind = body.get("name"), body.get("kind")
            if not isinstance(name, str) or not NAME.fullmatch(name):
                raise ConnectionRefused(
                    400,
                    "Name the connection with 1 to 80 letters, numbers, spaces, "
                    "dots, dashes or underscores",
                )
            if kind not in ConnectionKind.values:
                raise ConnectionRefused(
                    400, "Choose openai_compatible, openai or anthropic"
                )
            key = body.get("key")
            keyed = key not in (None, "")
            if keyed:
                self.refuse_key_on_customer_gateway()
                key = key_text(key)
            address = check_address(body.get("base_url"), keyed, self.mgmt.runner_urls)
            require_listed(self.mgmt, address)
            reading = body.get("usage_reading")
            refusal = setting_refusal(reading, keyed, address, kind)
            if refusal:
                raise ConnectionRefused(400, refusal)
            key_name = fingerprint = ""
            if keyed:
                try:
                    saved = self.mgmt.facade.save_provider_key(
                        self.mgmt.provider_key_dir, key
                    )
                except OSError:
                    raise ConnectionRefused(
                        503, "Provider key storage is unavailable"
                    ) from None
                key_name, fingerprint = Path(saved).name, key_fingerprint(key)
            try:
                row = self.store.create(
                    name,
                    kind,
                    address,
                    key_name,
                    fingerprint,
                    self.mgmt.actor(),
                    usage_reading=reading,
                )
            except BaseException:
                if key_name:
                    self.mgmt.facade.remove_provider_key(
                        self.mgmt.provider_key_dir,
                        key_path(self.mgmt.provider_key_dir, key_name),
                    )
                raise
            return 201, public(row, [])
        except ConnectionRefused as error:
            return error.status, {"error": error.message}
        except StorageUnavailable:
            return 503, {"error": "Keeplane settings storage is unavailable"}

    def remove(self, connection_id):
        try:
            if self.store.get(connection_id) is None:
                raise ConnectionRefused(404, "Connection not found")
            row = self.store.delete(connection_id, self.mgmt.actor())
        except ConnectionRefused as error:
            return error.status, {"error": error.message}
        except StorageUnavailable:
            return 503, {"error": "Keeplane settings storage is unavailable"}
        if row["key_name"] and not self.mgmt.facade.remove_provider_key(
            self.mgmt.provider_key_dir,
            key_path(self.mgmt.provider_key_dir, row["key_name"]),
        ):
            return 503, {"error": "Connection removed, but its key file needs cleanup"}
        return 200, {"removed": True}

    # -- change: the address and the key ---------------------------------

    def change(self, connection_id, body):
        try:
            return self._change(connection_id, body)
        except ConnectionRefused as error:
            return error.status, {"error": error.message}
        except StorageUnavailable:
            return 503, {"error": "Keeplane settings storage is unavailable"}

    def _models(self, connection_id, connection):
        """Each model of the connection with its approval and gateway entry."""
        mgmt = self.mgmt
        ids = self.store.models_of(connection_id)
        if not ids:
            return []
        status, registry = mgmt.gateway_model_resources()
        if status != 200:
            raise ConnectionRefused(status, "The gateway is unavailable")
        raw = registry.get("resources", [])
        models = []
        for model_id in ids:
            approval = mgmt.catalog.get(model_id)
            resource = next(
                (row.get("value", {}) for row in raw if row.get("id") == model_id), {}
            )
            if (
                approval is None
                or not resource
                or approval["gateway_fingerprint"]
                != mgmt.model_fingerprint(model_id, raw)
            ):
                raise ConnectionRefused(
                    409,
                    f"{model_id} changed in the gateway and must be set up "
                    "again before this connection can change",
                )
            models.append((model_id, approval, resource))
        return models

    def _change_reading(self, connection, body):
        """Turn the usage reading on, change it or turn it off: it touches no gateway."""
        if set(body) != {"usage_reading"}:
            raise ConnectionRefused(
                400, "Change the usage reading on its own, in a request of its own"
            )
        reading = body["usage_reading"]
        refusal = setting_refusal(
            reading,
            bool(connection["key_name"]),
            connection["base_url"],
            connection["kind"],
        )
        if refusal:
            raise ConnectionRefused(400, refusal)
        if reading == connection["usage_reading"]:
            return 200, public(connection, self.store.models_of(connection["id"]))
        with settings_change():
            if self.store.get(connection["id"]) != connection:
                raise ConnectionRefused(409, "The connection changed meanwhile.")
            row = self.store.update(
                connection["id"], self.mgmt.actor(), usage_reading=reading
            )
        return 200, public(row, self.store.models_of(row["id"]))

    def _change(self, connection_id, body):
        mgmt = self.mgmt
        connection = self.store.get(connection_id)
        if connection is None:
            raise ConnectionRefused(404, "Connection not found")
        if "usage_reading" in body:
            return self._change_reading(connection, body)
        if (
            not body
            or set(body) - {"base_url", "key", "test_model"}
            or any(value is None or value == "" for value in body.values())
        ):
            raise ConnectionRefused(400, "Send a new address or a replacement key")
        replacement = body.get("key")
        if replacement is not None:
            self.refuse_key_on_customer_gateway()
            replacement = key_text(replacement)
        has_models = bool(self.store.models_of(connection["id"]))
        if replacement is not None and not connection["key_name"] and has_models:
            # The models were approved without a key; a key added now would be
            # sent to the address with an approval that says it is not.
            raise ConnectionRefused(
                409,
                "Models already use this connection without a key. Remove them "
                "before adding a key.",
            )
        test_model = body.get("test_model")
        if test_model is not None and (has_models or replacement is None):
            raise ConnectionRefused(
                400, "A test model is for a new key on a connection with no models"
            )
        if replacement is not None and not has_models and not plain_text(test_model, 256):
            raise ConnectionRefused(
                400,
                "No model uses this connection yet. Give test_model, a provider "
                "model name to test the key on.",
            )
        keyed = bool(connection["key_name"]) or replacement is not None
        address = check_address(
            body.get("base_url", connection["base_url"]), keyed, mgmt.runner_urls
        )
        if (
            connection["key_name"]
            and replacement is None
            and address != connection["base_url"]
        ):
            # A key never follows a changed address to a new host.
            raise ConnectionRefused(
                400,
                "To change the address of a connection with a key, enter the "
                "key again in the same request",
            )
        if replacement is None and address == connection["base_url"]:
            return 200, public(connection, self.store.models_of(connection["id"]))
        require_listed(mgmt, address)
        if keyed and mgmt.gateway_mode == "existing":
            raise ConnectionRefused(422, KEYED_ON_CUSTOMER_GATEWAY)
        directory = mgmt.provider_key_dir
        old_name = connection["key_name"]
        if old_name and not mgmt.facade.manages_provider_key(
            directory, key_path(directory, old_name)
        ):
            raise ConnectionRefused(
                400, "This connection's key is not managed by Keeplane"
            )
        models = self._models(connection["id"], connection)

        mgmt.tidy_key_checks()
        new_name = new_path = None
        if replacement is not None:
            try:
                new_path = mgmt.facade.save_provider_key(directory, replacement)
            except OSError:
                raise ConnectionRefused(
                    503, "Provider key storage is unavailable"
                ) from None
            new_name = Path(new_path).name
        file_after = new_path or key_path(directory, old_name)

        def drop_new_file():
            if new_path:
                mgmt.facade.remove_provider_key(directory, new_path)

        updated = []
        for model_id, _, resource in models:
            value = json.loads(json.dumps(resource))
            value["params"]["baseUrl"] = address
            if file_after:
                value["auth"] = {"key": {"value": {"file": file_after}}}
            updated.append(value)

        if models or replacement is not None:
            # A unique model on the connection proves the new address and key
            # before any model in service is touched.
            check_name = new_check_name()
            check = (
                json.loads(json.dumps(updated[0]))
                if models
                else gateway_resource(
                    dict(connection, base_url=address), check_name, test_model, file_after
                )
            )
            check["id"] = check["name"] = check_name
            check_status, _ = mgmt.facade.register_models([check])
            checked, _ = (
                mgmt.confirm_cloud_model(check_name, check)
                if check_status == 200
                else (None, None)
            )
            outcome = mgmt.remove_check(check_name, check, check_status == 200)
            if outcome == GONE:
                drop_new_file()
                raise ConnectionRefused(503, CHECK_GONE)
            check_removed = outcome == REMOVED
            if checked is None or not check_removed:
                mgmt.tidy_key_checks(own=check_name)
                if check_removed:
                    drop_new_file()
                raise ConnectionRefused(
                    503,
                    "The connection didn't answer through the gateway. "
                    + (
                        "Nothing was changed."
                        if check_removed
                        else "A verification model may need cleanup. Check Models."
                    ),
                )

        originals = [resource for _, _, resource in models]

        def put(values):
            status, _ = mgmt.facade.register_models(values)
            return status == 200

        def restore():
            """Put every model back and re-pin its approval, as a rollback."""
            if models and not mgmt.tried(lambda: put(originals)):
                return False
            for model_id, approval, resource in models:
                revision, _ = mgmt.confirm_cloud_model(
                    model_id, resource, retry_refused=True
                )
                if revision is None:
                    return False
                try:
                    mgmt.catalog.approve(
                        model_id,
                        approval["approved_classes"],
                        revision,
                        None,
                        owned_by_keeplane=True,
                        key_choice=approval["key_choice"],
                    )
                except (ValueError, StorageUnavailable):
                    return False
            drop_new_file()
            return True

        def failed(error):
            restored = restore()
            return ConnectionRefused(
                503,
                error
                + (
                    " Nothing was changed."
                    if restored
                    else " Some models may need admin attention. Check Models."
                ),
            )

        revisions = {}
        shown = None
        if models:
            if not put(updated):
                raise failed("The gateway didn't take the change.")
            for (model_id, _, _), value in zip(models, updated, strict=True):
                revision, _ = mgmt.confirm_cloud_model(
                    model_id, value, retry_refused=True
                )
                if revision is None:
                    raise failed("A model didn't answer after the change.")
                revisions[model_id] = revision
            readbacks = []
            for model_id in revisions:
                readback = mgmt.every_copy_reads(model_id, revisions[model_id])
                readbacks.append((model_id, readback))
                if not readback.complete:
                    break
            failed_model, readback = next(
                (row for row in readbacks if not row[1].complete), readbacks[-1]
            )
            # One read of each copy for every model of the connection.
            shown = mgmt.loaded_shows(
                [
                    Expected(
                        model_id,
                        value,
                        revisions[model_id],
                        approval["key_choice"],
                    )
                    for (model_id, approval, _), value in zip(
                        models, updated, strict=True
                    )
                ],
                readback,
            )
            if not readback.complete or (shown and shown.behind):
                restored = restore()
                refusal = key_not_changed(failed_model, readback, restored)
                if shown and shown.behind:
                    tail = (
                        "Nothing was changed."
                        if restored
                        else "Some models may need admin attention. Check Models."
                    )
                    refusal = behind_refused(
                        {"title": f"{connection['name']} wasn't changed"},
                        shown,
                        tail,
                    )
                return 503, refusal
        try:
            # Under the settings lock, read the connection and its models
            # again: a model added meanwhile used the old key or address, so
            # nothing is saved and everything is put back.
            with settings_change():
                if self.store.get(connection["id"]) != connection or sorted(
                    self.store.models_of(connection["id"])
                ) != sorted(model_id for model_id, _, _ in models):
                    raise ConnectionRefused(409, "The connection changed meanwhile.")
                if new_path and not mgmt.key_file_there(new_path):
                    raise ConnectionRefused(503, "The new key's file is gone.")
                for model_id, approval, _ in models:
                    mgmt.catalog.approve(
                        model_id,
                        approval["approved_classes"],
                        revisions[model_id],
                        None,
                        owned_by_keeplane=True,
                        key_choice=approval["key_choice"],
                    )
                row = self.store.update(
                    connection["id"],
                    mgmt.actor(),
                    base_url=address,
                    key=(new_name, key_fingerprint(replacement))
                    if new_name
                    else None,
                )
        except ConnectionRefused as error:
            raise failed(error.message) from None
        except (ValueError, StorageUnavailable):
            raise failed("Keeplane couldn't save the change.") from None
        if new_name and old_name:
            if not mgmt.facade.remove_provider_key(
                directory, key_path(directory, old_name)
            ):
                return 503, {
                    "error": "New key saved, but the previous key file needs cleanup"
                }
        saved = public(row, [model_id for model_id, _, _ in models])
        if shown is not None:
            if replacement is not None:
                saved["unconfirmed"] = key_stored(row["name"], shown)
            elif not shown.confirmed:
                saved["unconfirmed"] = not_yet_confirmed(
                    row["name"], shown, "the new address"
                )
        return 200, saved
