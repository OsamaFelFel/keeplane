"""Protected, read-only model catalog for developer clients."""

import logging
import os
import uuid

from django.conf import settings
from django.views.decorators.cache import never_cache
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.authentication import RuntimeSessionAuthentication, runtime_bearer_only
from accounts.cli_credentials import RuntimeIdentity
from accounts.models import User
from django.db import DatabaseError, transaction
from common.api import CATALOG, DATA_CLASSES, IDENTITY, MODEL_GATEWAY
from common.errors import StorageUnavailable
from integrations.gateway.selection import as_gateway
from projects.access import organization_project_access
from projects.services import DjangoProjectStore, ProjectError
from . import caching_settings
from .models import ModelApproval
from .policy import (
    GATEWAY_UNREACHABLE,
    DjangoModelPolicy,
    GatewayUnavailable,
    ModelPolicyUnavailable,
    registry_rows,
)


def gateway_unreachable():
    """503 naming the gateway as the cause, so the CLI can say so (ST30)."""
    return Response(dict(GATEWAY_UNREACHABLE), status=503)


def model_policy():
    return DjangoModelPolicy(MODEL_GATEWAY, os.environ.get("GATEWAY_FILE_CONFIG"))


@never_cache
@api_view(["GET"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def project_models(request, project_id):
    try:
        project_id = str(uuid.UUID(project_id))
    except (ValueError, TypeError, AttributeError):
        return Response({"error": "This project is unavailable"}, status=403)
    if not organization_project_access(str(request.user.pk), project_id):
        return Response({"error": "This project is unavailable"}, status=403)
    try:
        models = model_policy().eligible_model_ids(
            project_id, user_id=str(request.user.pk)
        )
    except GatewayUnavailable:
        return gateway_unreachable()
    except (ModelPolicyUnavailable, StorageUnavailable):
        return Response({"error": "Model policy is unavailable"}, status=503)
    return Response(
        {"project_id": project_id, "models": [{"id": name} for name in sorted(models)]}
    )


LOGGER = logging.getLogger(__name__)
PROVIDER_KIND_HEADER = "Keeplane-Provider-Kind"
CONTEXT_WINDOW_HEADER = "Keeplane-Context-Window"


def provider_kind(value):
    """The kind of provider a gateway resource's ``provider`` names (ADR 034 section 3).

    ``anthropic`` and ``openai`` for the two cloud providers, ``openai_compatible``
    for a custom model served through an OpenAI-compatible completions route,
    and ``other`` for anything else.
    """
    provider = value.get("provider") if isinstance(value, dict) else None
    if provider == "anthropic":
        return "anthropic"
    if provider == "openAI":
        return "openai"
    if isinstance(provider, dict) and set(provider) == {"custom"}:
        return "openai_compatible"
    return "other"


@never_cache
@runtime_bearer_only
@api_view(["GET"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def model_price(request):
    """A model's rates, so a benchmark can say what a run is expected to cost.

    The same rates usage is priced with (``usage.costs.pricing``): the model's own
    rates when it was added with them, else the shipped list's, input, output and cache
    rates in US dollars per million tokens, and the provider's own model name. ``price`` is
    null for a model with no rates (a local runner, or no row). Any signed-in
    developer may read them.
    """
    model_id = request.query_params.get("model_id", "")
    if (
        request.body
        or set(request.query_params) != {"model_id"}
        or len(request.query_params.getlist("model_id")) != 1
        or not 0 < len(model_id) <= 256
        or any(ord(c) < 32 or ord(c) == 127 for c in model_id)
    ):
        return Response({"error": "Send one model ID"}, status=400)
    from usage import costs

    # The same fields usage is priced from, so a model on a connection gives the
    # rates it was added with.
    origin = (
        ModelApproval.objects.filter(pk=model_id).values(*costs.ORIGIN_FIELDS).first()
        or {}
    )
    _, listed = costs.pricing(origin, costs.price_list())
    price = None
    if listed is not None:
        price = {
            "input_per_million": str(listed.input_per_million),
            "output_per_million": str(listed.output_per_million),
            # What a cache kind is priced at: its own rate, else the input rate, as usage does.
            "cache_write_per_million": str(
                listed.input_per_million
                if listed.cache_write_per_million is None
                else listed.cache_write_per_million
            ),
            "cache_read_per_million": str(
                listed.input_per_million
                if listed.cache_read_per_million is None
                else listed.cache_read_per_million
            ),
        }
    return Response(
        {
            "model_id": model_id,
            "price": price,
            "provider_model": origin.get("provider_model") or None,
        }
    )


NO_USAGE_READING = {"error": "No usage reading is available for this model"}


@never_cache
@runtime_bearer_only
@api_view(["GET"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def usage_reading(request):
    """The usage reading of the key behind a model, for a run (``shown_to`` ``runs``).

    The caller must be signed in with a runtime bearer, must be able to open the
    project and must be offered the model for it (the rule of ``project_models``).
    In every other case (no such model, a model the caller is not offered, no
    connection, the reading off or shown to admins) the answer is one and the same
    404, and no key is read and nothing is fetched.
    """
    from usage import reading_views

    model_id = request.query_params.get("model", "")
    project_id = request.query_params.get("project_id", "")
    if (
        request.body
        or set(request.query_params) != {"model", "project_id"}
        or len(request.query_params.getlist("model")) != 1
        or len(request.query_params.getlist("project_id")) != 1
        or not 0 < len(model_id) <= 256
        or any(ord(c) < 32 or ord(c) == 127 for c in model_id)
    ):
        return Response({"error": "Send one model ID and one project ID"}, status=400)
    unknown = Response(dict(NO_USAGE_READING), status=404)
    try:
        project_id = str(uuid.UUID(project_id))
    except (ValueError, TypeError, AttributeError):
        return unknown
    try:
        # What the caller may use is decided first, so that an outage of the
        # gateway or the policy says nothing about the connection's setting.
        if not organization_project_access(str(request.user.pk), project_id):
            return unknown
        if model_id not in model_policy().eligible_model_ids(
            project_id, user_id=str(request.user.pk)
        ):
            return unknown
        record = reading_views.runs_connection(model_id)
        if record is None:
            return unknown
    except GatewayUnavailable:
        return gateway_unreachable()
    except (ModelPolicyUnavailable, StorageUnavailable, DatabaseError):
        return Response({"error": "Model policy is unavailable"}, status=503)
    try:
        found, reason = reading_views.read(record)
    except (DatabaseError, StorageUnavailable):
        return Response({"error": "Model policy is unavailable"}, status=503)
    if found is None:
        LOGGER.warning("usage reading failed: %s", reason)
        return Response({"error": reading_views.NO_READING}, status=503)
    return Response(
        {
            "key_id": reading_views.key_id(record),
            "usage_usd": format(found.usage_usd, "f"),
            "limit_usd": None
            if found.limit_usd is None
            else format(found.limit_usd, "f"),
            "taken_at": found.taken_at.isoformat(),
        }
    )


@never_cache
@runtime_bearer_only
@api_view(["GET"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def project_prompt_caching(request, project_id):
    """Whether this turn's model may get Keeplane's prompt-cache markers (D108).

    Yes only when the model is served by the anthropic provider (the gateway
    passes the markers on to other providers unchanged, and a strict
    OpenAI-compatible server may refuse them) and the project's data class
    allows caching. The gateway's entry check enforces the class rule too.

    The answer also says the model's ``provider_kind`` (ADR 034 section 3), but
    only to a CLI that asks with the ``Keeplane-Provider-Kind: 1`` header: an
    older CLI refuses an answer with a field it doesn't know, and would then
    turn caching off.

    It says the model's ``context_window`` (tokens, from the model catalog, or
    null when unknown) only to a CLI that asks with ``Keeplane-Context-Window: 1``,
    for the same reason (ADR 034 section 4).
    """
    model_id = request.query_params.get("model_id", "")
    if (
        request.body
        or set(request.query_params) != {"model_id"}
        or len(request.query_params.getlist("model_id")) != 1
        or not 0 < len(model_id) <= 256
        or any(ord(c) < 32 or ord(c) == 127 for c in model_id)
    ):
        return Response({"error": "Send one model ID"}, status=400)
    try:
        project_id = str(uuid.UUID(project_id))
    except (ValueError, TypeError, AttributeError):
        return Response({"error": "This project is unavailable"}, status=403)
    if not organization_project_access(str(request.user.pk), project_id):
        return Response({"error": "This project is unavailable"}, status=403)
    try:
        status, registry = as_gateway(MODEL_GATEWAY).list_model_definitions()
        if status != 200:
            return gateway_unreachable()
        rows = registry_rows(registry, "resources")
        value = next((row.get("value") for row in rows if row["id"] == model_id), None)
        kind = provider_kind(value)
        allowed = kind == "anthropic" and DATA_CLASSES.prompt_caching_allowed(
            project_id
        )
    except (ModelPolicyUnavailable, StorageUnavailable):
        return Response({"error": "Prompt caching setting is unavailable"}, status=503)
    answer = {"project_id": project_id, "model_id": model_id, "prompt_caching": allowed}
    if request.headers.get(PROVIDER_KIND_HEADER) == "1":
        answer["provider_kind"] = kind
    if request.headers.get(CONTEXT_WINDOW_HEADER) == "1":
        try:
            answer["context_window"] = CATALOG.context_windows([model_id])[model_id]
        except Exception:  # noqa: BLE001 - unknown, never a failure of the answer
            LOGGER.warning("The model catalog could not give a context window")
            answer["context_window"] = None
    return Response(answer)


@never_cache
@runtime_bearer_only
@api_view(["GET"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def project_caching_settings(request, project_id):
    """The levels of a project's caching settings that the server holds (ADR 034 section 7).

    ``ceilings`` come from the project's data class: provider caching, and
    stored answers for CI (a project with no class is not held back by either).
    ``organisation`` is what an installed settings layer says, or null. The
    CLI adds the project's own file and the use case, and each level only narrows.
    """
    if request.body or request.query_params:
        return Response({"error": "Send no request details"}, status=400)
    try:
        project_id = str(uuid.UUID(project_id))
    except (ValueError, TypeError, AttributeError):
        return Response({"error": "This project is unavailable"}, status=403)
    if not organization_project_access(str(request.user.pk), project_id):
        return Response({"error": "This project is unavailable"}, status=403)
    try:
        ceilings = {
            "provider_caching": DATA_CLASSES.prompt_caching_allowed(project_id),
            "stored_answers": DATA_CLASSES.stored_answers_allowed(project_id),
        }
    except (ModelPolicyUnavailable, StorageUnavailable):
        return Response({"error": "Caching settings are unavailable"}, status=503)
    return Response({
        "project_id": project_id,
        "ceilings": ceilings,
        "organisation": caching_settings.organisation_settings(project_id),
    })


@never_cache
@runtime_bearer_only
@api_view(["GET", "DELETE"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def session(request):
    """Return the current account or revoke this request's exact credential.

    The account comes with the gateway address the installer set for developers'
    CLIs (ADR 030), or null when Keeplane doesn't know it; never one guessed from
    this request.
    """
    if request.method == "GET":
        return Response(
            {
                "id": str(request.user.pk),
                "username": request.user.username,
                "role": request.user.role,
                "gateway_url": settings.GATEWAY_PUBLIC_URL,
            }
        )
    if request.body:
        return Response({"error": "Send an empty logout request"}, status=400)
    with transaction.atomic():
        User.objects.select_for_update().filter(pk=request.user.pk).first()
        RuntimeSessionAuthentication().authenticate(request)
        RuntimeIdentity(IDENTITY).logout(request.auth)
    return Response(status=204)


@never_cache
@runtime_bearer_only
@api_view(["POST"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def register_project_use(request):
    body = request.data
    if not isinstance(body, dict) or set(body) != {"project_id", "name"}:
        return Response({"error": "Send only a project ID and name"}, status=400)
    try:
        project = DjangoProjectStore().register_use(
            str(request.user.pk), body["project_id"], body["name"]
        )
    except ProjectError as error:
        return Response({"error": error.message}, status=error.status)
    return Response({"project_id": project["id"], "name": project["name"]})
