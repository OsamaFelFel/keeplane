"""Data Classes database records."""

from django.db import models


class Settings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    classes_enabled = models.BooleanField(default=False)
    # Spec 005 ST20: off by default; the class is kept while detection is off.
    # The database default keeps writers from before this column working.
    detection_enabled = models.BooleanField(default=False, db_default=False)
    detection_class = models.ForeignKey(
        "DataClass",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        db_table = "accounts_settings"
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="settings_singleton")
        ]


class DataClass(models.Model):
    # Starter IDs are human-readable; added classes retain the existing hex ID contract.
    id = models.CharField(max_length=64, primary_key=True)
    name = models.CharField(max_length=80, unique=True)
    position = models.PositiveIntegerField()
    # D108 (11 December 2026): provider prompt caching is on unless the class
    # turns it off. The database default keeps older writers working.
    prompt_caching = models.BooleanField(default=True, db_default=True)
    # ADR 034 section 6: a ceiling for stored answers in CI. Off unless the
    # class allows them; a project with no class is not held back by it.
    stored_answers_allowed = models.BooleanField(default=False, db_default=False)
    # ADR 036 section 3: a project of this class may open pages on the approved
    # web destinations unless the class forbids it.
    web_access = models.BooleanField(default=True, db_default=True)

    class Meta:
        db_table = "accounts_dataclass"


class ProjectClass(models.Model):
    project_id = models.CharField(max_length=64, primary_key=True)
    data_class = models.ForeignKey(DataClass, on_delete=models.PROTECT)

    class Meta:
        db_table = "accounts_projectclass"
