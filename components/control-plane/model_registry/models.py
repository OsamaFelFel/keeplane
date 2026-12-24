"""Model Registry database records."""

import uuid

from django.db import models


class ProviderKeyChoice(models.TextChoices):
    NONE = "none", "No key"
    SHARED = "shared", "Shared key"
    PERSONAL = "personal", "Developer's own key"


class ModelOrigin(models.TextChoices):
    """Where a model Keeplane added runs, for cost estimates (ADR 029)."""

    NOT_RECORDED = "", "Not recorded"
    LOCAL = "local", "Local runner"
    CLOUD = "cloud", "Cloud provider"


class CloudProvider(models.TextChoices):
    OPENAI = "openai", "OpenAI"
    ANTHROPIC = "anthropic", "Anthropic"
    # A model on a provider connection of that kind (ADR 035).
    OPENAI_COMPATIBLE = "openai_compatible", "OpenAI-compatible server"


class ConnectionKind(models.TextChoices):
    OPENAI_COMPATIBLE = "openai_compatible", "OpenAI-compatible server"
    OPENAI = "openai", "OpenAI"
    ANTHROPIC = "anthropic", "Anthropic"


class ProviderConnection(models.Model):
    """One address and at most one key that many models share (ADR 035)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=80, unique=True)
    kind = models.CharField(max_length=24, choices=ConnectionKind.choices)
    base_url = models.CharField(max_length=2048)
    # The key's file name under PROVIDER_KEY_DIR, or "" for a keyless connection.
    # The key itself is never stored in the database or returned by any route.
    key_name = models.CharField(max_length=36, default="", blank=True)
    key_fingerprint = models.CharField(max_length=64, default="", blank=True)
    # Off (null) unless an admin turns on reading the key's own usage from the
    # provider: {"path", "usage_field", "limit_field"}; see cost_key_usage.
    usage_reading = models.JSONField(null=True, blank=True, default=None)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kind__in=ConnectionKind.values),
                name="connection_kind_valid",
            ),
        ]


class ModelChange(models.Model):
    """When a model's setup last changed in a way each gateway copy must show.

    Kept apart from the approval, which a removal deletes: the gateway copies
    view tells from it since when a copy has had to show the change.
    """

    ADDED, CHANGED, REMOVED = "added", "changed", "removed"

    model_id = models.CharField(max_length=256, primary_key=True)
    kind = models.CharField(max_length=8)
    changed_at = models.DateTimeField()

    class Meta:
        db_table = "accounts_modelchange"


class ModelApproval(models.Model):
    model_id = models.CharField(max_length=256, primary_key=True)
    key_choice = models.CharField(max_length=16, choices=ProviderKeyChoice.choices)
    approved_classes = models.JSONField(default=list)
    gateway_fingerprint = models.CharField(max_length=128)
    owned_by_keeplane = models.BooleanField(default=False)
    # The context window a local runner reported when Keeplane added the
    # model, in tokens; null when Keeplane was not told. Admins never enter it.
    context_tokens = models.PositiveIntegerField(null=True, blank=True)
    # Recorded when Keeplane adds the model, so usage can be priced (ADR 029):
    # a local runner is never priced, and a cloud model is looked up by its
    # provider and the provider's own model name. Models set up before this
    # was recorded, or registered directly in the gateway, keep "". The
    # database default lets an app copy from before this change still save an
    # approval during an upgrade.
    origin = models.CharField(
        max_length=8,
        choices=ModelOrigin.choices,
        default="",
        db_default="",
        blank=True,
    )
    provider = models.CharField(
        max_length=32,
        choices=CloudProvider.choices,
        default="",
        db_default="",
        blank=True,
    )
    provider_model = models.CharField(
        max_length=256, default="", db_default="", blank=True
    )
    # When the origin was recorded; usage before then is never priced, so a
    # name reused after removal can't price a local model's tokens.
    origin_recorded_at = models.DateTimeField(null=True, blank=True)
    # True when no developer's usage held this model name yet in the UTC hour
    # the origin was recorded, so that hour holds only this model's tokens and
    # is priced too. Otherwise pricing starts with the next whole hour.
    origin_hour_priced = models.BooleanField(default=False, db_default=False)
    # The connection a model was added on (ADR 035); its address and key come
    # from there. A connection is never removed while a model uses it.
    connection = models.ForeignKey(
        ProviderConnection,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="models",
    )
    # The model's own dated rates, in US dollars per million tokens. Input and
    # output are set together; the cache rates are optional.
    rate_input = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True
    )
    rate_output = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True
    )
    rate_cache_read = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True
    )
    rate_cache_write = models.DecimalField(
        max_digits=10, decimal_places=4, null=True, blank=True
    )
    rate_date = models.DateField(null=True, blank=True)
    rate_source = models.CharField(
        max_length=200, default="", db_default="", blank=True
    )

    class Meta:
        db_table = "accounts_modelapproval"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(key_choice__in=ProviderKeyChoice.values),
                name="model_key_choice_valid",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(
                        origin="",
                        provider="",
                        provider_model="",
                        origin_recorded_at__isnull=True,
                    )
                    | models.Q(
                        origin="local",
                        provider="",
                        provider_model="",
                        origin_recorded_at__isnull=False,
                    )
                    | (
                        models.Q(
                            origin="cloud",
                            provider__in=["openai", "anthropic"],
                            connection__isnull=True,
                            origin_recorded_at__isnull=False,
                        )
                        & ~models.Q(provider_model="")
                    )
                    # A model on a connection (ADR 035): cloud with the
                    # connection's key, or local when the connection has none.
                    | (
                        models.Q(
                            origin="cloud",
                            key_choice="shared",
                            provider__in=CloudProvider.values,
                            connection__isnull=False,
                            origin_recorded_at__isnull=False,
                        )
                        & ~models.Q(provider_model="")
                    )
                    | (
                        models.Q(
                            origin="local",
                            key_choice="none",
                            provider__in=CloudProvider.values,
                            connection__isnull=False,
                            origin_recorded_at__isnull=False,
                        )
                        & ~models.Q(provider_model="")
                    )
                ),
                name="model_origin_complete",
            ),
        ]


class DeveloperProviderKey(models.Model):
    owner = models.ForeignKey("accounts.User", on_delete=models.PROTECT)
    model_id = models.CharField(max_length=256)
    key_name = models.CharField(max_length=36, default="", blank=True)
    pending_key_name = models.CharField(max_length=36, default="", blank=True)
    validation_fingerprint = models.CharField(max_length=64, default="", blank=True)
    refused = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("owner", "model_id"), name="developer_key_owner_model_unique"
            )
        ]


class PendingProviderKeyDeletion(models.Model):
    directory = models.TextField()
    key_name = models.CharField(max_length=36)


class ComplexityLevel(models.TextChoices):
    SIMPLE = "simple", "Simple"
    STANDARD = "standard", "Standard"
    COMPLEX = "complex", "Complex"


class ComplexityLevelChoice(models.Model):
    """An admin's pick for one complexity level; absent means Keeplane picks."""

    level = models.CharField(
        max_length=16, primary_key=True, choices=ComplexityLevel.choices
    )
    model_id = models.CharField(max_length=256)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(level__in=ComplexityLevel.values),
                name="complexity_level_valid",
            )
        ]


