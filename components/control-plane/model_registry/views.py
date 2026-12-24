"""Account transport, using the local account use cases during cutover."""

import os

from django.conf import settings
from rest_framework.decorators import api_view
from rest_framework.response import Response
from .use_cases import (
    connection_management,
    copies_install,
    loaded_step,
    model_management,
)

from audit.contracts import AuditError
from accounts.contracts import IdentityError
from common.errors import StorageUnavailable
from integrations.gateway.selection import as_gateway
from model_registry.chat import ask_model
from model_registry.copy_state import cached_report
from model_registry.gateway_link import cached_report as cached_link_report
from request_records.notice import sentence as records_sentence
from model_registry.levels import LevelError, complexity_levels
from model_registry.listing import list_models
from model_registry.persona_rules import (
    PersonaRuleError,
    persona_choices,
    persona_rule_rows,
)
from model_registry.removal import remove_model_setup
from integrations.runners import local_runner


from common.api import (
    CATALOG,
    MODEL_GATEWAY,
    MODEL_GATEWAY_COPIES,
    RUNNER_URLS,
    failure,
    admin,
    action_error,
)


@api_view(["GET", "POST"])
def models(request):
    user, denied = admin(request)
    if denied:
        return denied
    if request.method == "POST":
        denied = action_error(request)
        if denied:
            return denied
        if not isinstance(request.data, dict):
            return failure(400, "Enter a model request")
        status, body = model_management(user).add(request.data)
        return Response(body, status=status)
    try:
        status, listing = list_models(
            as_gateway(MODEL_GATEWAY).served_models,
            as_gateway(MODEL_GATEWAY).list_model_definitions,
            CATALOG,
            os.environ.get("GATEWAY_FILE_CONFIG"),
            RUNNER_URLS,
        )
        if status == 200:
            set_up = set_up_ids(listing)
            listing["levels"] = complexity_levels(CATALOG, set_up)
            listing["persona_rules"] = persona_rule_rows(CATALOG.persona_rules(), set_up)
            listing["personas"] = persona_choices()
            # Spec 004 D110: Edit offers No key for an own-key model only here.
            listing["customer_run_gateway"] = (
                os.environ.get("GATEWAY_MODE", "managed") == "existing"
            )
            listing["admin_interface_not_limited"] = admin_interface_not_limited()
            # The link's state is read only where there is such a link.
            if os.environ.get("GATEWAY_MODE", "managed") != "existing":
                listing["gateway_link"] = True
            # Present only where the gateway copies view applies.
            if copies_install() is not None:
                listing["gateway_copies"] = True
        return Response(listing, status=status)
    except StorageUnavailable:
        return failure(503, "Keeplane settings storage is unavailable")


def admin_interface_not_limited():
    """A protected install whose gateway still runs a base without the limit."""
    if os.environ.get("GATEWAY_MODE", "managed") != "managed" or not (
        settings.RUNTIME_GUARD_MANIFEST_FILE or settings.GUARD_STATUS_CHECK
    ):
        return False
    status, limit = as_gateway(MODEL_GATEWAY).admin_write_limit()
    return status == 200 and not limit["limited"]


def set_up_ids(listing):
    """Models set up in Keeplane with their current gateway definition."""
    return [item["id"] for item in listing["models"] if item.get("approved")]


@api_view(["POST"])
def complexity_level(request, level):
    """Change a level's model, or with a null model_id go back to Keeplane's pick."""
    user, denied = admin(request)
    if denied:
        return denied
    denied = action_error(request)
    if denied:
        return denied
    if not isinstance(request.data, dict):
        return failure(400, "Enter a JSON object")
    if set(request.data) != {"model_id"}:
        return failure(400, "Choose a model or Keeplane's pick")
    try:
        status, listing = list_models(
            as_gateway(MODEL_GATEWAY).served_models,
            as_gateway(MODEL_GATEWAY).list_model_definitions,
            CATALOG,
            os.environ.get("GATEWAY_FILE_CONFIG"),
            RUNNER_URLS,
        )
        if status != 200:
            return Response(listing, status=status)
        candidates = set_up_ids(listing)
        CATALOG.change_level(
            level,
            request.data["model_id"],
            candidates,
            (user["id"], user["username"]),
        )
        return Response({"levels": complexity_levels(CATALOG, candidates)})
    except LevelError as error:
        return failure(error.status, error.message)
    except (IdentityError, AuditError) as error:
        return failure(error.status, error.message)
    except StorageUnavailable:
        return failure(503, "Keeplane settings storage is unavailable")


