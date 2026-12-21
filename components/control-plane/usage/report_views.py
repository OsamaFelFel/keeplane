"""``/api/cost/reports``: an admin gives Keeplane a provider's cost report as a file.

The browser reads the file and sends its text. The figures (a day, a model's name as
the report gives it, dollars and counts) are kept for the connection; no file name and
no file text is kept. A file that is not read saves nothing. Days in a new file replace
that connection's rows for those days; other days are left as they are. Nothing here
contacts a provider, and no figure is kept for a developer.
"""

import uuid

from audit.contracts import AuditError
from common import cost_sources
from common.api import AUDIT, action_error, admin, failure
from common.errors import StorageUnavailable
from common.storage import settings_change
from django.db import DatabaseError
from django.db.models import Max, Min
from django.utils import timezone
from django.views.decorators.cache import never_cache
from model_registry.cost_report_file import ReportRefused
from model_registry.models import ModelApproval, ProviderConnection
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import ProviderReportDay

UNKNOWN = "Connection not found"
NOT_READ = "The report wasn't read"
MAX_TEXT = 60 * 1024
TOO_LARGE = "The file is too large; upload fewer days"
UNAVAILABLE = "Keeplane settings storage is unavailable"


def not_read(reason):
    return Response({"error": NOT_READ, "reason": reason}, status=400)


def covers(first, last):
    return (
        None
        if first is None
        else {"first": first.isoformat(), "last": last.isoformat()}
    )


def listing():
    stored = {
        row["connection_id"]: row
        for row in ProviderReportDay.objects.values("connection_id").annotate(
            first=Min("day"), last=Max("day"), received=Max("received_at")
        )
    }
    items = []
    for record in ProviderConnection.objects.order_by("name"):
        row = stored.get(record.pk)
        items.append(
            {
                "connection": str(record.pk),
                "name": record.name,
                "kind": record.kind,
                "covers": covers(row["first"], row["last"]) if row else None,
                "received_at": row["received"].isoformat() if row else None,
            }
        )
    return {"reports": items}


def save(record, rows, user):
    """Replace this connection's rows for the file's days; returns the answer body."""
    now = timezone.now()
    days = sorted({row.day for row in rows})
    with settings_change():
        ProviderReportDay.objects.filter(connection=record, day__in=days).delete()
        ProviderReportDay.objects.bulk_create(
            ProviderReportDay(
                connection=record,
                day=row.day,
                model=row.model,
                usd=row.usd,
                requests=row.requests,
                input_tokens=row.input_tokens,
                output_tokens=row.output_tokens,
                final=row.final,
                source="upload",
                received_at=now,
            )
            for row in rows
        )
        AUDIT.record_in_transaction(
            "settings",
            user["id"],
            user["username"],
            f"Uploaded a cost report for connection {record.name}; "
            f"days: {days[0].isoformat()} to {days[-1].isoformat()} ({len(days)}); "
            f"rows: {len(rows)}",
        )
        known = set(
            ModelApproval.objects.filter(connection_id=record.pk)
            .exclude(provider_model="")
            .values_list("provider_model", flat=True)
        )
    names = sorted({row.model for row in rows})
    return {
        "days": {
            "first": days[0].isoformat(),
            "last": days[-1].isoformat(),
            "count": len(days),
        },
        "models": names,
        "rows": len(rows),
        "unmatched_models": [name for name in names if name not in known],
    }


@never_cache
@api_view(["GET", "POST"])
def reports(request):
    user, denied = admin(request)
    if denied:
        return denied
    if request.method == "GET":
        try:
            return Response(listing())
        except (DatabaseError, StorageUnavailable):
            return failure(503, UNAVAILABLE)
    denied = action_error(request)
    if denied:
        return denied
    selector, text = request.data.get("connection"), request.data.get("text")
    if not isinstance(selector, str) or not isinstance(text, str):
        return not_read("Send the connection and the text of the file")
    if len(text.encode("utf-8", "replace")) > MAX_TEXT:
        return not_read(TOO_LARGE)
    try:
        record = ProviderConnection.objects.filter(pk=uuid.UUID(selector)).first()
    except ValueError:
        record = None
    except (DatabaseError, StorageUnavailable):
        return failure(503, UNAVAILABLE)
    if record is None:
        return failure(404, UNKNOWN)
    source = cost_sources.get("report-file")
    if source is None:
        return failure(503, "Reading a report file is not available")
    try:
        rows = source.read(text)
    except ReportRefused as error:
        return not_read(error.reason)
    try:
        return Response(save(record, rows, user))
    except (DatabaseError, StorageUnavailable, AuditError):
        return failure(503, UNAVAILABLE)
