from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("model_registry", "0012_provider_connection"),
    ]

    operations = [
        migrations.AddField(
            model_name="providerconnection",
            name="usage_reading",
            field=models.JSONField(blank=True, default=None, null=True),
        ),
    ]
