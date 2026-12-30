"""What Keeplane needs from a gateway: one place to read before changing it.

``Gateway`` has a method for every gateway feature Keeplane's server uses
(ADR 038 decision 8). Each gateway product implements it in its own
sub-package; ``selection`` picks the one configured. ``ROWS`` names the
features and their methods, and the table in README.md is checked against it.

Answers from a management or model call are ``(status, body)``, an HTTP status
and the decoded body, and a gateway that can't be reached answers 503. Callers
also read these shapes, so a second product has to give them:

- stored definitions: ``{"resources": [{"id", "revision", "value"}]}``, where
  ``value`` is the model definition and a shared key is named in it as
  ``{"auth": {"key": {"value": {"file": path}}}}``;
- served models: ``{"data": [{"id"}]}``;
- health: ``{"build": {"version"}}``;
- a model the gateway does not know yet: 404 with
  ``{"error": {"code": "model_not_found"}}``;
- a chat answer: ``{"choices": [{"message": {"content"}}]}``;
- the loaded and the effective config: ``{"config", "gateways", "binds",
  "policies"}``, with the models the config file defines in
  ``llm.models[].name``;
- the applied config: its listeners in ``binds[].key``, the protected one named
  ``bind/5000``;
- the store's listing: ``{"resources": [{"kind": "llm.model", ...}]}``.
"""

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

# Keeplane's header naming the published definition a request must carry.
DEFINITION_HEADER = "x-keeplane-definition-generation"
# The most bytes of a gateway configuration Keeplane reads.
MAX_CONFIG_BYTES = 1024 * 1024


class RuntimeInstallationUnavailable(ValueError):
    """The protected runtime cannot be generated, installed or confirmed."""


class AdminAnswerUnusable(RuntimeInstallationUnavailable):
    """The admin service answered, but what it sent cannot be used."""


class AppliedStateUnavailable(ValueError):
    """What the gateway is serving cannot be read or understood."""


NETWORK_NAME = re.compile(
    r"(?=.{1,253}\Z)[A-Za-z0-9](?:-*[A-Za-z0-9])*(?:\.[A-Za-z0-9](?:-*[A-Za-z0-9])*)*"
)
# A certificate name may hold "_", as Compose service names do. A host name may
# not: the pinned gateway loads such an address and then never connects to it.
CERTIFICATE_NAME = re.compile(
    r"(?=.{1,253}\Z)[A-Za-z0-9](?:[_-]*[A-Za-z0-9])*(?:\.[A-Za-z0-9](?:[_-]*[A-Za-z0-9])*)*"
)
FILE_PATH = re.compile(r"(/[A-Za-z0-9._-]+)+")


@dataclass(frozen=True)
class AppTls:
    """The app's TLS listener, for the calls the gateway makes to Keeplane.

    Optional everywhere it is taken: without it those calls are the plain ones.
    ``host`` is the listener's network name; the port is ``app_tls_port()``.
    ``server_name`` is the name the app's certificate must carry. ``ca_file``
    is the one CA file that certificate is checked against, at the same path
    for the gateway and for the process that reads the gateway back.
    """

    host: str
    server_name: str
    ca_file: str

    def __post_init__(self):
        for value, shape in (
            (self.host, NETWORK_NAME),
            (self.server_name, CERTIFICATE_NAME),
            (self.ca_file, FILE_PATH),
        ):
            if (
                not isinstance(value, str)
                or not shape.fullmatch(value)
                or ".." in value.split("/")
            ):
                raise RuntimeInstallationUnavailable(
                    "The app's TLS settings are not valid"
                )


@dataclass(frozen=True)
class LoadedModels:
    """What one gateway copy has loaded, as far as it can be read.

    ``names`` are the models the copy lists or routes. ``applied`` is its
    applied config, which only the gateway that read it interprets; None when
    the copy serves no applied read because nothing is enrolled on it, so only
    the names are known. ``digest`` is that config's digest, or "".
    """

    names: frozenset
    applied: object = None
    digest: str = ""


