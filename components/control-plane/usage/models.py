"""Hourly usage totals per developer and model.

A row holds only counts. It keeps no prompt, answer, project, repository path or
time of a single request (ADR 029).
"""

from django.conf import settings
from django.db import models


class UsageTotal(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    model_id = models.CharField(max_length=256)
    # The start of the UTC hour these counts were reported in.
    hour = models.DateTimeField()
    input_tokens = models.BigIntegerField(default=0)
    # ``input_tokens`` holds all input: new, cache write and cache read (ADR 031).
    cache_write_tokens = models.BigIntegerField(default=0, db_default=0)
    cache_read_tokens = models.BigIntegerField(default=0, db_default=0)
    output_tokens = models.BigIntegerField(default=0)
    requests = models.BigIntegerField(default=0)
    # Requests whose answer reported no token counts; their tokens are not guessed.
    requests_without_usage = models.BigIntegerField(default=0)
    # Requests whose answer's cache kinds could not be told apart; their input
    # is counted as new input (ADR 031).
    requests_without_kinds = models.BigIntegerField(default=0, db_default=0)
    # Requests whose answer had usage but no cache field at all (ADR 034). Null
    # for hours recorded before this was counted: "not recorded", not 0.
    requests_cache_unreported = models.BigIntegerField(null=True, blank=True)
    # Savings counters (ADR 034 section 10). Each is null for hours recorded before
    # it was counted or reported: "not recorded", never 0.
    provider_kind = models.CharField(max_length=32, null=True, blank=True)
    # The mode trimming ran in for the turn ("cache" or "trim", ADR 034 section 4);
    # null when trimming was off or the hour was recorded before this existed.
    trim_mode = models.CharField(max_length=8, null=True, blank=True)
    # Characters of tool output the relay trimmed, counted on each request that
    # carried the trimmed start, and how many results that was.
    trimmed_chars = models.BigIntegerField(null=True, blank=True)
    trimmed_results = models.BigIntegerField(null=True, blank=True)
    recalls = models.BigIntegerField(null=True, blank=True)
    tool_cache_hits = models.BigIntegerField(null=True, blank=True)
    tool_cache_misses = models.BigIntegerField(null=True, blank=True)
    # Stored answers (CI): replays, and the usage those answers first cost.
    stored_answer_hits = models.BigIntegerField(null=True, blank=True)
    saved_input_tokens = models.BigIntegerField(null=True, blank=True)
    saved_output_tokens = models.BigIntegerField(null=True, blank=True)
    # ADR 035 section 9: the provider's own charge for the requests that carried one,
    # and how many did. Null for hours recorded before this existed, or when no answer
    # had a charge: "not recorded", never 0.
    provider_charge_usd = models.DecimalField(
        max_digits=20, decimal_places=8, null=True, blank=True
    )
    provider_charge_requests = models.BigIntegerField(null=True, blank=True)
    # Requests with no usage that were priced at the turn's dearest request (they are
    # also in ``requests_without_usage``).
    requests_estimated = models.BigIntegerField(default=0, db_default=0)
    # Turns that timed out; their requests are counted above like any others
    # (task 013-22).
    timed_out_turns = models.BigIntegerField(default=0, db_default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "model_id", "hour"], name="usage_total_user_model_hour"
            )
        ]
        indexes = [models.Index(fields=["hour"], name="usage_total_hour")]
