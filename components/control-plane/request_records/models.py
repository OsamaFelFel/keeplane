"""One row for each request a gateway reports, and the ids they are given for.

Both tables stay empty unless request records are on. Who and what a row is for
comes from the id Keeplane gave out, never from the gateway's record. A record
keeps numbers, a provider kind and a status: no prompt, answer, file name or
path. Nothing shows the rows yet: no API, screen, export or log line.
"""

from django.conf import settings
from django.db import models


class IssuedRequestId(models.Model):
    """An id the entry check gave to one allowed request, until it expires."""

    request_id = models.CharField(max_length=32, primary_key=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    project_id = models.CharField(max_length=256)
    # Empty until the entry check is given a task Keeplane itself handed out.
    task = models.CharField(max_length=256, blank=True, default="")
    model_id = models.CharField(max_length=256)
    issued_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    used = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["expires_at"], name="issued_request_id_expiry")]


class RequestRecord(models.Model):
    """The numbers of one request. The primary key allows one record for an id."""

    request_id = models.CharField(max_length=32, primary_key=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    project_id = models.CharField(max_length=256)
    task = models.CharField(max_length=256, blank=True, default="")
    model_id = models.CharField(max_length=256)
    time = models.DateTimeField()
    provider = models.CharField(max_length=32)
    # Each count is null when it was not reported: "not known", never 0.
    input_tokens = models.BigIntegerField(null=True)
    output_tokens = models.BigIntegerField(null=True)
    # Cache counts are part of ``input_tokens``. Reasoning tokens are stored as
    # reported and never added to the output count: providers differ.
    cache_read_tokens = models.BigIntegerField(null=True)
    cache_creation_tokens = models.BigIntegerField(null=True)
    reasoning_tokens = models.BigIntegerField(null=True)
    price_usd = models.DecimalField(max_digits=15, decimal_places=10, null=True)
    status = models.PositiveSmallIntegerField(null=True)

    class Meta:
        indexes = [models.Index(fields=["time"], name="request_record_time")]


class RecordCount(models.Model):
    """How many times each thing happened; no row, id or developer in it."""

    name = models.CharField(max_length=32, primary_key=True)
    count = models.BigIntegerField(default=0)
