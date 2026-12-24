"""Assemble model use cases and resolve their effective setup state."""

import os
from integrations.gateway.selection import as_gateway
from common.api import (
    CATALOG,
    DATA_CLASSES,
    MODEL_GATEWAY,
    MODEL_GATEWAY_COPIES,
    RUNNER_URLS,
)
from .connections import ConnectionManagement
from .copy_state import protected_install
from .loaded_confirm import managed_step
from .registration import ModelManagement
from .listing import list_models


def loaded_step():
    """The managed gateway's read of each copy's loaded models, or None."""
    return managed_step(
        os.environ.get("GATEWAY_MODE", "managed"), MODEL_GATEWAY, MODEL_GATEWAY_COPIES
    )


def copies_install():
    """The protected install Ask and the gateway copies view read, or None."""
    return protected_install(
        os.environ.get("GATEWAY_MODE", "managed"), MODEL_GATEWAY, MODEL_GATEWAY_COPIES
    )


def model_management(user):
    return ModelManagement(
        CATALOG,
        DATA_CLASSES,
        MODEL_GATEWAY,
        (user["id"], user["username"]),
        os.environ.get("GATEWAY_MODE", "managed"),
        os.environ.get("GATEWAY_FILE_CONFIG"),
        os.environ.get("PROVIDER_KEY_DIR", ""),
        RUNNER_URLS,
        {
            "openai": os.environ.get("PREVIEW_OPENAI_BASE_URL", ""),
            "anthropic": os.environ.get("PREVIEW_ANTHROPIC_BASE_URL", ""),
        },
        os.environ.get("PREVIEW_PROVIDER_KEY", ""),
        copies=MODEL_GATEWAY_COPIES,
        loaded=loaded_step(),
    )


def effective_model_ids():
    status, listing = list_models(
        as_gateway(MODEL_GATEWAY).served_models,
        as_gateway(MODEL_GATEWAY).list_model_definitions,
        CATALOG,
        os.environ.get("GATEWAY_FILE_CONFIG"),
        RUNNER_URLS,
    )
    if status != 200:
        return status, listing, None
    return 200, {}, {item["id"] for item in listing["models"] if item.get("approved")}


def connection_management(user):
    return ConnectionManagement(model_management(user))
