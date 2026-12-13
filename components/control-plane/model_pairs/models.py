"""A pair of models: one executes the task, the other advises it (ADR 035 section 5)."""

from django.db import models
from django.utils import timezone

MIN_LIMIT, MAX_LIMIT, DEFAULT_LIMIT = 1, 20, 4


class ModelPair(models.Model):
    # The models are named by their Keeplane model ids; a pair is read against the
    # approvals as they are now, so a model that was removed simply leaves its pair
    # unusable (see ``service``).
    name = models.CharField(max_length=63, unique=True)
    executor_model = models.CharField(max_length=256)
    advisor_model = models.CharField(max_length=256)
    advice_limit = models.PositiveSmallIntegerField(default=DEFAULT_LIMIT)
    created_by = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(executor_model=models.F("advisor_model")),
                name="model_pair_two_models",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    advice_limit__gte=MIN_LIMIT, advice_limit__lte=MAX_LIMIT
                ),
                name="model_pair_limit_range",
            ),
        ]
