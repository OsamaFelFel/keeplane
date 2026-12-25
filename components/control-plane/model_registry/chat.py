"""Protected preview Ask use case; the gateway performs model transport."""

import json
import logging
import time

from integrations.gateway.selection import as_gateway
from model_registry.copy_state import ready_everywhere
from model_registry.fingerprints import fingerprint

NOT_READY = (
    "This model is not ready on every gateway copy. That is normal for a few "
    "minutes after a model that is set up is changed or removed; a further "
    "change, an add too, starts the wait again. If it goes on, check Gateway "
    "copies."
)
NO_ANSWER = "The model returned no answer. Try again."
GATEWAY_FAILED = "The gateway could not answer. Try again."
log = logging.getLogger(__name__)


def _log_unread(status, body):
    """The kind and length of an answer Ask can't pass on; never its text,
    which can repeat the prompt."""
    text = body if isinstance(body, str) else json.dumps(body, default=str)
    log.warning(
        "The gateway answered %s with a body of kind %s, %d characters long",
        status,
        type(body).__name__,
        len(text),
    )


def _from_gateway(status, result, install):
    """A failed answer as Ask passes it on. On the protected install a body
    that is not an error object goes to the log only."""
    if (
        not install
        or status == 200
        or isinstance(result, dict)
        and isinstance(result.get("error"), (str, dict))
    ):
        return result
    _log_unread(status, result)
    return {"error": GATEWAY_FAILED}


def ask_model(body, catalog, gateway, file_config, install=None):
    """``install`` is the protected install, where every copy must show the model."""
    model = body.get("model")
    prompt = body.get("prompt")
    if (
        not isinstance(model, str)
        or not isinstance(prompt, str)
        or not prompt.strip()
        or len(prompt) > 8000
    ):
        return 400, {
            "error": "Choose a model and enter a prompt (up to 8000 characters)"
        }

    approval = catalog.get(model)
    if approval is None:
        return 403, {"error": "This model has not been set up for Keeplane"}
    if approval["key_choice"] == "personal":
        return 503, {"error": "Developer-owned provider keys are not available for local requests yet"}
    gateway = as_gateway(gateway)
    status, registry = gateway.list_model_definitions()
    # A copy that cannot read its store answers 500.
    if install and status == 500:
        _log_unread(status, registry)
        return 503, {"error": NOT_READY}
    if status != 200:
        return status, _from_gateway(status, registry, install)
    if approval["gateway_fingerprint"] != fingerprint(
        model, registry.get("resources", []), file_config
    ):
        return 403, {
            "error": "This model changed in the gateway and must be set up again"
        }
    if install and not ready_everywhere(install, model, approval, file_config):
        return 503, {"error": NOT_READY}

    request_body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 64,
    }
    def call():
        status, result = gateway.call_model(request_body, connection_retries=3)
        return status, _from_gateway(status, result, install)

    status, result = call()
    # Another gateway replica may not have applied a registration yet. This
    # explicit not-found response has not reached a model and can be retried.
    if (
        status == 404
        and isinstance(result.get("error"), dict)
        and result["error"].get("code") == "model_not_found"
    ):
        for delay in (0.1, 0.2, 0.4):
            time.sleep(delay)
            status, result = call()
            if (
                status != 404
                or not isinstance(result.get("error"), dict)
                or result["error"].get("code") != "model_not_found"
            ):
                break
    if status != 200:
        return status, result
    if result.get("choices", [{}]) in ([], None):
        return 502, {"error": NO_ANSWER}
    choice = result.get("choices", [{}])[0]
    return 200, {"model": model, "answer": choice.get("message", {}).get("content", "")}
