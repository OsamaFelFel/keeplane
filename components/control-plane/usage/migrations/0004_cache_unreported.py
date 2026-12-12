from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("usage", "0003_timed_out_turns"),
    ]

    operations = [
        # Null on every existing row: before this, a request whose answer had no
        # cache field was counted as a reported zero, so nothing can be said
        # about it ("not recorded").
        migrations.AddField(
            model_name="usagetotal",
            name="requests_cache_unreported",
            field=models.BigIntegerField(null=True, blank=True),
        ),
    ]