@api_view(["POST"])
def persona_rule(request, persona):
    """Send a persona's work to a model, or with a null model_id remove its rule."""
    user, denied = admin(request)
    if denied:
        return denied
    denied = action_error(request)
    if denied:
        return denied
    if not isinstance(request.data, dict):
        return failure(400, "Enter a JSON object")
    if set(request.data) != {"model_id"}:
        return failure(400, "Choose a model")
    try:
        status, listing = list_models(
            as_gateway(MODEL_GATEWAY).served_models,
            as_gateway(MODEL_GATEWAY).list_model_definitions,
            CATALOG,
            os.environ.get("GATEWAY_FILE_CONFIG"),
            RUNNER_URLS,
        )
        if status != 200:
            return Response(listing, status=status)
        candidates = set_up_ids(listing)
        CATALOG.set_persona_rule(
            persona,
            request.data["model_id"],
            candidates,
            (user["id"], user["username"]),
        )
        return Response(
            {"persona_rules": persona_rule_rows(CATALOG.persona_rules(), candidates)}
        )
    except PersonaRuleError as error:
        return failure(error.status, error.message)
    except (IdentityError, AuditError) as error:
        return failure(error.status, error.message)
    except StorageUnavailable:
        return failure(503, "Keeplane settings storage is unavailable")


@api_view(["POST", "DELETE"])
def model_setup(request, model_id):
    user, denied = admin(request)
    if denied:
        return denied
    denied = action_error(request)
    if denied:
        return denied
    if request.method == "POST":
        if not isinstance(request.data, dict):
            return failure(400, "Enter a model setup request")
        status, body = model_management(user).setup(model_id, request.data)
        return Response(body, status=status)
    try:
        status, result = remove_model_setup(
            model_id,
            (user["id"], user["username"]),
            CATALOG,
            MODEL_GATEWAY,
            os.environ.get("GATEWAY_FILE_CONFIG"),
            os.environ.get("PROVIDER_KEY_DIR", ""),
            MODEL_GATEWAY_COPIES,
            loaded=loaded_step(),
        )
        return Response(result, status=status)
    except (IdentityError, AuditError) as error:
        return failure(error.status, error.message)
    except StorageUnavailable:
        return failure(503, "Keeplane settings storage is unavailable")


@api_view(["POST"])
def runner_models(request):
    _, denied = admin(request)
    if denied:
        return denied
    if not isinstance(request.data, dict):
        return failure(400, "Enter a runner address")
    status, body = local_runner(request.data.get("address"), RUNNER_URLS)
    return Response(body, status=status)


@api_view(["POST"])
def ask(request):
    _, denied = admin(request)
    if denied:
        return denied
    if not isinstance(request.data, dict):
        return failure(400, "Enter a model request")
    try:
        status, body = ask_model(
            request.data,
            CATALOG,
            MODEL_GATEWAY,
            os.environ.get("GATEWAY_FILE_CONFIG"),
            copies_install(),
        )
        return Response(body, status=status)
    except StorageUnavailable:
        return failure(503, "Keeplane settings storage is unavailable")


@api_view(["GET"])
def gateway_copies(request):
    """What each gateway copy shows now (names and states only)."""
    _, denied = admin(request)
    if denied:
        return denied
    install = copies_install()
    if install is None:
        return Response({"applies": False})
    try:
        report = cached_report(install, os.environ.get("GATEWAY_FILE_CONFIG"))
    except StorageUnavailable:
        report = None
    if report is None:
        return failure(503, "Keeplane settings storage is unavailable")
    return Response(report)


@api_view(["GET"])
def gateway_link(request):
    """How the gateway's calls reach the app (states and certificate dates)."""
    _, denied = admin(request)
    if denied:
        return denied
    report = cached_link_report(
        os.environ,
        copies_install(),
        MODEL_GATEWAY,
        fresh=request.GET.get("fresh") == "1",
    )
    records_off = records_sentence(os.environ, report)
    if records_off:
        report = {**report, "records_off": records_off}
    return Response(report)


@api_view(["GET", "POST"])
def connections(request):
    user, denied = admin(request)
    if denied:
        return denied
    management = connection_management(user)
    if request.method == "POST":
        denied = action_error(request)
        if denied:
            return denied
        status, body = management.add(request.data)
        return Response(body, status=status)
    try:
        status, body = management.listing()
    except StorageUnavailable:
        return failure(503, "Keeplane settings storage is unavailable")
    return Response(body, status=status)


@api_view(["GET", "PATCH", "DELETE"])
def connection(request, connection_id):
    user, denied = admin(request)
    if denied:
        return denied
    management = connection_management(user)
    if request.method == "GET":
        try:
            status, body = management.read(connection_id)
        except StorageUnavailable:
            return failure(503, "Keeplane settings storage is unavailable")
        return Response(body, status=status)
    denied = action_error(request)
    if denied:
        return denied
    if request.method == "DELETE":
        status, body = management.remove(connection_id)
    else:
        status, body = management.change(connection_id, request.data)
    return Response(body, status=status)
