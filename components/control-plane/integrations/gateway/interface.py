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
- a chat answer: ``{"choices": [{"message": {"content"}}]}``.
"""

from abc import ABC, abstractmethod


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
        """The definitions as they are now, read once with a short limit and no key sent."""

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

    # Generated config

    @abstractmethod
    def guarded_config(self, base, models, targets, **options):
        """The complete config that puts Keeplane's checks on the starting file's models."""

    # The entry check the gateway calls

    @abstractmethod
    def entry_check(self, host, path, model_expression, **options):
        """Tell the gateway to ask Keeplane before a request, and to refuse without an answer."""

    # The developer-key exchange the gateway calls

    @abstractmethod
    def developer_key_exchange(self, host, model_id, fingerprint, provider, **options):
        """Tell the gateway to fetch the developer's own provider key from Keeplane per request."""

    # Read-back of the applied config

    @abstractmethod
    def read_applied_config(self):
        """The config the gateway is serving now, not the one written."""

    @abstractmethod
    def verify_applied_config(self, applied_config, generated, models, targets):
        """Refuse unless the served config holds exactly the generated checks."""

    # Preflight and key checks of the gateway itself

    @abstractmethod
    def check_compatibility(self):
        """``(passed, message)`` for a gateway a customer runs, without changing it.

        The gateway checked is the one the preflight Job's environment names,
        not the one this instance connects to.
        """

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
    def list_stored_rows(self):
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

    # The gateway's public address given to developers

    @abstractmethod
    def developer_address(self, value):
        """The configured public address in the form developers' programs use, or None."""

    # Publishing a changed model definition and reading how a model is served

    @abstractmethod
    def read_model_serving(self, model_id, key_choice):
        """A snapshot of everything that decides how one model is served."""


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
    ),
    "Generated config": ("guarded_config",),
    "The entry check the gateway calls": ("entry_check",),
    "The developer-key exchange the gateway calls": ("developer_key_exchange",),
    "Read-back of the applied config": (
        "read_applied_config",
        "verify_applied_config",
    ),
    "Preflight and key checks of the gateway itself": ("check_compatibility",),
    "The limit on the gateway's admin interface": (
        "limit_admin_writes",
        "require_admin_limit",
        "admin_write_limit",
        "list_stored_rows",
        "stored_row_problems",
    ),
    "Gateway copies and guard status": ("serving_copies", "no_other_copies"),
    "The gateway's public address given to developers": ("developer_address",),
    "Publishing a changed model definition, and reading how a model is served": (
        "read_model_serving",
    ),
}
