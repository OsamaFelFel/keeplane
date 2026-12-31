"""A second ``Gateway``, held in memory: the proof the interface can be swapped.

It speaks no HTTP and knows no agentgateway path, format or address.
"""

import hashlib
import json
from copy import deepcopy
from dataclasses import asdict
from urllib.parse import urlsplit

from integrations.gateway.interface import (
    AppliedStateUnavailable,
    Gateway,
    LoadedModels,
)

NOT_FOUND = (404, {"error": {"code": "model_not_found"}})
ROW_KEYS = {"id", "name", "provider", "params", "auth"}


def install_values(environ, key_directory):
    """The install's ``http`` model addresses and its key folder."""
    addresses = set()
    for runner in environ.get("PREVIEW_RUNNER_URLS", "http://qwen:8080").split(","):
        base = runner.strip().rstrip("/").removesuffix("/v1")
        if base:
            addresses.update((base, base + "/v1"))
    addresses.update(
        item for item in environ.get("KEEPLANE_FIXED_MODEL_URLS", "").split(",") if item
    )
    directory = key_directory or environ.get("PROVIDER_KEY_DIR") or "/provider-keys"
    return {
        "http_addresses": sorted(a for a in addresses if a.startswith("http:")),
        "key_directory": str(directory),
    }


class MemoryCopies:
    """A gateway with one address: nothing else has to read a change back."""

    copies, misconfigured = [], False

    def confirm(self, model_id, expected, file_config=None):
        return type("Readback", (), {"total": 0, "confirmed": 0, "complete": True})()


