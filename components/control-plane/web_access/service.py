"""Opening a page for a coding turn: every check, the log, and what the model is told.

ADR 036 sections 1 to 4. The order is fixed: the address is read, the list must not be
empty, the project's data class must allow web access, an installed access layer may
narrow the list, then the host is resolved and checked, then the page is fetched. A
row is written to the log for every request before the answer is returned. Nothing
from the page is logged.
"""

import secrets
import time
from datetime import timedelta

from common import access_layers
from common.api import DATA_CLASSES
from django.utils import timezone
from projects.access import organization_project_access

from common.outbound import fetch

from . import text
from .models import ApprovedDestination, WebRequest, WebTurn
from .addresses import Refused, matching, parse

KIND = "web_destinations"
TURN_LIFETIME = timedelta(hours=12)
RETENTION = timedelta(days=90)
MAX_TURNS = 50  # turns kept per developer (ADR 036 section 1)
LISTED = 600  # characters of the destinations shown to the model


def approved(project_id, user_id):
    """``(entries, why_not)``: the destinations a project may use, and why there are none."""
    entries = list(ApprovedDestination.objects.all())
    if not entries:
        return [], "not_approved"
    if not DATA_CLASSES.web_access_allowed(project_id):
        return [], "data_class"
    labels = [entry.label() for entry in entries]
    left, _ = access_layers.restrict(
        {"project_id": project_id, "user_id": user_id}, KIND, labels
    )
    keep = set(left)
    return [entry for entry in entries if entry.label() in keep], "not_approved"


def listing(entries):
    """The destinations as one short line for a tool description or a refusal."""
    shown = ", ".join(entry.label() for entry in entries)
    return shown if len(shown) <= LISTED else shown[:LISTED].rsplit(",", 1)[0] + ", ..."


def status(user, project_id):
    """``{"on": bool, "destinations": [...]}`` for a project, or None when it is unavailable."""
    if not organization_project_access(str(user.pk), project_id):
        return None
    entries, _ = approved(project_id, str(user.pk))
    return {"on": bool(entries), "destinations": [entry.label() for entry in entries]}


def start_turn(user, project_id):
    """Record a turn that may open pages and return its ID, or None when web access is off."""
    current = status(user, project_id)
    if current is None or not current["on"]:
        return None
    now = timezone.now()
    delete_old(now)
    turn_id = secrets.token_hex(16)
    WebTurn.objects.create(turn_id=turn_id, user_id=str(user.pk), project_id=project_id)
    # Only the newest MAX_TURNS of a developer's turns are kept.
    older = WebTurn.objects.filter(user_id=str(user.pk)).order_by("-created_at", "-turn_id")
    stale = list(older.values_list("pk", flat=True)[MAX_TURNS:])
    if stale:
        WebTurn.objects.filter(pk__in=stale).delete()
    return turn_id


def turn_of(user, turn_id):
    if not isinstance(turn_id, str) or len(turn_id) != 32:
        return None
    return WebTurn.objects.filter(
        turn_id=turn_id,
        user_id=str(user.pk),
        created_at__gte=timezone.now() - TURN_LIFETIME,
    ).first()


def clean_url(url):
    """The address as asked, safe to store: control characters and lone surrogates replaced, cut."""
    if not isinstance(url, str):
        return ""
    text = "".join(
        "?" if ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF else c for c in url
    )
    return text[:2048]


def record(user, project_id, turn_id, url, allowed, reason="", status=None, size=0):
    url = clean_url(url)
    WebRequest.objects.create(
        user_id=str(user.pk),
        username=(getattr(user, "username", "") or "")[:150],
        project_id=project_id or "",
        turn_id=turn_id or "",
        url=url,
        allowed=allowed,
        reason=reason,
        status=status,
        bytes=size,
    )


def refused(message, entries, reason):
    note = message
    if reason in ("not_approved", "not_https") and entries:
        note += " You may open pages on: " + listing(entries) + "."
    elif reason == "not_approved":
        note += " Web access is not available."
    return {"allowed": False, "reason": reason, "text": note}


def connect(host, addresses, request_target, started):
    """Fetch from the first checked address that can be reached."""
    for address in addresses:
        try:
            return fetch.get(host, address, request_target, started=started)
        except fetch.Unreachable:
            continue
    raise Refused("error", "The page could not be opened.")


def open_page(user, turn_id, url):
    """The answer for one request: ``{"allowed", "reason", "text", "status"}``.

    The project comes from the server's own record of the turn. Raises
    ``LookupError`` when the turn is not known (nothing is fetched, and the request is
    logged without a project)."""
    turn = turn_of(user, turn_id)
    if turn is None:
        record(user, "", "", url, False, "error")
        raise LookupError("unknown turn")
    project_id = turn.project_id
    started = time.monotonic()
    entries = []
    try:
        if not organization_project_access(str(user.pk), project_id):
            raise Refused("not_approved", "The destination is not approved.")
        target = parse(url)
        entries, why = approved(project_id, str(user.pk))
        if not entries:
            if why == "data_class":
                raise Refused("data_class", "Web access is not allowed for this project.")
            raise Refused("not_approved", "The destination is not approved.")
        found = matching(entries, target)
        if not found:
            raise Refused("not_approved", "The destination is not approved.")
        internal = any(entry.internal and not entry.wildcard for entry in found)
        addresses = fetch.lookup(target.host, started)
        if not addresses:
            raise Refused("error", "The address could not be looked up.")
        if any(fetch.refusal(address, internal) for address in addresses):
            raise Refused("internal_address", "The destination is an internal address.")
        page = connect(target.host, addresses, target.request_target, started)
    except Refused as error:
        record(user, project_id, turn_id, url, False, error.reason)
        return refused(error.message, entries, error.reason)
    except Exception:  # noqa: BLE001 - the log gets the outcome, never the error's text
        record(user, project_id, turn_id, url, False, "error")
        return refused("The page could not be opened.", entries, "error")
    record(user, project_id, turn_id, url, True, "", page.status, page.bytes)
    if page.text is not None:
        body = page.text
    elif 300 <= page.status < 400:
        where = text.neutralise((page.location or "")[:500])
        body = (
            "The page answered with status %d and asked for %s. The redirect was not "
            "followed. If that address is on an approved destination, you can open it "
            "as a new request." % (page.status, where or "another address")
        )
    else:
        body = "The page answered with status %d. No content is shown." % page.status
    return {
        "allowed": True,
        "reason": "",
        "status": page.status,
        "text": text.wrap(target.text, body),
    }


def delete_old(now=None):
    """Delete log rows older than 90 days and turn records past their lifetime."""
    now = now or timezone.now()
    WebTurn.objects.filter(created_at__lt=now - TURN_LIFETIME).delete()
    return WebRequest.objects.filter(at__lt=now - RETENTION).delete()[0]
