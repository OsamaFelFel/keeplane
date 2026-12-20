import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("usage", "0007_provider_charge"),
    ]

    operations = [
        migrations.CreateModel(
            name="SeenReport",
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
                ("report_id", models.UUIDField()),
                ("seen_at", models.DateTimeField()),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "indexes": [
                    models.Index(fields=["seen_at"], name="usage_seen_report_at")
                ],
                "constraints": [
                    models.UniqueConstraint(
                        fields=("user", "report_id"), name="usage_seen_report_user_id"
                    )
                ],
            },
        ),
    ]
