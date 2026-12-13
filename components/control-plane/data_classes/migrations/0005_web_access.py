"""Web access per data class: allowed by default."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("data_classes", "0004_stored_answers_allowed"),
    ]

    operations = [
        migrations.AddField(
            model_name="dataclass",
            name="web_access",
            field=models.BooleanField(db_default=True, default=True),
        ),
    ]
