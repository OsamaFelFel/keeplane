"""Model registration and setup use case, independent of the HTTP transport."""

import json
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from accounts.contracts import IdentityError
from common.errors import StorageUnavailable
from integrations.gateway.keys import (
    from_resource as provider_key_file,
)
from integrations.gateway.keys import (
    is_managed as managed_provider_key,
)
from integrations.gateway.keys import (
    remove as remove_provider_key,
)
from integrations.gateway.keys import (
    save as save_provider_key,
)
from integrations.gateway.copies import GatewayCopies
from integrations.runners import active_context, local_runner

from model_registry.connection_models import add_connection_model
from model_registry.connections import DjangoConnections
from model_registry.copy_messages import (
    REFUSED_KEY,
    key_not_changed,
    not_added,
    not_changed,
)
from model_registry.fingerprints import fingerprint
from model_registry.provider_probe import provider_answers


# Spec 004 ST10 "[Model] wasn't added" and D170: every Add failure whose
# gateway entry couldn't be undone ends with this, for cloud and local models.
MAY_REMAIN_IN_GATEWAY = (
    "The model may remain in the gateway without Keeplane approval. Check Models."
)


# Spec 004 D110 (decisions of 10 November 2026): on a customer-run gateway
# (GATEWAY_MODE=existing) only No key models are supported until Keeplane can
# pass provider keys to that gateway. The runtime refuses developers' own keys
# there too, so Add, Edit and Set up refuse both choices with these reasons,
# in ST10's "[Reason] Nothing was saved." form.
EXISTING_GATEWAY_KEYS = {
    "shared": "Keeplane can't pass a shared key to a gateway it doesn't run yet, "
    "so use No key for this model.",
    "personal": "Keeplane can't pass developers' own keys to a gateway it doesn't "
    "run yet, so use No key for this model.",
}


def existing_gateway_refusal(key_choice):
    return {"error": EXISTING_GATEWAY_KEYS[key_choice] + " Nothing was saved."}


def approval_not_saved(undone):
    # Spec 004 ST10 "[Model] wasn't added" and D170: cloud and local models
    # read the same, and "Nothing was saved." only when the gateway entry
    # was undone.
    tail = "Nothing was saved." if undone else MAY_REMAIN_IN_GATEWAY
    return {"error": f"Keeplane couldn't save the model approval. {tail}"}


def answered(answer):
    """True when the provider gave a real answer to the one-token check.

    A reply with content is one. So is a reply that ran out of its single token
    before any content: a model that must reason first (a provider's mandatory
    reasoning) spends the token on that and ends with ``length``. A reply that
    ended for any other reason with nothing in it is not an answer.
    """
    choices = answer.get("choices") if isinstance(answer, dict) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(choice, dict) or not isinstance(choice.get("message"), dict):
        return False
    if choice["message"].get("content"):
        return True
    return choice.get("finish_reason") in ("length", "max_tokens")