class MemoryGateway(Gateway):
    product = "memory"

    def __init__(self):
        self.records, self.revisions, self.keys = {}, {}, {}
        self.modes, self.linked, self.saved_keys = {}, set(), 0
        self.applied = {}
        # What this copy has loaded: None follows its store. A test sets the
        # definitions of a copy that is behind, or one of the two states.
        self.holds, self.enrolled, self.readable = None, True, True
        self.loaded_reads = 0
        # How what this copy has loaded calls the app: (name, CA text) rows.
        self.app_calls = []
        self.loaded = {
            "config": {"admin": "private"},
            "gateways": {},
            "binds": [],
            "policies": [],
        }

    def _store(self, value):
        name = value["name"]
        self.revisions[name] = self.revisions.get(name, 0) + 1
        self.records[name] = {
            "id": name,
            "revision": self.revisions[name],
            "value": deepcopy(value),
        }

    def _delete(self, model_id):
        return (200, {}) if self.records.pop(model_id, None) else NOT_FOUND

    def list_model_definitions(self):
        return 200, {"resources": deepcopy(list(self.records.values()))}

    def poll_model_definitions(self):
        return self.list_model_definitions()

    def register_models(self, values):
        for value in values:
            self._store(value)
        return 200, {}

    def change_model(self, model_id, value):
        self._store(value)
        return 200, {}

    def remove_model(self, model_id):
        return self._delete(model_id)

    def withdraw_model(self, model_id):
        return self._delete(model_id)

    def write_back_model(self, value):
        self._store(value)
        return 200, {}

    def served_models(self, timeout=None):
        return 200, {"data": [{"id": name} for name in self.records]}

    def runtime_health(self):
        return 200, {"build": {"version": "memory"}}

    def call_model(self, body, **limits):
        if body["model"] not in self.records:
            return NOT_FOUND
        return 200, {"choices": [{"message": {"content": "OK"}}]}

    def current_model_definitions(self):
        return self.list_model_definitions()

    def save_provider_key(self, directory, value):
        path = f"{directory}/memory-{self.saved_keys}"
        self.saved_keys += 1
        self.modes.setdefault(str(directory), 0o700)
        self.put_key_entry(path, value, 0o600)
        return path

    def put_key_entry(self, path, value, mode):
        """An entry of a key folder, one Keeplane manages or not."""
        self.keys[path], self.modes[path] = value, mode

    def remove_provider_key(self, directory, path):
        if not self.names_provider_key(path.rsplit("/", 1)[-1]):
            return False
        return self.keys.pop(path, None) is not None

    def provider_key_file(self, definition):
        return definition.get("auth", {}).get("key", {}).get("value", {}).get("file")

    def manages_provider_key(self, directory, path):
        return path in self.keys

    def names_provider_key(self, name):
        return name.startswith("memory-") and "/" not in name

    def _key(self, path):
        try:
            return self.keys[path].encode()
        except KeyError:
            raise FileNotFoundError("No such key") from None

    def read_private_provider_key(self, directory, name):
        path = f"{directory}/{name}"
        value = self._key(path)
        if (
            self.modes[str(directory)] not in (0o500, 0o700)
            or self.modes[path] not in (0o400, 0o600)
            or path in self.linked
        ):
            raise ValueError("The key file is not private")
        return value

    def read_managed_provider_key(self, directory, path):
        return self._key(path)

    def discard_provider_key(self, directory, name):
        if str(directory) not in self.modes:
            return False
        self.keys.pop(f"{directory}/{name}", None)
        return True

    def repair_provider_key_permissions(self, directory, *, uid=65532, gid=65532):
        folder = str(directory)
        if folder not in self.modes:
            raise FileNotFoundError("No such key folder")
        managed = [
            path
            for path in self.keys
            if path.rsplit("/", 1)[0] == folder
            and self.names_provider_key(path.rsplit("/", 1)[1])
        ]
        if self.linked.intersection(managed):
            raise ValueError("Provider-key storage contains an unsafe entry")
        for path in managed:
            self.modes[path] = 0o600
        self.modes[folder] = 0o700

    def guarded_config(self, base, models, targets, **options):
        self.applied = {"base": deepcopy(base), "models": deepcopy(models)}
        if options.get("app_tls") is not None:
            self.applied["app_tls"] = asdict(options["app_tls"])
        return deepcopy(self.applied)

    def require_private_admin(self, base):
        if base["config"].get("admin") != "private":
            raise ValueError("The gateway's admin address must stay on loopback")

    def retry_policy(self):
        return ("1s", 1, "1ms")

    def checked_copies(self, config):
        return {config.get("copy")}

    def checked_models(self, config):
        return {
            model_id: row["fingerprint"]
            for model_id, row in config.get("models", {}).items()
        }

    def app_tls_port(self):
        return 9443

    def _app(self, host, app_tls):
        return host if app_tls is None else f"{app_tls.host}:{self.app_tls_port()}"

    def entry_check(self, host, path, model_expression, **options):
        return {"ask": self._app(host, options.get("app_tls")) + path}

    def developer_key_exchange(self, host, model_id, fingerprint, provider, **options):
        return {"ask": self._app(host, options.get("app_tls")), "model": model_id}

    def read_applied_config(self):
        return deepcopy(self.applied)

    def verify_applied_config(
        self, applied_config, generated, models, targets, *, app_tls=None
    ):
        wanted = None if app_tls is None else asdict(app_tls)
        if applied_config != generated or generated.get("app_tls") != wanted:
            raise ValueError("The generated checks are not applied")

    def verify_applied_models(self, applied_config, definitions, models, targets):
        if set(models) - {row["id"] for row in definitions}:
            raise ValueError("A served model has no stored definition")

    def model_targets(self, applied_config, model_ids):
        return {model_id: "memory:" + model_id for model_id in model_ids}

    def applied_config_digest(self, applied_config):
        text = json.dumps(applied_config, sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()

    def applied_guard_digest(self, applied_config):
        return self.applied_config_digest(applied_config)

    def serves_protected(self, applied_config):
        return "binds" in applied_config

    def read_own_applied_config(self):
        return self.read_applied_config()

    def read_loaded_models(self, timeout=3):
        self.loaded_reads += 1
        if not self.readable:
            raise AppliedStateUnavailable("This copy cannot be read")
        held = self.holds
        if held is None:
            held = {name: row["value"] for name, row in self.records.items()}
        if not self.enrolled:
            return LoadedModels(frozenset(held))
        text = json.dumps(held, sort_keys=True)
        digest = hashlib.sha256(text.encode()).hexdigest()
        return LoadedModels(frozenset(held), deepcopy(held), digest)

    def loaded_app_calls(self, applied_config):
        return set(self.app_calls)

    def loaded_definition_matches(self, loaded, definition):
        if loaded.applied is None:
            return None

        def shown(value):
            # A copy never shows which key it holds, only that it has one.
            return (value["provider"], value["params"], bool(value.get("auth")))

        held = loaded.applied.get(definition["name"])
        return held is not None and shown(held) == shown(definition)

    def loaded_config(self):
        return 200, deepcopy(self.loaded)

    def effective_config(self):
        values = [deepcopy(row["value"]) for row in self.records.values()]
        return 200, {**deepcopy(self.loaded), "models": values}

    def server_address(self):
        return "memory:"

    def next_key_answer(self, kind):
        return None

    def certificate_authority_file(self):
        return ""

    def server_certificate(self, now, warning_days):
        return None

    def check_compatibility(self):
        return True, "In memory"

    def serving_copies(self, environ=None):
        return MemoryCopies()

    def no_other_copies(self):
        return MemoryCopies()

    def names_copy(self, value):
        return bool(value) and value == value.lower() and value.replace("-", "").isalnum()

    def is_own_loopback(self):
        return False

    def developer_address(self, value):
        if not value:
            return None
        url = urlsplit(value)
        return f"{url.scheme}://{url.netloc}{url.path.rstrip('/')}"

    def read_model_serving(self, model_id, key_choice):
        return (model_id, key_choice, deepcopy(self.records[model_id]))

    def definition_to_publish(self, value, generation):
        return {**deepcopy(value), "only_generation": generation}

    def publish_definition(self, model_id, value):
        return self.change_model(model_id, value)

    def limit_admin_writes(self, config, *, environ=None, key_directory=None):
        return {**config, "limit": install_values(environ or {}, key_directory)}

    def require_admin_limit(self, config, *, environ=None, key_directory=None):
        if config.get("limit") != install_values(environ or {}, key_directory):
            raise ValueError("The gateway's admin interface is not limited as set")

    def admin_write_limit(self):
        limit = self.loaded.get("limit")
        return 200, {
            "limited": limit is not None,
            "http_addresses": tuple(limit["http_addresses"]) if limit else None,
        }

    def list_stored_rows(self, timeout=10, **limits):
        return 200, {
            "resources": [
                {"kind": "llm.model", **row} for row in deepcopy(self.records).values()
            ]
        }

    def stored_row_problems(self, row, *, environ=None, key_directory=None):
        if row.get("source") == "file":
            return []
        if row.get("kind") != "llm.model":
            return ["only model rows may be stored"]
        values = install_values(environ or {}, key_directory)
        value, problems = row["value"], []
        if set(value) - ROW_KEYS:
            problems.append("it has a field other than the ones Keeplane writes")
        if value.get("id") != value.get("name"):
            problems.append("its id and name differ")
        address = value.get("params", {}).get("baseUrl", "https:")
        if not address.startswith("https:") and address not in values["http_addresses"]:
            problems.append("its address is not https, nor a listed http address")
        path = self.provider_key_file(value)
        if path and not (
            path.startswith(values["key_directory"] + "/")
            and self.names_provider_key(path.rsplit("/", 1)[1])
        ):
            problems.append("its key is not a Keeplane key file")
        return problems
