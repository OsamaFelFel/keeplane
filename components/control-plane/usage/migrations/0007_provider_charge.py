from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("usage", "0006_trim_mode"),
    ]

    operations = [
        # Null on every existing row: no provider charge was recorded then.
        migrations.AddField(
            model_name="usagetotal",
            name="provider_charge_usd",
            field=models.DecimalField(
                max_digits=20, decimal_places=8, null=True, blank=True
            ),
        ),
        migrations.AddField(
            model_name="usagetotal",
            name="provider_charge_requests",
            field=models.BigIntegerField(null=True, blank=True),
        ),
        migrations.AddField(
            model_name="usagetotal",
            name="requests_estimated",
            field=models.BigIntegerField(default=0, db_default=0),
        ),
    ]
