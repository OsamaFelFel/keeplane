"""``GET /api/cost``: Keeplane's estimate against what confirms it, for an admin.

Read-only and worked out from what is stored (``cost_totals``). The answer has no
developer in it. Nothing here contacts a provider.
"""

from common.api import admin, failure
from common.errors import StorageUnavailable
from django.db import DatabaseError
from django.views.decorators.cache import never_cache
from rest_framework.decorators import api_view
from rest_framework.response import Response

from . import cost_totals

UNAVAILABLE = "Keeplane usage storage is unavailable"


@never_cache
@api_view(["GET"])
def cost(request):
    user, denied = admin(request)
    if denied:
        return denied
    if set(request.query_params) - {"period"}:
        return failure(400, "Send only a period")
    asked = request.query_params.getlist("period")
    if len(asked) > 1:
        return failure(400, "Send one period")
    period = asked[0] if asked else "today"
    if period not in cost_totals.PERIODS:
        return failure(400, "Send period as today, this_month or last_month")
    try:
        return Response(cost_totals.build(period))
    except (DatabaseError, StorageUnavailable):
        return failure(503, UNAVAILABLE)