class Gateway(ABC):
    # The product's name as ``GATEWAY_PRODUCT`` and the admin's status show it.
    product: str

    # Register, list, change and remove models

    @abstractmethod
    def list_model_definitions(self):
        """Every stored model definition with its revision, riding out a brief server error."""

    @abstractmethod
    def poll_model_definitions(self):
        """The stored definitions read once, while waiting for a change to show."""

    @abstractmethod
    def register_models(self, values):
        """Store these definitions, so the gateway routes to the models."""

    @abstractmethod
    def change_model(self, model_id, value):
        """Replace one stored definition."""

    @abstractmethod
    def remove_model(self, model_id):
        """Delete the definition of a model an admin removes."""

    @abstractmethod
    def withdraw_model(self, model_id):
        """Delete a definition the current request wrote and could not keep."""

    @abstractmethod
    def write_back_model(self, value):
        """Put back a definition whose removal could not be recorded."""

    # Served models and health

    @abstractmethod
    def served_models(self, timeout=None):
        """The models the gateway offers to requests right now."""

    @abstractmethod
    def runtime_health(self):
        """Whether the gateway answers on its management side, and which build it is."""

    # One model call

    @abstractmethod
    def call_model(self, body, **limits):
        """Send one chat request to a model, as the server itself (never a developer).

        ``limits`` are ``timeout`` in seconds and ``connection_retries``.
        """

    # Read a model's current definition before a developer's key is checked or used

    @abstractmethod
    def current_model_definitions(self):
        """The definitions as they are now, for a check made before a key is used.

        Read once, with a short limit and no connection retry. The admin key is
        sent, as on every management read.
        """

    # Shared provider keys the gateway reads

    @abstractmethod
    def save_provider_key(self, directory, value):
        """Store a shared provider key where the gateway reads it; return its path."""

    @abstractmethod
    def remove_provider_key(self, directory, path):
        """Delete a key file Keeplane stored there."""

    @abstractmethod
    def provider_key_file(self, definition):
        """The key file a model definition names, or None."""

    @abstractmethod
    def manages_provider_key(self, directory, path):
        """Whether this path is a key file Keeplane stored."""

    @abstractmethod
    def names_provider_key(self, name):
        """Whether this file name, with no folder, is one Keeplane gives its key files."""

    @abstractmethod
    def read_private_provider_key(self, directory, name):
        """The bytes of one developer's key file, only if nobody else can reach it.

        The folder and the file must belong to this process, closed to everyone
        else; ``OSError`` or ``ValueError`` otherwise.
        """

    @abstractmethod
    def read_managed_provider_key(self, directory, path):
        """The first 2049 bytes of the shared key file at ``path`` in ``directory``.

        None when it is not a regular file; ``OSError`` or ``ValueError`` when
        it cannot be opened.
        """

    @abstractmethod
    def discard_provider_key(self, directory, name):
        """Delete a retired key file for good; True also when it is already gone."""

    @abstractmethod
    def repair_provider_key_permissions(self, directory, *, uid=65532, gid=65532):
        """Give the key folder and its key files to the server's user, closed to others.

        ``ValueError`` for an entry it is not safe to change.
        """

    # Generated config

    @abstractmethod
    def guarded_config(self, base, models, targets, **options):
        """The complete config that puts Keeplane's checks on the starting file's models.

        The option ``app_tls`` (an ``AppTls``) makes every check call the app
        over TLS.
        """

    @abstractmethod
    def require_private_admin(self, base):
        """``ValueError`` unless the starting file keeps the admin address private."""

    @abstractmethod
    def retry_policy(self):
        """How the guarded config retries a model: ``(attempt_timeout, attempts, backoff)``."""

    # The entry check the gateway calls

    @abstractmethod
    def entry_check(self, host, path, model_expression, **options):
        """Tell the gateway to ask Keeplane before a request, and to refuse without an answer.

        With the option ``app_tls``, its address takes the place of ``host``.
        """

    @abstractmethod
    def checked_copies(self, config):
        """The gateway copies the config's checks name; ``{None}`` when they name none."""

    @abstractmethod
    def checked_models(self, config):
        """``{model ID: fingerprint}`` of the config's final checks; None if unreadable."""

    @abstractmethod
    def app_tls_port(self):
        """The app's TLS port: where checks with ``app_tls`` go. No model may use it."""

    # The developer-key exchange the gateway calls

    @abstractmethod
    def developer_key_exchange(self, host, model_id, fingerprint, provider, **options):
        """Tell the gateway to fetch the developer's own provider key from Keeplane per request.

        With the option ``app_tls``, its address takes the place of ``host``.
        """

    # Read-back of the applied config

    @abstractmethod
    def read_applied_config(self):
        """The config the gateway is serving now, not the one written."""

    @abstractmethod
    def verify_applied_config(
        self, applied_config, generated, models, targets, *, app_tls=None
    ):
        """Refuse unless the served config holds exactly the generated checks.

        With ``app_tls``, every check must be the TLS one to exactly that
        listener, name and CA; a plain check is refused.
        """

    @abstractmethod
    def verify_applied_models(self, applied_config, definitions, models, targets):
        """Refuse unless the served models are the stored definitions, checked."""

    @abstractmethod
    def model_targets(self, applied_config, model_ids):
        """``{model_id: target}``: where the served config routes each of these models."""

    @abstractmethod
    def applied_config_digest(self, applied_config):
        """A digest of the served config that request traffic and restarts don't change."""

    @abstractmethod
    def applied_guard_digest(self, applied_config):
        """A digest of the served listeners, policies and start-up settings only.

        Stored models don't change it; ``KeyError`` or ``TypeError`` without them.
        """

    @abstractmethod
    def serves_protected(self, applied_config):
        """Whether the served config has the protected listener."""

    @abstractmethod
    def read_own_applied_config(self):
        """The served config, read by a process beside the gateway, with no key.

        ``AdminAnswerUnusable`` when it answers with something unusable,
        ``RuntimeInstallationUnavailable`` when it can't be reached.
        """

    @abstractmethod
    def loaded_config(self):
        """The config the gateway loaded, read once: ``(status, body)``."""

    @abstractmethod
    def effective_config(self):
        """The loaded config together with what the store adds: ``(status, body)``."""

    @abstractmethod
    def read_loaded_models(self, timeout=3):
        """``LoadedModels`` of the one copy this connects to, never of the shared store.

        ``AppliedStateUnavailable`` when the copy cannot be read: its names do
        not come back, or its applied read fails for any reason other than
        that nothing is enrolled.
        """

    @abstractmethod
    def loaded_app_calls(self, applied_config):
        """How a loaded config calls the app: a set of ``(name, ca)``.

        ``name`` and ``ca`` are the name asked for on the app's certificate and
        the CA's PEM text; both are None for a call over plain HTTP.
        """

    @abstractmethod
    def loaded_definition_matches(self, loaded, definition):
        """Whether ``loaded`` holds this stored definition; None when that cannot be told.

        A shared key itself can never be compared, only that there is one.
        """

    # Preflight and key checks of the gateway itself

    @abstractmethod
    def check_compatibility(self):
        """``(passed, message)`` for a gateway a customer runs, without changing it.

        The gateway checked is the one the preflight Job's environment names,
        not the one this instance connects to.
        """

    @abstractmethod
    def server_address(self):
        """The address this instance connects to the gateway on."""

    @abstractmethod
    def next_key_answer(self, kind):
        """``(status, body)`` to the next ``admin`` or ``runtime`` key, during a rotation.

        None when no next key is mounted beside the current one.
        """

    @abstractmethod
    def certificate_authority_file(self):
        """The mounted CA file trusted for the gateway, or ""."""

    @abstractmethod
    def server_certificate(self, now, warning_days):
        """The report row for the certificate the gateway presents; None without TLS."""

    # The limit on the gateway's admin interface

    @abstractmethod
    def limit_admin_writes(self, config, *, environ=None, key_directory=None):
        """``config`` with the gateway's own limit on admin writes, as a trusted base.

        ``environ`` holds this install's values; ``ValueError`` names a value
        that cannot be used.
        """

    @abstractmethod
    def require_admin_limit(self, config, *, environ=None, key_directory=None):
        """``ValueError`` unless ``config`` carries exactly this install's limit."""

    @abstractmethod
    def admin_write_limit(self):
        """The limit the running gateway has loaded.

        ``(status, {"limited": bool, "http_addresses": tuple or None})``.
        """

    @abstractmethod
    def list_stored_rows(self, timeout=10, **limits):
        """Every row in the gateway's store, of any kind: ``{"resources": [...]}``."""

    @abstractmethod
    def stored_row_problems(self, row, *, environ=None, key_directory=None):
        """Why the limit would refuse this stored row; empty when it would not."""

    # Gateway copies and guard status

    @abstractmethod
    def serving_copies(self, environ=None):
        """The other serving copies an operator lists, each to be read back after a change.

        The result has ``copies`` (a connection to each, with its ``base_url``),
        ``misconfigured``, and ``confirm(model_id, revision, file_config)``,
        whose answer has ``total``, ``confirmed``, ``misconfigured`` and
        ``complete``.
        """

    @abstractmethod
    def no_other_copies(self):
        """The copies of a gateway that has only its one address."""

    @abstractmethod
    def names_copy(self, value):
        """Whether this is a name a gateway copy's Pod can have."""

    @abstractmethod
    def is_own_loopback(self):
        """Whether this instance connects to the gateway beside it, on loopback."""

    # The gateway's public address given to developers

    @abstractmethod
    def developer_address(self, value):
        """The configured public address in the form developers' programs use, or None."""

    # Publishing a changed model definition and reading how a model is served

    @abstractmethod
    def read_model_serving(self, model_id, key_choice):
        """A snapshot of everything that decides how one model is served."""

    @abstractmethod
    def definition_to_publish(self, value, generation):
        """``value`` answering only requests that carry this generation (hex)."""

    @abstractmethod
    def publish_definition(self, model_id, value):
        """Replace one stored definition once, with a short limit and no retry."""