class Persona(models.TextChoices):
    """The predefined personas an agent starts from (D24)."""

    ARCHITECT = "architect", "Architect"
    DEVELOPER = "developer", "Developer"
    FRONTEND = "frontend", "Frontend"


class PersonaRule(models.Model):
    """An admin's rule sending one persona's work to one model (Spec 004 ST15)."""

    persona = models.CharField(max_length=16, primary_key=True, choices=Persona.choices)
    model_id = models.CharField(max_length=256)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(persona__in=Persona.values),
                name="persona_rule_persona_valid",
            )
        ]


class GatewayGuardStatus(models.Model):
    """One managed gateway copy's confirmed guard declaration (ADR 027).

    In Kubernetes the app cannot read a copy's Pod-local guard files, so each
    copy's model enroller records here what it confirmed by readback. The copy
    name is its StatefulSet Pod name. Only that copy's enroller may write its
    row (PostgreSQL row-level security, set up by
    ``manage.py configure_guard_status_access``); the app only reads it.
    ``declaration`` is null, and ``confirmed`` false, while nothing is
    confirmed on that copy.
    """

    copy_name = models.CharField(max_length=63, primary_key=True)
    confirmed = models.BooleanField(default=False)
    declaration = models.JSONField(null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(
                        confirmed=True,
                        declaration__isnull=False,
                        confirmed_at__isnull=False,
                    )
                    | models.Q(
                        confirmed=False,
                        declaration__isnull=True,
                        confirmed_at__isnull=True,
                    )
                ),
                name="guard_status_confirmed_complete",
            )
        ]
