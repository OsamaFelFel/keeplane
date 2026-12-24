"""Add a model on a provider connection (ADR 035 section 2)."""

from accounts.contracts import IdentityError
from common.errors import StorageUnavailable
from common.storage import settings_change

from model_registry.connections import (
    KEYED_ON_CUSTOMER_GATEWAY,
    MODEL_ID,
    ConnectionRefused,
    gateway_resource,
    require_listed,
    key_path,
    parse_rates,
    plain_text,
)
from model_registry.copy_messages import REFUSED_KEY, behind_refused, not_added
from model_registry.loaded_confirm import Expected


def add_connection_model(mgmt, body, name, provider_model, classes, remain, not_saved):
    """Register one model on a connection; returns (status, body).

    ``remain`` and ``not_saved`` are the registrar's own failure texts.
    """
    try:
        return _add(mgmt, body, name, provider_model, classes, remain, not_saved)
    except ConnectionRefused as error:
        return error.status, {"error": error.message}
    except StorageUnavailable:
        return 503, {"error": "Keeplane settings storage is unavailable"}


def _add(mgmt, body, name, provider_model, classes, remain, not_saved):
    if not mgmt.catalog:
        return 403, {"error": "Sign in as an admin to add a model"}
    if set(body) - {
        "name",
        "model",
        "connection",
        "approved_classes",
        "rates",
        "key_choice",
    }:
        raise ConnectionRefused(
            400,
            "A model on a connection takes only a name, the provider's model "
            "name, data classes and rates",
        )
    if not isinstance(name, str) or not MODEL_ID.fullmatch(name):
        raise ConnectionRefused(
            400,
            "The model id must be lowercase letters, numbers, dots and dashes, "
            "and start with a letter or number (up to 63 characters)",
        )
    if not plain_text(provider_model, 256):
        raise ConnectionRefused(400, "Enter the provider's model name")
    rates = parse_rates(body.get("rates"))
    connection = mgmt.connections.get(body["connection"])
    if connection is None:
        raise ConnectionRefused(404, "Connection not found")
    key_choice = "shared" if connection["key_name"] else "none"
    if body.get("key_choice", key_choice) != key_choice:
        raise ConnectionRefused(
            400, "A model on a connection uses the connection's key, or none"
        )
    if key_choice == "shared":
        if mgmt.gateway_mode == "existing":
            raise ConnectionRefused(422, KEYED_ON_CUSTOMER_GATEWAY)
        path = key_path(mgmt.provider_key_dir, connection["key_name"])
        if not mgmt.facade.manages_provider_key(mgmt.provider_key_dir, path):
            raise ConnectionRefused(
                400, "This connection's key is not managed by Keeplane"
            )
    else:
        path = None

    status, listing = mgmt.facade.served_models(timeout=10)
    if status != 200:
        return status, listing
    if name in {item.get("id") for item in listing.get("data", [])}:
        raise ConnectionRefused(409, f"A model named {name} is already added.")
    if mgmt.connections.provider_model_used(connection["id"], provider_model):
        raise ConnectionRefused(
            409, f"{provider_model} is already added on {connection['name']}."
        )

    require_listed(mgmt, connection["base_url"])
    resource = gateway_resource(connection, name, provider_model, path)
    status, _ = mgmt.facade.register_models([resource])
    if status != 200:
        removed = mgmt.undo_cloud_model(name, resource)
        return 503, {
            "error": "The gateway didn't register it. "
            + ("Nothing was saved." if removed else remain)
        }
    revision, reason = mgmt.confirm_cloud_model(name, resource)
    if revision is None:
        removed = mgmt.undo_cloud_model(name, resource)
        suffix = " " + ("Nothing was saved." if removed else remain)
        if reason.startswith(REFUSED_KEY):
            reason = f"{connection['name']} refused the key" + reason[len(REFUSED_KEY):]
        elif reason == "The provider didn't answer.":
            reason = f"{connection['name']} didn't answer."
        return 503, {"error": reason + suffix}
    readback = mgmt.every_copy_reads(name, revision)
    expected = Expected(name, resource, revision, key_choice, added=True)
    shown = mgmt.loaded_shows([expected], readback)
    if not readback.complete or (shown and shown.behind):
        removed = mgmt.undo_cloud_model(name, resource)
        refusal = not_added(name, readback, removed)
        if shown and shown.behind:
            tail = "Nothing was saved." if removed else remain
            refusal = behind_refused(refusal, shown, tail)
        return 503, refusal
    # A keyless connection's server is the organisation's own, so its usage is
    # "local" unless the model has its own rates.
    origin = "cloud" if connection["key_name"] else "local"
    try:
        # Under the settings lock, read the connection again: a key or address
        # change that finished while this model was being checked would leave
        # it approved against a key file or address that is gone.
        with settings_change():
            current = mgmt.connections.get(connection["id"])
            if current != connection:
                raise ConnectionRefused(409, "The connection changed meanwhile.")
            approval = mgmt.catalog.approve(
                name,
                classes,
                revision,
                mgmt.actor(),
                owned_by_keeplane=True,
                key_choice=key_choice,
                added_from=(origin, connection["kind"], provider_model),
                connection=connection["id"],
                rates=rates,
            )
    except ConnectionRefused as error:
        removed = mgmt.undo_cloud_model(name, resource)
        return 409, {
            "error": error.message
            + " "
            + ("Nothing was saved." if removed else remain)
        }
    except (ValueError, IdentityError, StorageUnavailable):
        removed = mgmt.undo_cloud_model(name, resource)
        return 503, not_saved(removed)
    saved = {
        "name": name,
        "connection": connection["id"],
        "key_choice": approval["key_choice"],
        "approved_classes": approval["approved_classes"],
    }
    return 200, mgmt.with_new_model(saved, expected, shown)
