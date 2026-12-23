"""``Gateway`` for agentgateway.

Each method maps one thing Keeplane needs to agentgateway's admin and model
routes, or to the module of this package that does it.
"""

import os

from ..interface import Gateway
from . import (
    admin_limit,
    applied,
    copies,
    keys,
    preflight,
    runtime_binding,
    runtime_config,
)
from .adapter import AgentgatewayModelAdapter
from .runtime_readback import require_applied_overlay

DEFINITIONS = "/api/config/resources/llm.model"


def _values(environ, key_directory):
    return admin_limit.install_values(
        os.environ if environ is None else environ, key_directory
    )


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
        return bool(keys.KEY_NAME.fullmatch(name))

    def guarded_config(self, base, models, targets, **options):
        return runtime_config.overlay(base, models, targets, **options)

    def entry_check(self, host, path, model_expression, **options):
        return runtime_config.callback(host, path, model_expression, **options)

    def developer_key_exchange(self, host, model_id, fingerprint, provider, **options):
        return runtime_config.personal_exchange(
            host, model_id, fingerprint, provider, **options
        )

    def read_applied_config(self):
        return applied.read_applied(self)

    def verify_applied_config(self, applied_config, generated, models, targets):
        require_applied_overlay(applied_config, generated, models, targets)

    def check_compatibility(self):
        # Not this instance's address or keys: the preflight module reads the
        # preflight Job's own environment (GATEWAY_URL and the key files).
        return preflight.check()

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

    def list_stored_rows(self):
        return self.request("/api/config/resources", timeout=10)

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

    def developer_address(self, value):
        from common.gateway_address import public_gateway_url

        return public_gateway_url(value)

    def read_model_serving(self, model_id, key_choice):
        return runtime_binding.read_model_binding(self, model_id, key_choice)


class AgentgatewayGateway(AgentgatewayFeatures, AgentgatewayModelAdapter):
    """The running app's gateway.

    It is also the adapter itself, for the callers not yet moved to the facade.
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
