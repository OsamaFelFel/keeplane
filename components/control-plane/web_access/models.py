"""Approved web destinations and the log of requests to them (ADR 036).

The log keeps no page content: only the address as asked, the outcome, the status
code and the number of bytes read.
"""

from django.db import models
from django.db.models import Q

REASONS = (
    "not_approved",
    "internal_address",
    "data_class",
    "not_https",
    "too_large",
    "timeout",
    "not_text",
    "error",
)


class ApprovedDestination(models.Model):
    # Lower-case, IDNA (ASCII) host. With ``wildcard`` it is the part after ``*.``.
    host = models.CharField(max_length=253)
    wildcard = models.BooleanField(default=False)
    # Normalised path prefix that starts with "/", or "" for the whole host.
    path_prefix = models.CharField(max_length=200, blank=True, default="")
    # The host may resolve to a private address. Only for an exact host.
    internal = models.BooleanField(default=False)
    created_by = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "web_access_destination"
        ordering = ["host", "wildcard", "path_prefix"]
        constraints = [
            models.UniqueConstraint(
                fields=["host", "wildcard", "path_prefix"], name="web_destination_once"
            ),
            models.CheckConstraint(
                condition=Q(internal=False) | Q(wildcard=False),
                name="web_internal_exact_host",
            ),
        ]

    def label(self):
        """The entry as an admin writes it, for example ``*.python.org/3/``."""
        return ("*." if self.wildcard else "") + self.host + (self.path_prefix or "")


class WebRequest(models.Model):
    at = models.DateTimeField(auto_now_add=True, db_index=True)
    user_id = models.CharField(max_length=64)
    username = models.CharField(max_length=150, blank=True, default="")
    project_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    turn_id = models.CharField(max_length=64, blank=True, default="")
    url = models.CharField(max_length=2048)
    allowed = models.BooleanField()
    reason = models.CharField(
        max_length=24, blank=True, default="", choices=[(r, r) for r in REASONS]
    )
    status = models.PositiveSmallIntegerField(null=True, blank=True)
    bytes = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "web_access_request"
        ordering = ["-at", "-id"]


class WebTurn(models.Model):
    """The server's own record of one coding turn that may open pages.

    Made when the CLI starts a turn, with the developer's sign-in; the project is
    checked then. A request names the turn only by its ``turn_id``, and the project
    is read from here, never from the request.
    """

    turn_id = models.CharField(max_length=32, primary_key=True)
    user_id = models.CharField(max_length=64, db_index=True)
    project_id = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "web_access_turn"
