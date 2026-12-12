"""Protected, read-only model catalog for developer clients."""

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
from django.db import transaction
from common.api import DATA_CLASSES, IDENTITY, MODEL_GATEWAY
from common.errors import StorageUnavailable
from projects.access import organization_project_access
from projects.services import DjangoProjectStore, ProjectError
from . import caching_settings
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
        models = model_policy().eligible_model_ids(project_id)
    except GatewayUnavailable:
        return gateway_unreachable()
    except (ModelPolicyUnavailable, StorageUnavailable):
        return Response({"error": "Model policy is unavailable"}, status=503)
    return Response(
        {"project_id": project_id, "models": [{"id": name} for name in sorted(models)]}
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
        status, registry = MODEL_GATEWAY.resources()
        if status != 200:
            return gateway_unreachable()
        rows = registry_rows(registry, "resources")
        value = next((row.get("value") for row in rows if row["id"] == model_id), None)
        anthropic = isinstance(value, dict) and value.get("provider") == "anthropic"
        allowed = anthropic and DATA_CLASSES.prompt_caching_allowed(project_id)
    except (ModelPolicyUnavailable, StorageUnavailable):
        return Response({"error": "Prompt caching setting is unavailable"}, status=503)
    return Response(
        {"project_id": project_id, "model_id": model_id, "prompt_caching": allowed}
    )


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
