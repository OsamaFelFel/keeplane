"""``Gateway`` for agentgateway.

Each method maps one thing Keeplane needs to agentgateway's admin and model
routes, or to the module of this package that does it.
"""

import os
from copy import deepcopy
from pathlib import Path
from urllib.parse import quote

from .. import key_files
from ..interface import (
    DEFINITION_HEADER,
    AppliedStateUnavailable,
    Gateway,
    LoadedModels,
    RuntimeInstallationUnavailable,
)
from . import (
    admin_limit,
    applied,
    copies,
    keys,
    preflight,
    runtime_binding,
    runtime_config,
)
from .adapter import GATEWAY_CA_FILE, AgentgatewayModelAdapter, gateway_tls_context
from .runtime_readback import require_applied_models, require_applied_overlay

DEFINITIONS = "/api/config/resources/llm.model"
# The admin address a managed gateway's own config must keep, and the model
# address of the gateway beside a process in its network namespace.
ADMIN_ADDRESS = "127.0.0.1:15000"
OWN_ADDRESS = "http://127.0.0.1:4000"
# Kind of key -> (the key file the next one stands in for, a path that needs it).
NEXT_KEYS = {
    "admin": ("admin_key_file", "/api/runtime"),
    "runtime": ("runtime_key_file", "/v1/models"),
}
# Headers a published definition strips before the request reaches its provider.
REMOVE_HEADERS = [
    DEFINITION_HEADER,
    "x-keeplane-project-id",
    "x-keeplane-gateway-credential",
    "x-keeplane-actor-id",
    "x-keeplane-workload-id",
    "x-api-key",
    "x-provider-authorization",
]


def _next_key_file(current):
    """The next key mounted beside a current key file, or "" when none is."""
    if not current:
        return ""
    candidate = Path(current).with_name(Path(current).name + "-next")
    return str(candidate) if candidate.is_file() else ""


# The providers whose loaded form the read-back knows how to compare.
COMPARABLE_PROVIDERS = (
    "openAI",
    "anthropic",
    {"custom": {"formats": [{"type": "completions"}]}},
)


def _routed_names(applied_config):
    """The models the applied config routes, whatever their definition."""
    names = set()
    for row in applied_config["backends"]:
        router = row.get("backend", {}).get("llmRouter")
        if router is not None:
            names.update(model["name"] for model in router["target"]["models"])
    return names


def _values(environ, key_directory):
    return admin_limit.install_values(
        os.environ if environ is None else environ, key_directory
    )


# The applied name of the guard's listener, port 5000.
PROTECTED_BIND = "bind/5000"