class ModelManagement:
    def __init__(
        self,
        catalog,
        data_classes,
        gateway,
        actor,
        gateway_mode,
        file_config,
        provider_key_dir,
        runner_urls,
        cloud_base_urls,
        trial_key,
        *,
        provider_probe=None,
        copies=None,
        connections=None,
    ):
        self.catalog = catalog
        self._connections = connections
        self.data_classes = data_classes
        self.gateway = gateway
        self._actor = actor
        self.gateway_mode = gateway_mode
        self.file_config = file_config
        self.provider_key_dir = provider_key_dir
        self.runner_urls = runner_urls
        self.cloud_base_urls = cloud_base_urls
        self.trial_key = trial_key
        self.provider_probe = provider_probe or provider_answers
        # Every other serving copy the operator lists; none means the gateway
        # address is the only copy and its own readback is the confirmation.
        self.copies = copies if copies is not None else GatewayCopies([])

    @property
    def connections(self):
        # Built on first use: the catalog may be a lazily created store.
        if self._connections is None:
            self._connections = DjangoConnections(getattr(self.catalog, "audit", None))
        return self._connections

    def reply(self, status, body):
        return status, body

    def actor(self):
        return self._actor

    def model_fingerprint(self, model_id, resources):
        return fingerprint(model_id, resources, self.file_config)

    def gateway_model_resources(self):
        return self.gateway.resources()

    def every_copy_reads(self, model_id, revision):
        """Each serving copy reads this exact definition and revision."""
        return self.copies.confirm(model_id, revision, self.file_config)

    def local_runner(self, address, model=None):
        return local_runner(address, self.runner_urls, model)

    def runner_context(self, address, model):
        """The runner's reported context window, used only to rank levels."""
        return active_context(address, self.runner_urls, model)

    def confirm_new_model(self, model_id, expected_params):
        """Wait for management readback, then ask through the registered gateway path."""
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status, listing = self.gateway.request("/v1/models", timeout=5)
            resource_status, resources = self.gateway.request(
                "/api/config/resources/llm.model", timeout=5
            )
            if status == 200 and resource_status == 200:
                raw = resources.get("resources", [])
                entry = next(
                    (
                        item.get("value", {})
                        for item in raw
                        if item.get("id") == model_id
                    ),
                    {},
                )
                if (
                    model_id in {item.get("id") for item in listing.get("data", [])}
                    and entry.get("params") == expected_params
                ):
                    model_revision = self.model_fingerprint(model_id, raw)
                    if model_revision:
                        for delay in (0, 0.2, 0.4, 0.8, 1.6):
                            if delay:
                                time.sleep(delay)
                            answer_status, answer = self.gateway.request(
                                "/v1/chat/completions",
                                {
                                    "model": model_id,
                                    "messages": [
                                        {"role": "user", "content": "Reply OK."}
                                    ],
                                    "max_tokens": 1,
                                },
                                timeout=30,
                                connection_retries=3,
                            )
                            if (
                                answer_status == 200
                                and answer.get("choices")
                                and answer["choices"][0]
                                .get("message", {})
                                .get("content")
                            ):
                                return model_revision
                            # A different replica may not have applied the registration yet.
                            # Only this explicit not-found response is safe to retry.
                            if (
                                answer_status != 404
                                or not isinstance(answer.get("error"), dict)
                                or answer["error"].get("code") != "model_not_found"
                            ):
                                break
                        return None
            if time.monotonic() < deadline:
                time.sleep(0.3)
        return None

    def undo_new_model(self, model_id, expected_params):
        """Remove only the model definition this request created when it can be verified."""
        status, resources = self.gateway.request(
            "/api/config/resources/llm.model", timeout=5
        )
        if status != 200:
            return False
        entry = next(
            (
                item.get("value", {})
                for item in resources.get("resources", [])
                if item.get("id") == model_id
            ),
            {},
        )
        if not entry:
            # Nothing was written, so nothing remains to remove.
            return True
        if entry.get("params") != expected_params:
            return False
        status, _ = self.gateway.request(
            "/api/config/resources/llm.model/" + model_id, method="DELETE"
        )
        return status == 200

    def undo_cloud_model(self, model_id, expected_resource):
        """Remove a failed cloud registration only if its complete definition is unchanged."""
        status, resources = self.gateway_model_resources()
        if status != 200:
            return False
        entry = next(
            (
                item.get("value", {})
                for item in resources.get("resources", [])
                if item.get("id") == model_id
            ),
            {},
        )
        if not entry:
            return True
        if entry != expected_resource:
            return False
        status, _ = self.gateway.request(
            "/api/config/resources/llm.model/" + model_id, method="DELETE"
        )
        return status == 200

    def confirm_cloud_model(
        self, model_id, expected_resource, retry_refused=False, personal=False
    ):
        """Verify registration; Personal setup probes without a developer key."""
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            status, listing = self.gateway.request("/v1/models", timeout=5)
            resource_status, resources = self.gateway_model_resources()
            if status == 200 and resource_status == 200:
                raw = resources.get("resources", [])
                entry = next(
                    (
                        item.get("value", {})
                        for item in raw
                        if item.get("id") == model_id
                    ),
                    {},
                )
                if (
                    model_id in {item.get("id") for item in listing.get("data", [])}
                    and entry == expected_resource
                ):
                    revision = self.model_fingerprint(model_id, raw)
                    if not revision:
                        return None, "The gateway didn't register it."
                    if personal:
                        if not self.provider_probe(expected_resource):
                            return None, "The provider didn't answer."
                        # The unauthenticated probe establishes reachability only.
                        # Approval must still bind the unchanged complete definition.
                        final_status, final_resources = self.gateway_model_resources()
                        if (
                            final_status == 200
                            and self.model_fingerprint(
                                model_id, final_resources.get("resources", [])
                            )
                            == revision
                        ):
                            return revision, None
                        return None, "The gateway model changed."
                    for delay in (0, 0.2, 0.4, 0.8, 1.6, 3.2):
                        if delay:
                            time.sleep(delay)
                        answer_status, answer = self.gateway.request(
                            "/v1/chat/completions",
                            {
                                "model": model_id,
                                "messages": [{"role": "user", "content": "Reply OK."}],
                                "max_tokens": 1,
                            },
                            timeout=30,
                            connection_retries=3,
                        )
                        if answer_status == 200 and answered(answer):
                            return revision, None
                        if answer_status in (401, 403):
                            if retry_refused and delay != 3.2:
                                continue
                            return None, f"{REFUSED_KEY} (status {int(answer_status)})."
                        if (
                            answer_status == 404
                            and isinstance(answer.get("error"), dict)
                            and answer["error"].get("code") == "model_not_found"
                        ):
                            continue
                        return None, "The provider didn't answer."
                    return None, "The gateway didn't register it."
            time.sleep(0.3)
        return None, "The gateway didn't register it."

    def replace_shared_key(self, model_id, resource, previous, classes, replacement):
        if self.gateway_mode == "existing":
            return self.reply(422, existing_gateway_refusal("shared"))
        if not previous["owned_by_keeplane"] or resource.get("provider") not in (
            "openAI",
            "anthropic",
        ):
            return self.reply(
                400,
                {
                    "error": "This trial can replace keys only for cloud models Keeplane added"
                },
            )
        old_path = provider_key_file(resource)
        if not managed_provider_key(self.provider_key_dir, old_path):
            return self.reply(
                400, {"error": "This model's shared key is not managed by Keeplane"}
            )
        try:
            new_path = save_provider_key(self.provider_key_dir, replacement)
        except OSError:
            return self.reply(
                503, {"error": "Shared provider key storage is unavailable"}
            )
        updated = json.loads(json.dumps(resource))
        updated["auth"]["key"]["value"] = {"file": new_path}
        resource_path = "/api/config/resources/llm.model/" + model_id
        check_name = "keeplane-keycheck-" + uuid.uuid4().hex
        check_resource = json.loads(json.dumps(updated))
        check_resource["name"] = check_name
        check_resource["id"] = check_name

        # A model already in service may still answer with its old route just
        # after a management update. A unique model proves the new key first.
        check_status, _ = self.gateway.request(
            "/api/config/resources/llm.model",
            {"resources": [{"value": check_resource}]},
            "PUT",
        )
        checked, _ = (
            self.confirm_cloud_model(check_name, check_resource)
            if check_status == 200
            else (None, None)
        )
        check_removed = self.undo_cloud_model(check_name, check_resource)
        if checked is None or not check_removed:
            if check_removed:
                remove_provider_key(self.provider_key_dir, new_path)
            return self.reply(
                503,
                {
                    "error": "The replacement key didn't answer through the gateway. "
                    + (
                        "The previous key is still active."
                        if check_removed
                        else "A verification model may need cleanup. Check Models."
                    )
                },
            )

        def restore_previous():
            status, resources = self.gateway_model_resources()
            if status != 200:
                return False
            current = next(
                (
                    item.get("value", {})
                    for item in resources.get("resources", [])
                    if item.get("id") == model_id
                ),
                {},
            )
            if current == updated:
                status, _ = self.gateway.request(
                    resource_path, {"value": resource}, "PUT"
                )
                if status != 200:
                    return False
            elif current != resource:
                return False
            revision, _ = self.confirm_cloud_model(
                model_id, resource, retry_refused=True
            )
            if revision is None:
                return False
            try:
                # Restoring is a rollback, not an admin change: re-pin the
                # restored definition without an Audit record.
                self.catalog.approve(
                    model_id,
                    previous["approved_classes"],
                    revision,
                    None,
                    owned_by_keeplane=True,
                    key_choice="shared",
                )
            except (ValueError, IdentityError, StorageUnavailable):
                return False
            return remove_provider_key(self.provider_key_dir, new_path)

        status, _ = self.gateway.request(resource_path, {"value": updated}, "PUT")
        revision, _ = (
            self.confirm_cloud_model(model_id, updated, retry_refused=True)
            if status == 200
            else (None, None)
        )
        if revision is None:
            restored = restore_previous()
            return self.reply(
                503,
                {
                    "error": "The replacement key didn't work. "
                    + (
                        "The previous key is still active."
                        if restored
                        else "The model may need admin attention. Check Models."
                    )
                },
            )
        readback = self.every_copy_reads(model_id, revision)
        if not readback.complete:
            restored = restore_previous()
            return self.reply(503, key_not_changed(model_id, readback, restored))
        try:
            approval = self.catalog.approve(
                model_id,
                classes,
                revision,
                self.actor(),
                owned_by_keeplane=True,
                key_choice="shared",
                shared_key_replaced=True,
            )
        except (ValueError, IdentityError, StorageUnavailable):
            restored = restore_previous()
            return self.reply(
                503,
                {
                    "error": "Keeplane couldn't save the change. "
                    + (
                        "The previous key is still active."
                        if restored
                        else "The model may need admin attention. Check Models."
                    )
                },
            )
        if not remove_provider_key(self.provider_key_dir, old_path):
            return self.reply(
                503, {"error": "New key saved, but the previous key file needs cleanup"}
            )
        return self.reply(200, approval)

    def add_cloud_model(self, body, name, model, classes):
        if not self.catalog:
            return self.reply(
                403, {"error": "Sign in as an admin to add a cloud model"}
            )
        source = body.get("source")
        provider = {"openai": "openAI", "anthropic": "anthropic"}[source]
        key_choice = body.get("key_choice")
        if key_choice not in ("shared", "none", "personal"):
            return self.reply(400, {"error": "Choose a supported provider key option"})
        if key_choice == "personal" and (
            body.get("shared_key") or body.get("replace_shared_key")
        ):
            return self.reply(
                400, {"error": "Each developer adds their own key in the CLI"}
            )
        if key_choice in EXISTING_GATEWAY_KEYS and self.gateway_mode == "existing":
            # Before any key is saved or the customer's gateway is touched.
            return self.reply(422, existing_gateway_refusal(key_choice))
        if key_choice == "shared":
            shared_key = body.get("shared_key")
            if (
                not isinstance(shared_key, str)
                or not 12 <= len(shared_key) <= 512
                or "\n" in shared_key
                or "\r" in shared_key
            ):
                return self.reply(400, {"error": "Enter a valid shared provider key"})

        status, listing = self.gateway.request("/v1/models", timeout=10)
        if status != 200:
            return self.reply(status, listing)
        resource_status, resources = self.gateway_model_resources()
        if resource_status != 200:
            return self.reply(resource_status, resources)
        if name in {item.get("id") for item in listing.get("data", [])} or any(
            item.get("value", {}).get("provider") == provider
            and item.get("value", {}).get("params", {}).get("model") == model
            for item in resources.get("resources", [])
        ):
            label = "OpenAI" if source == "openai" else "Anthropic"
            return self.reply(409, {"error": f"{model} from {label} is already added."})

        key_path = None
        if key_choice == "shared":
            try:
                key_path = save_provider_key(self.provider_key_dir, shared_key)
            except OSError:
                return self.reply(
                    503, {"error": "Shared provider key storage is unavailable"}
                )
        params = {"model": model}
        if self.cloud_base_urls[source]:
            params["baseUrl"] = self.cloud_base_urls[source]
        resource = {"id": name, "name": name, "provider": provider, "params": params}
        if key_path:
            resource["auth"] = {"key": {"value": {"file": key_path}}}
        status, _ = self.gateway.request(
            "/api/config/resources/llm.model",
            {"resources": [{"value": resource}]},
            "PUT",
        )
        if status != 200:
            removed = self.undo_cloud_model(name, resource)
            if key_path and removed:
                remove_provider_key(self.provider_key_dir, key_path)
            return self.reply(
                503,
                {
                    "error": "The gateway didn't register it. "
                    + (
                        "Nothing was saved." if removed else MAY_REMAIN_IN_GATEWAY
                    )
                },
            )
        revision, reason = self.confirm_cloud_model(
            name, resource, personal=key_choice == "personal"
        )
        if revision is None:
            removed = self.undo_cloud_model(name, resource)
            if key_path and removed:
                remove_provider_key(self.provider_key_dir, key_path)
            suffix = " " + ("Nothing was saved." if removed else MAY_REMAIN_IN_GATEWAY)
            if reason.startswith(REFUSED_KEY):
                reason = (
                    f"{'OpenAI' if source == 'openai' else 'Anthropic'} refused the key"
                    + reason[len(REFUSED_KEY):]
                )
            elif reason == "The provider didn't answer.":
                reason = (
                    f"{'OpenAI' if source == 'openai' else 'Anthropic'} didn't answer."
                )
            return self.reply(503, {"error": reason + suffix})
        readback = self.every_copy_reads(name, revision)
        if not readback.complete:
            removed = self.undo_cloud_model(name, resource)
            if key_path and removed:
                remove_provider_key(self.provider_key_dir, key_path)
            return self.reply(503, not_added(name, readback, removed))
        try:
            approval = self.catalog.approve(
                name,
                classes,
                revision,
                self.actor(),
                owned_by_keeplane=True,
                key_choice=key_choice,
                # The provider's own model name, for its list price (ADR 029).
                added_from=("cloud", source, model),
            )
        except (ValueError, IdentityError, StorageUnavailable):
            removed = self.undo_cloud_model(name, resource)
            if key_path and removed:
                remove_provider_key(self.provider_key_dir, key_path)
            return self.reply(503, approval_not_saved(removed))
        return self.reply(
            200,
            {
                "name": name,
                "key_choice": approval["key_choice"],
                "approved_classes": approval["approved_classes"],
            },
        )

    def setup(self, model_id, body):
        choice = body.get("key_choice")
        if choice == "personal" and self.gateway_mode == "existing":
            # Edit and Set up, as Add: nothing is read, saved or changed.
            return self.reply(422, existing_gateway_refusal("personal"))
        previous = self.catalog.get(model_id)
        if (
            previous
            and getattr(self.catalog, "connection_of", lambda _: None)(model_id)
            and (choice != previous["key_choice"] or body.get("replace_shared_key"))
        ):
            # Its key belongs to the connection, shared by every model on it.
            return self.reply(
                400,
                {
                    "error": "This model uses its connection's key. "
                    "Change the key on the connection."
                },
            )
        own_keys_before = bool(previous and previous["key_choice"] == "personal")
        if own_keys_before and self.gateway_mode == "existing":
            # A model set up for developers' own keys before D110 can only move
            # to No key, with any change to its classes; Remove still works.
            if choice != "none":
                return self.reply(422, existing_gateway_refusal("personal"))
        elif own_keys_before and choice != "personal":
            return self.reply(
                400, {"error": "Keep each developer's own key for this model"}
            )
        if choice == "personal" and body.get("shared_key"):
            return self.reply(
                400, {"error": "Each developer adds their own key in the CLI"}
            )
        if choice not in ("none", "shared", "personal") or (
            choice == "shared" and (not previous or previous["key_choice"] != "shared")
        ):
            return self.reply(400, {"error": "Choose a supported provider key option"})
        replacement = body.get("replace_shared_key", "")
        if not isinstance(replacement, str) or (
            replacement
            and (
                choice != "shared"
                or not 12 <= len(replacement) <= 512
                or "\n" in replacement
                or "\r" in replacement
            )
        ):
            return self.reply(400, {"error": "Enter a valid replacement shared key"})
        try:
            classes_on = self.data_classes.enabled()
            # Editing a key while classes are off must not erase approvals
            # that will apply if the admin turns the mode on again.
            classes = (
                body.get("approved_classes", [])
                if classes_on
                else (previous["approved_classes"] if previous else [])
            )
            # Validate before making a model call or changing storage.
            known_classes = {item["name"] for item in self.data_classes.list()}
            if (
                not isinstance(classes, list)
                or any(
                    not isinstance(item, str) or item not in known_classes
                    for item in classes
                )
                or len(classes) != len(set(classes))
            ):
                raise ValueError("Choose valid data classes")
        except ValueError as error:
            return self.reply(400, {"error": str(error)})
        except StorageUnavailable:
            return self.reply(
                503, {"error": "Keeplane settings storage is unavailable"}
            )
        status, listing = self.gateway.request("/v1/models", timeout=10)
        if status != 200:
            return self.reply(status, listing)
        if model_id not in {item.get("id") for item in listing.get("data", [])}:
            return self.reply(404, {"error": "Model not found in the gateway"})
        resource_status, resource_result = self.gateway_model_resources()
        if resource_status != 200:
            return self.reply(resource_status, resource_result)
        raw_resources = resource_result.get("resources", [])
        resource = next(
            (
                item.get("value", {})
                for item in raw_resources
                if item.get("id") == model_id
            ),
            {},
        )
        if choice == "none" and resource.get("auth"):
            return self.reply(
                400, {"error": "This model has a provider key in the gateway"}
            )
        if choice == "shared" and not managed_provider_key(
            self.provider_key_dir, provider_key_file(resource)
        ):
            return self.reply(
                400, {"error": "This model's shared key is not managed by Keeplane"}
            )
        current_fingerprint = self.model_fingerprint(model_id, raw_resources)
        if not current_fingerprint:
            return self.reply(
                503, {"error": "The gateway model definition could not be verified"}
            )
        if (
            choice == "shared"
            and previous["gateway_fingerprint"] != current_fingerprint
        ):
            return self.reply(
                409,
                {"error": "This model changed in the gateway and must be set up again"},
            )
        if replacement:
            return self.replace_shared_key(
                model_id, resource, previous, classes, replacement
            )
        if choice == "personal":
            revision, reason = self.confirm_cloud_model(
                model_id, resource, personal=True
            )
            if revision != current_fingerprint:
                return self.reply(
                    503,
                    {"error": (reason or "The model changed.") + " Nothing was saved."},
                )
        else:
            answer_status, answer = self.gateway.request(
                "/v1/chat/completions",
                {
                    "model": model_id,
                    "messages": [{"role": "user", "content": "Reply OK."}],
                    "max_tokens": 1,
                },
                timeout=30,
            )
            if answer_status != 200 or not answer.get("choices"):
                return self.reply(
                    503, {"error": "The model didn't answer. Nothing was saved."}
                )
        # On an unchanged definition, fewer classes or moving from no key to
        # each developer's own key only withdraw access. Every copy's checks
        # read the saved setup, so it applies on all of them once saved and
        # needs no copy readback. Anything else waits for every copy; until
        # then the model keeps its earlier, stricter setup.
        narrower = bool(
            previous
            and previous["gateway_fingerprint"] == current_fingerprint
            and (
                previous["key_choice"] == choice
                or (previous["key_choice"] == "none" and choice == "personal")
            )
            and set(classes) <= set(previous["approved_classes"])
        )
        if not narrower:
            readback = self.every_copy_reads(model_id, current_fingerprint)
            if not readback.complete:
                return self.reply(503, not_changed(model_id, readback))
        try:
            # A definition replaced outside Keeplane loses its provenance.
            still_owned = bool(
                previous
                and previous["owned_by_keeplane"]
                and previous["gateway_fingerprint"] == current_fingerprint
            )
            return self.reply(
                200,
                self.catalog.approve(
                    model_id,
                    classes,
                    current_fingerprint,
                    self.actor(),
                    owned_by_keeplane=still_owned,
                    key_choice=choice,
                ),
            )
        except ValueError as error:
            return self.reply(400, {"error": str(error)})
        except IdentityError as error:
            return self.reply(error.status, {"error": error.message})
        except StorageUnavailable:
            return self.reply(
                503, {"error": "Keeplane settings storage is unavailable"}
            )

    def add_on_connection(self, body):
        """A model on a provider connection (ADR 035); see connection_models."""
        name, model = body.get("name"), body.get("model")
        if "source" in body or not isinstance(body["connection"], str):
            return self.reply(400, {"error": "Choose a connection or a model source"})
        try:
            classes = None
            if self.catalog:
                classes = (
                    body.get("approved_classes", [])
                    if self.data_classes.enabled()
                    else []
                )
                known_classes = {item["name"] for item in self.data_classes.list()}
        except StorageUnavailable:
            return self.reply(
                503, {"error": "Keeplane settings storage is unavailable"}
            )
        if classes is not None and (
            not isinstance(classes, list)
            or any(
                not isinstance(item, str) or item not in known_classes
                for item in classes
            )
            or len(classes) != len(set(classes))
        ):
            return self.reply(400, {"error": "Choose valid data classes"})
        return self.reply(*add_connection_model(
                self,
                body,
                name,
                model,
                classes,
                MAY_REMAIN_IN_GATEWAY,
                approval_not_saved,
            ))

    def add(self, body):
        name = body.get("name", "")
        model = body.get("model", "")
        source = body.get("source", "fixture")
        if not isinstance(source, str):
            return self.reply(400, {"error": "Choose a supported model source"})
        if body.get("connection") is not None:
            return self.add_on_connection(body)
        if (
            not isinstance(name, str)
            or not name
            or len(name) > 80
            or not all(c.isalnum() or c in "-_.:" for c in name)
        ):
            return self.reply(
                400,
                {
                    "error": "Model name must use letters, numbers, dots, dashes, underscores or colons"
                },
            )
        if not isinstance(model, str) or not model or len(model) > 100:
            return self.reply(400, {"error": "Enter an upstream model ID"})
        try:
            classes = (
                (
                    body.get("approved_classes", [])
                    if self.data_classes.enabled()
                    else []
                )
                if self.catalog
                else None
            )
            if classes is not None:
                known_classes = {item["name"] for item in self.data_classes.list()}
        except StorageUnavailable:
            return self.reply(
                503, {"error": "Keeplane settings storage is unavailable"}
            )
        if classes is not None:
            if (
                not isinstance(classes, list)
                or any(
                    not isinstance(item, str) or item not in known_classes
                    for item in classes
                )
                or len(classes) != len(set(classes))
            ):
                return self.reply(400, {"error": "Choose valid data classes"})
        if source in self.cloud_base_urls:
            return self.add_cloud_model(body, name, model, classes)
        sources = {
            "fixture": "http://model:18080/v1",
            "qwen": "http://qwen:8080/v1",
            "guarded": "http://guarded-provider:18081/v1",
        }
        if source == "runner":
            address = body.get("address", "")
            checked_status, checked = self.local_runner(address, model)
            if checked_status != 200:
                # Nothing reaches the gateway before the runner answers.
                return self.reply(
                    checked_status,
                    {"error": checked["error"] + " Nothing was saved."},
                )
            sources["runner"] = address.rstrip("/") + "/v1"
            context_tokens = self.runner_context(address, model)
        else:
            context_tokens = None
        if source not in sources:
            return self.reply(400, {"error": "Choose a supported local source"})
        if source in ("qwen", "guarded"):
            try:
                with urlopen("http://qwen:8080/health", timeout=10) as response:
                    if response.status != 200:
                        raise URLError("Qwen is still loading")
            except (HTTPError, URLError, TimeoutError):
                return self.reply(503, {"error": "The local Qwen runner is not ready"})
        if source == "guarded":
            if not self.trial_key:
                return self.reply(
                    503, {"error": "The disposable test key is not configured"}
                )
            try:
                with urlopen(
                    "http://guarded-provider:18081/health", timeout=2
                ) as response:
                    if response.status != 200:
                        raise URLError("Guarded endpoint is still loading")
            except (HTTPError, URLError, TimeoutError):
                return self.reply(503, {"error": "The guarded endpoint is not ready"})
        listed_status, listed = self.gateway.request("/v1/models", timeout=10)
        if listed_status != 200:
            return self.reply(listed_status, listed)
        if name in {item.get("id") for item in listed.get("data", [])}:
            resource_status, resource_result = self.gateway_model_resources()
            if resource_status != 200:
                return self.reply(resource_status, resource_result)
            existing = next(
                (
                    item.get("value", {})
                    for item in resource_result.get("resources", [])
                    if item.get("id") == name
                ),
                None,
            )
            if name == "local-fixture":
                existing = {
                    "params": {"model": "mock-local", "baseUrl": sources["fixture"]}
                }
            expected_auth = (
                {"key": {"value": self.trial_key}} if source == "guarded" else None
            )
            if (
                existing
                and existing.get("params")
                == {"model": model, "baseUrl": sources[source]}
                and (source != "guarded" or existing.get("auth") == expected_auth)
            ):
                return self.reply(200, {"name": name, "existing": True})
            return self.reply(
                409, {"error": "A model with this name is already registered"}
            )
        # External endpoints and credentials need account and policy controls.
        resource = {
            "id": name,
            "name": name,
            "provider": {"custom": {"formats": [{"type": "completions"}]}},
            "params": {"model": model, "baseUrl": sources[source]},
        }
        if source == "guarded":
            resource["auth"] = {"key": {"value": self.trial_key}}
        status, result = self.gateway.request(
            "/api/config/resources/llm.model",
            {"resources": [{"value": resource}]},
            "PUT",
        )
        if status != 200:
            if classes is not None:
                if self.undo_new_model(name, resource["params"]):
                    return self.reply(
                        503,
                        {
                            "error": "The gateway didn't register it. Nothing was saved."
                        },
                    )
                if status >= 500:
                    return self.reply(
                        503,
                        {
                            "error": "The gateway didn't register it. "
                            + MAY_REMAIN_IN_GATEWAY
                        },
                    )
            return self.reply(status, result)
        if classes is None:
            return self.reply(200, {"name": name})
        params = resource["params"]
        model_revision = self.confirm_new_model(name, params)
        if model_revision is None:
            removed = self.undo_new_model(name, params)
            return self.reply(
                503,
                {
                    # Spec 004 ST10 and D170: say "Nothing was saved." only
                    # when the gateway entry this request wrote is gone.
                    "error": "The model didn't answer through the gateway. "
                    + (
                        "Nothing was saved." if removed else MAY_REMAIN_IN_GATEWAY
                    )
                },
            )
        readback = self.every_copy_reads(name, model_revision)
        if not readback.complete:
            removed = self.undo_new_model(name, params)
            return self.reply(503, not_added(name, readback, removed))
        try:
            approval = self.catalog.approve(
                name,
                classes,
                model_revision,
                self.actor(),
                owned_by_keeplane=True,
                **({"context_tokens": context_tokens} if context_tokens else {}),
                # Every source here runs locally; its usage is never priced.
                added_from=("local", "", ""),
            )
        except (ValueError, IdentityError, StorageUnavailable):
            removed = self.undo_new_model(name, params)
            return self.reply(503, approval_not_saved(removed))
        return self.reply(
            200, {"name": name, "approved_classes": approval["approved_classes"]}
        )
