import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="ModelPair",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("name", models.CharField(max_length=63, unique=True)),
                ("executor_model", models.CharField(max_length=256)),
                ("advisor_model", models.CharField(max_length=256)),
                ("advice_limit", models.PositiveSmallIntegerField(default=4)),
                ("created_by", models.CharField(max_length=64)),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="modelpair",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("executor_model", models.F("advisor_model")), _negated=True
                ),
                name="model_pair_two_models",
            ),
        ),
        migrations.AddConstraint(
            model_name="modelpair",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("advice_limit__gte", 1), ("advice_limit__lte", 20)
                ),
                name="model_pair_limit_range",
            ),
        ),
    ]
