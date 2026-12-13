"""Runtime routes for developers: the pairs they may use and the start of a pair task."""

import uuid

from accounts.authentication import RuntimeSessionAuthentication, runtime_bearer_only
from common.errors import StorageUnavailable
from django.views.decorators.cache import never_cache
from model_registry import runtime_views as registry_views
from model_registry.policy import GatewayUnavailable, ModelPolicyUnavailable
from projects.access import organization_project_access
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import service


def project_of(request, project_id):
    """The project id, or a refusal response."""
    try:
        project_id = str(uuid.UUID(project_id))
    except (ValueError, TypeError, AttributeError):
        return None, Response({"error": "This project is unavailable"}, status=403)
    if not organization_project_access(str(request.user.pk), project_id):
        return None, Response({"error": "This project is unavailable"}, status=403)
    return project_id, None


def unavailable(error):
    if isinstance(error, GatewayUnavailable):
        return registry_views.gateway_unreachable()
    return Response({"error": "Model policy is unavailable"}, status=503)


@never_cache
@runtime_bearer_only
@api_view(["GET"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def project_pairs(request, project_id):
    """The pairs this developer may use for the project, in name order."""
    project_id, refused = project_of(request, project_id)
    if refused:
        return refused
    try:
        pairs, _ = service.usable(
            registry_views.model_policy(), project_id, str(request.user.pk)
        )
    except (ModelPolicyUnavailable, StorageUnavailable) as error:
        return unavailable(error)
    return Response(
        {"project_id": project_id, "pairs": [service.describe(p) for p in pairs]}
    )


@never_cache
@runtime_bearer_only
@api_view(["POST"])
@authentication_classes([RuntimeSessionAuthentication])
@permission_classes([IsAuthenticated])
def pair_start(request, project_id):
    """Authorize both models of a pair for one task, or give the reason it is refused.

    ``{"name": ...}`` names the pair. The answer names the pair to use, which is the
    first pair an installed policy left in the list when it left the asked one out,
    with a ``note`` that says so.
    """
    body = request.data
    name = body.get("name") if isinstance(body, dict) else None
    if not isinstance(body, dict) or set(body) != {"name"} or not (
        isinstance(name, str) and 0 < len(name) <= 63
    ):
        return Response({"error": "Send only a pair name"}, status=400)
    project_id, refused = project_of(request, project_id)
    if refused:
        return refused
    try:
        pair, note = service.choose(
            registry_views.model_policy(), project_id, str(request.user.pk), name
        )
    except service.PairRefused as error:
        return Response({"error": error.reason}, status=403)
    except (ModelPolicyUnavailable, StorageUnavailable) as error:
        return unavailable(error)
    return Response(
        {
            "project_id": project_id,
            "requested": name,
            "note": note,
            **service.describe(pair),
        }
    )