# The features, as ADR 038 decision 8 lists them, and the methods of each.
ROWS = {
    "Register, list, change and remove models": (
        "list_model_definitions",
        "poll_model_definitions",
        "register_models",
        "change_model",
        "remove_model",
        "withdraw_model",
        "write_back_model",
    ),
    "Served models and health": ("served_models", "runtime_health"),
    "One model call": ("call_model",),
    "Read a model's current definition before a developer's key is checked or used": (
        "current_model_definitions",
    ),
    "Shared provider keys the gateway reads": (
        "save_provider_key",
        "remove_provider_key",
        "provider_key_file",
        "manages_provider_key",
        "names_provider_key",
        "read_private_provider_key",
        "read_managed_provider_key",
        "discard_provider_key",
        "repair_provider_key_permissions",
    ),
    "Generated config": ("guarded_config", "require_private_admin", "retry_policy"),
    "The entry check the gateway calls": (
        "entry_check",
        "checked_copies",
        "checked_models",
        "app_tls_port",
    ),
    "The developer-key exchange the gateway calls": ("developer_key_exchange",),
    "Read-back of the applied config": (
        "read_applied_config",
        "verify_applied_config",
        "verify_applied_models",
        "model_targets",
        "applied_config_digest",
        "applied_guard_digest",
        "serves_protected",
        "read_own_applied_config",
        "loaded_config",
        "effective_config",
        "read_loaded_models",
        "loaded_app_calls",
        "loaded_definition_matches",
    ),
    "Preflight and key checks of the gateway itself": (
        "check_compatibility",
        "server_address",
        "next_key_answer",
        "certificate_authority_file",
        "server_certificate",
    ),
    "The limit on the gateway's admin interface": (
        "limit_admin_writes",
        "require_admin_limit",
        "admin_write_limit",
        "list_stored_rows",
        "stored_row_problems",
    ),
    "Gateway copies and guard status": (
        "serving_copies",
        "no_other_copies",
        "names_copy",
        "is_own_loopback",
    ),
    "The gateway's public address given to developers": ("developer_address",),
    "Publishing a changed model definition, and reading how a model is served": (
        "read_model_serving",
        "definition_to_publish",
        "publish_definition",
    ),
}
