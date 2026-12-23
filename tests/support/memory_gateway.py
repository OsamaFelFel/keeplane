"""A second ``Gateway``, held in memory: the proof the interface can be swapped.

It speaks no HTTP and knows no agentgateway path, format or address.
"""

from copy import deepcopy
from urllib.parse import urlsplit

from integrations.gateway.interface import Gateway

NOT_FOUND = (404, {"error": {"code": "model_not_found"}})


class MemoryCopies:
    """A gateway with one address: nothing else has to read a change back."""

    copies, misconfigured = [], False

    def confirm(self, model_id, expected, file_config=None):
        return type("Readback", (), {"total": 0, "confirmed": 0, "complete": True})()


class MemoryGateway(Gateway):
    product = "memory"

    def __init__(self):
        self.records, self.revisions, self.keys = {}, {}, {}
        self.applied = {}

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
        path = f"{directory}/memory-{len(self.keys)}"
        self.keys[path] = value
        return path

    def remove_provider_key(self, directory, path):
        return self.keys.pop(path, None) is not None

    def provider_key_file(self, definition):
        return definition.get("auth", {}).get("key", {}).get("value", {}).get("file")

    def manages_provider_key(self, directory, path):
        return path in self.keys

    def names_provider_key(self, name):
        return name.startswith("memory-") and "/" not in name

    def guarded_config(self, base, models, targets, **options):
        self.applied = {"base": deepcopy(base), "models": deepcopy(models)}
        return deepcopy(self.applied)

    def entry_check(self, host, path, model_expression, **options):
        return {"ask": host + path}

    def developer_key_exchange(self, host, model_id, fingerprint, provider, **options):
        return {"ask": host, "model": model_id}

    def read_applied_config(self):
        return deepcopy(self.applied)

    def verify_applied_config(self, applied_config, generated, models, targets):
        if applied_config != generated:
            raise ValueError("The generated checks are not applied")

    def check_compatibility(self):
        return True, "In memory"

    def serving_copies(self, environ=None):
        return MemoryCopies()

    def no_other_copies(self):
        return MemoryCopies()

    def developer_address(self, value):
        if not value:
            return None
        url = urlsplit(value)
        return f"{url.scheme}://{url.netloc}{url.path.rstrip('/')}"

    def read_model_serving(self, model_id, key_choice):
        return (model_id, key_choice, deepcopy(self.records[model_id]))

    def limit_admin_writes(self, config, *, environ=None, key_directory=None):
        return {**config, "limited": True}

    def require_admin_limit(self, config, *, environ=None, key_directory=None):
        if not config.get("limited"):
            raise ValueError("The gateway's admin interface is not limited yet")

    def admin_write_limit(self):
        return 200, {"limited": False, "http_addresses": None}

    def list_stored_rows(self):
        return 200, {
            "resources": [
                {"kind": "llm.model", **row} for row in deepcopy(self.records).values()
            ]
        }

    def stored_row_problems(self, row, *, environ=None, key_directory=None):
        return [] if row.get("kind") == "llm.model" else ["only model rows"]
