"""Provider prompt caching per data class: on by default."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("data_classes", "0002_personal_data_detection"),
    ]

    operations = [
        migrations.AddField(
            model_name="dataclass",
            name="prompt_caching",
            field=models.BooleanField(db_default=True, default=True),
        ),
    ]
