"""Stored answers for CI per data class: not allowed by default."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("data_classes", "0003_prompt_caching"),
    ]

    operations = [
        migrations.AddField(
            model_name="dataclass",
            name="stored_answers_allowed",
            field=models.BooleanField(db_default=False, default=False),
        ),
    ]
