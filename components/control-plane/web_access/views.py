"""Web access routes (ADR 036): the runtime's and the admin's.

The runtime routes take the developer's bearer sign-in. ``web/open`` takes the page
address and nothing else from the caller: the project comes from the server's own
record of the turn, named by the ``X-Keeplane-Turn`` header the CLI's relay adds.
"""

import re
import uuid
from datetime import datetime, timezone

from accounts.authentication import RuntimeSessionAuthentication, runtime_bearer_only
from common.api import AUDIT, action_error, admin, failure, settings_result
from common.errors import StorageUnavailable
from django.db import DatabaseError, IntegrityError, transaction
from django.utils.dateparse import parse_date, parse_datetime
from django.views.decorators.cache import never_cache
from rest_framework.decorators import (
    api_view,
    authentication_classes,
    permission_classes,
)
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import service
from .models import ApprovedDestination, WebRequest
from .addresses import clean_host, clean_prefix

TURN_HEADER = "X-Keeplane-Turn"
MAX_ENTRIES = 200
PREFIX_CHARACTERS = re.compile(r"[A-Za-z0-9/._~%-]*\Z")
STORAGE = (DatabaseError, StorageUnavailable)


def unavailable():
    return Response({"error": "Web access is unavailable"}, status=503)


def project_of(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def runtime(methods):
    def wrap(view):
        view = permission_classes([IsAuthenticated])(view)
        view = authentication_classes([RuntimeSessionAuthentication])(view)
        view = api_view(methods)(view)
        return never_cache(runtime_bearer_only(view))

    return wrap


@runtime(["GET"])
def web_status(request):
    """Whether web access is on for a turn's project, and the destinations it may use."""
    if request.body or set(request.query_params) - {"project_id"}:
        return Response({"error": "Send one project"}, status=400)
    try:
        turn = request.headers.get(TURN_HEADER)
        if turn:
            record = service.turn_of(request.user, turn)
            project_id = record.project_id if record else None
        else:
            project_id = project_of(request.query_params.get("project_id"))
        current = service.status(request.user, project_id) if project_id else None
    except STORAGE:
        return unavailable()
    if current is None:
        return Response({"error": "This project is unavailable"}, status=403)
    return Response(current)


@runtime(["POST"])
def web_turn(request):
    """Record a turn that may open pages. Only the project is taken from the caller."""
    body = request.data
    project_id = project_of(body.get("project_id")) if isinstance(body, dict) else None
    if project_id is None or set(body) != {"project_id"}:
        return Response({"error": "Send one project"}, status=400)
    try:
        current = service.status(request.user, project_id)
        if current is None:
            return Response({"error": "This project is unavailable"}, status=403)
        turn_id = service.start_turn(request.user, project_id) if current["on"] else None
    except STORAGE:
        return unavailable()
    return Response({"on": turn_id is not None, "turn_id": turn_id,
                     "destinations": current["destinations"] if turn_id else []})


@runtime(["POST"])
def web_open(request):
    body = request.data
    if not isinstance(body, dict) or set(body) != {"url"} or not isinstance(body["url"], str):
        return Response({"error": "Send one address"}, status=400)
    try:
        answer = service.open_page(request.user, request.headers.get(TURN_HEADER), body["url"])
    except LookupError:
        return Response({"error": "This turn is not known"}, status=403)
    except STORAGE:
        # The log row is written after the fetch and before the answer is returned: a
        # failure to write it means no page is returned.
        return unavailable()
    return Response(answer)


def shown(entry):
    return {
        "id": entry.pk,
        "host": entry.host,
        "wildcard": entry.wildcard,
        "path_prefix": entry.path_prefix,
        "internal": entry.internal,
        "label": entry.label(),
        "created_by": entry.created_by,
        "created_at": entry.created_at.isoformat(),
    }


def make_entry(data):
    """``(host, wildcard, prefix, internal)`` from an admin's request, or an error message."""
    if set(data) - {"host", "path_prefix", "internal"}:
        return "Send host, path_prefix and internal only"
    raw = data.get("host")
    if not isinstance(raw, str):
        return "Enter a host, such as docs.python.org or *.python.org"
    raw = raw.strip()
    wildcard = raw.startswith("*.")
    host = clean_host(raw[2:] if wildcard else raw)
    if host is None or "." not in host:
        return "Enter a host name, such as docs.python.org or *.python.org"
    given = data.get("path_prefix") or ""
    prefix = clean_prefix(given) if isinstance(given, str) and PREFIX_CHARACTERS.match(given) else None
    if prefix is None or not PREFIX_CHARACTERS.match(prefix):
        return "Enter a path that starts with /, using letters, digits and / . _ - ~ only"
    internal = data.get("internal", False)
    if type(internal) is not bool:
        return "Choose whether the host is internal"
    if internal and wildcard:
        return "Only an exact host can be marked internal"
    return host, wildcard, prefix, internal


@api_view(["GET", "POST"])
def destinations(request):
    user, denied = admin(request)
    if denied:
        return denied
    if request.method == "GET":
        return settings_result(
            lambda: Response({"destinations": [shown(e) for e in ApprovedDestination.objects.all()]})
        )
    denied = action_error(request)
    if denied:
        return denied
    made = make_entry(request.data)
    if isinstance(made, str):
        return failure(400, made)
    host, wildcard, prefix, internal = made

    def add():
        try:
            with transaction.atomic():
                if ApprovedDestination.objects.count() >= MAX_ENTRIES:
                    return failure(409, "The list is full; remove an entry first")
                entry = ApprovedDestination.objects.create(
                    host=host, wildcard=wildcard, path_prefix=prefix, internal=internal,
                    created_by=user["username"])
                AUDIT.record_in_transaction(
                    "settings", user["id"], user["username"],
                    "Approved web destination %s%s" % (
                        entry.label(), " (internal)" if internal else ""))
        except IntegrityError:
            return failure(409, "This destination is already approved")
        return Response(shown(entry), status=201)

    return settings_result(add)


@api_view(["DELETE"])
def destination_detail(request, entry_id):
    user, denied = admin(request)
    if denied:
        return denied
    denied = action_error(request)
    if denied:
        return denied

    def remove():
        with transaction.atomic():
            entry = ApprovedDestination.objects.filter(pk=entry_id).first()
            if entry is None:
                return failure(404, "Destination not found")
            label = entry.label()
            entry.delete()
            AUDIT.record_in_transaction(
                "settings", user["id"], user["username"],
                "Removed web destination " + label)
        return Response({"removed": True})

    return settings_result(remove)


def moment(value, end=False):
    """A date (the whole day, UTC) or a date and time; None when it is neither."""
    try:
        day = parse_date(value) if len(value) == 10 else None
        parsed = None if day else parse_datetime(value)
    except ValueError:
        return None
    if day is not None:
        parsed = datetime(day.year, day.month, day.day)
        if end:
            parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


@api_view(["GET"])
def requests_log(request):
    user, denied = admin(request)
    if denied:
        return denied
    query = request.query_params
    if set(query) - {"since", "until", "project", "user", "page", "page_size"}:
        return failure(400, "Filter by since, until, project or user")
    rows = WebRequest.objects.all()
    for name, field, end in (("since", "at__gte", False), ("until", "at__lte", True)):
        if query.get(name):
            when = moment(query[name], end)
            if when is None:
                return failure(400, "Give %s as a date or a date and time" % name)
            rows = rows.filter(**{field: when})
    if query.get("project"):
        rows = rows.filter(project_id=query["project"][:64])
    if query.get("user"):
        who = query["user"][:150]
        rows = rows.filter(user_id=who) | rows.filter(username=who)
    try:
        size = min(max(int(query.get("page_size", 25)), 1), 100)
        page = max(int(query.get("page", 1)), 1)
    except ValueError:
        return failure(400, "Give page and page_size as numbers")

    def show():
        count = rows.count()
        chosen = rows.order_by("-at", "-id")[(page - 1) * size : page * size]
        return Response({
            "count": count, "page": page, "page_size": size,
            "results": [
                {"id": r.pk, "at": r.at.isoformat(), "user_id": r.user_id,
                 "username": r.username, "project_id": r.project_id, "turn_id": r.turn_id,
                 "url": r.url, "allowed": r.allowed, "reason": r.reason,
                 "status": r.status, "bytes": r.bytes}
                for r in chosen
            ],
        })

    return settings_result(show)