class AgentgatewayFeatures(Gateway):
    """The feature methods, over ``request``, ``resources``, ``models``,
    ``delete_model`` and ``restore_model``."""

    product = "agentgateway"

    def list_model_definitions(self):
        return self.resources()

    def poll_model_definitions(self):
        return self.request(DEFINITIONS, timeout=5)

    def register_models(self, values):
        return self.request(
            DEFINITIONS, {"resources": [{"value": value} for value in values]}, "PUT"
        )

    def change_model(self, model_id, value):
        return self.request(DEFINITIONS + "/" + model_id, {"value": value}, "PUT")

    def remove_model(self, model_id):
        return self.delete_model(model_id)

    def withdraw_model(self, model_id):
        return self.request(DEFINITIONS + "/" + model_id, method="DELETE")

    def write_back_model(self, value):
        return self.restore_model(value)

    def served_models(self, timeout=None):
        if timeout is None:
            return self.models()
        return self.request("/v1/models", timeout=timeout)

    def runtime_health(self):
        return self.request("/api/runtime", timeout=10)

    def call_model(self, body, **limits):
        return self.request("/v1/chat/completions", body, **limits)

    def current_model_definitions(self):
        return self.request(DEFINITIONS, timeout=5, connection_retries=0)

    def save_provider_key(self, directory, value):
        return keys.save(directory, value)

    def remove_provider_key(self, directory, path):
        return keys.remove(directory, path)

    def provider_key_file(self, definition):
        return keys.from_resource(definition)

    def manages_provider_key(self, directory, path):
        return keys.is_managed(directory, path)

    def names_provider_key(self, name):
        return bool(key_files.KEY_NAME.fullmatch(name))

    def read_private_provider_key(self, directory, name):
        return keys.read_private(directory, name)

    def read_managed_provider_key(self, directory, path):
        return keys.read_managed(directory, path)

    def discard_provider_key(self, directory, name):
        return keys.discard(directory, name)

    def repair_provider_key_permissions(self, directory, *, uid=65532, gid=65532):
        key_files.repair_permissions(directory, uid=uid, gid=gid)

    def guarded_config(self, base, models, targets, **options):
        return runtime_config.overlay(base, models, targets, **options)

    def require_private_admin(self, base):
        if base["config"].get("adminAddr") != ADMIN_ADDRESS:
            raise ValueError("The gateway's admin address must stay on loopback")

    def retry_policy(self):
        return (
            runtime_config.ATTEMPT_TIMEOUT,
            runtime_config.RETRY_ATTEMPTS,
            runtime_config.RETRY_BACKOFF,
        )

    def entry_check(self, host, path, model_expression, **options):
        return runtime_config.callback(host, path, model_expression, **options)

    def checked_copies(self, config):
        return runtime_config.callback_copies(config)

    def checked_models(self, config):
        return runtime_config.checked_models(config)

    def app_tls_port(self):
        return admin_limit.APP_TLS_PORT

    def developer_key_exchange(self, host, model_id, fingerprint, provider, **options):
        return runtime_config.personal_exchange(
            host, model_id, fingerprint, provider, **options
        )

    def read_applied_config(self):
        return applied.read_applied(self)

    def verify_applied_config(
        self, applied_config, generated, models, targets, *, app_tls=None
    ):
        # Without the option, the read-back is called exactly as it was.
        options = {} if app_tls is None else {"app_tls": app_tls}
        require_applied_overlay(applied_config, generated, models, targets, **options)

    def verify_applied_models(self, applied_config, definitions, models, targets):
        require_applied_models(applied_config, definitions, models, targets)

    def model_targets(self, applied_config, model_ids):
        return runtime_config.model_backends(applied_config, model_ids)

    def applied_config_digest(self, applied_config):
        return applied.applied_fingerprint(applied_config)

    def applied_guard_digest(self, applied_config):
        return applied.guard_fingerprint(applied_config)

    def serves_protected(self, applied_config):
        return any(bind.get("key") == PROTECTED_BIND for bind in applied_config["binds"])

    def read_own_applied_config(self):
        return applied.read_local_applied()

    def loaded_config(self):
        return self.request("/api/config", timeout=5, connection_retries=0)

    def effective_config(self):
        return self.request("/api/config/effective", timeout=5, connection_retries=0)

    def read_loaded_models(self, timeout=3):
        unreadable = AppliedStateUnavailable("This copy's models cannot be read")
        status, listing = self.served_models(timeout=timeout)
        try:
            if status != 200:
                raise unreadable
            names = {row["id"] for row in listing["data"]}
            try:
                served = self.read_applied_config()
            except applied.AppliedRouteAbsent:
                return LoadedModels(frozenset(names))
            digest = self.applied_config_digest(served)
            return LoadedModels(
                frozenset(names | _routed_names(served)), served, digest
            )
        except (AttributeError, KeyError, TypeError):
            raise unreadable from None

    def loaded_app_calls(self, applied_config):
        return applied.app_calls(applied_config)

    def loaded_definition_matches(self, loaded, definition):
        if loaded.applied is None:
            return None
        params = definition.get("params")
        if (
            not isinstance(params, dict)
            or set(params) - {"model", "baseUrl"}
            or definition.get("provider") not in COMPARABLE_PROVIDERS
        ):
            return None
        model_id = definition["name"]
        key_choice = "shared" if definition.get("auth") else "none"
        try:
            targets = self.model_targets(loaded.applied, [model_id])
            self.verify_applied_models(
                loaded.applied,
                [{"id": model_id, "value": definition}],
                {model_id: {"key_choice": key_choice}},
                targets,
            )
        except RuntimeInstallationUnavailable:
            return False
        except (AttributeError, KeyError, TypeError, ValueError, StopIteration):
            raise AppliedStateUnavailable(
                "This copy's applied configuration cannot be read"
            ) from None
        return True

    def check_compatibility(self):
        # Not this instance's address or keys: the preflight module reads the
        # preflight Job's own environment (GATEWAY_URL and the key files).
        return preflight.check()

    def server_address(self):
        return self.base_url

    def next_key_answer(self, kind):
        attribute, path = NEXT_KEYS[kind]
        files = {
            "runtime_key_file": getattr(self, "runtime_key_file", ""),
            "admin_key_file": getattr(self, "admin_key_file", ""),
        }
        files[attribute] = _next_key_file(files[attribute])
        if not files[attribute]:
            return None
        candidate = AgentgatewayModelAdapter(self.base_url, **files)
        return candidate.request(path, timeout=10)

    def certificate_authority_file(self):
        return os.environ.get(GATEWAY_CA_FILE, "")

    def server_certificate(self, now, warning_days):
        from common import certificates

        address = certificates.https_address(self.base_url)
        if address is None:
            return None
        try:
            context = gateway_tls_context()
        except (OSError, ValueError):
            return {
                "address": "%s:%s" % address,
                "trusted": False,
                "problem": "the gateway CA file cannot be loaded",
            }
        return certificates.server_certificate(*address, context, now, warning_days)

    def limit_admin_writes(self, config, *, environ=None, key_directory=None):
        return admin_limit.limited_base(config, _values(environ, key_directory))

    def require_admin_limit(self, config, *, environ=None, key_directory=None):
        admin_limit.require_limited(config, _values(environ, key_directory))

    def admin_write_limit(self):
        status, config = self.request("/api/config", timeout=5)
        if status != 200 or not isinstance(config, dict):
            return (status if status != 200 else 503), {}
        rule = admin_limit.limit_of(config)
        return 200, {
            "limited": rule is not None,
            "http_addresses": admin_limit.listed_addresses(rule),
        }

    def list_stored_rows(self, timeout=10, **limits):
        return self.request("/api/config/resources", timeout=timeout, **limits)

    def stored_row_problems(self, row, *, environ=None, key_directory=None):
        # The listing can include what the configuration file itself says.
        if isinstance(row, dict) and row.get("source") == "file":
            return []
        if not isinstance(row, dict) or row.get("kind") != "llm.model":
            return ["only model rows may be stored"]
        return admin_limit.row_problems(
            row.get("value"), _values(environ, key_directory)
        )

    def serving_copies(self, environ=None):
        return copies.GatewayCopies.from_environment(self, environ)

    def no_other_copies(self):
        return copies.GatewayCopies([])

    def names_copy(self, value):
        return bool(runtime_config.COPY_NAME.fullmatch(value))

    def is_own_loopback(self):
        return self.base_url == OWN_ADDRESS

    def developer_address(self, value):
        from common.gateway_address import public_gateway_url

        return public_gateway_url(value)

    def read_model_serving(self, model_id, key_choice):
        return runtime_binding.read_model_binding(self, model_id, key_choice)

    def definition_to_publish(self, value, generation):
        value = deepcopy(value)
        value["authorization"] = {
            "rules": [
                {
                    "require": (
                        '(request.method == "GET" && request.path == "/v1/models") || '
                        f'request.headers["{DEFINITION_HEADER}"] == "{generation}"'
                    )
                }
            ]
        }
        # Authorization must be overwritten by the final trusted key callback.
        # Removing it here would also remove that server-selected provider key.
        value["requestHeaders"] = {"remove": list(REMOVE_HEADERS)}
        return value

    def publish_definition(self, model_id, value):
        return self.request(
            DEFINITIONS + "/" + quote(model_id, safe=""),
            {"value": value},
            method="PUT",
            timeout=5,
            connection_retries=0,
        )


class AgentgatewayGateway(AgentgatewayFeatures, AgentgatewayModelAdapter):
    """The running app's gateway.

    It is also the adapter itself, so it can be passed where a connection is
    taken.
    """


class AgentgatewayOver(AgentgatewayFeatures):
    """The features over a given connection: an adapter, or a test's stand-in."""

    def __init__(self, transport):
        self.transport = transport

    def __getattr__(self, name):
        return getattr(self.transport, name)


def over(connection):
    """``Gateway`` over a connection that was handed in."""
    return AgentgatewayOver(connection)


def configured(environ=None):
    """The gateway the server's environment names."""
    environ = os.environ if environ is None else environ
    return AgentgatewayGateway(
        environ.get("GATEWAY_URL", "http://gateway:4000"),
        environ.get("GATEWAY_RUNTIME_KEY_FILE", ""),
        environ.get("GATEWAY_ADMIN_KEY_FILE", ""),
    )
