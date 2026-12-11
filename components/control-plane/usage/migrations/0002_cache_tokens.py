from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("usage", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="usagetotal",
            name="cache_write_tokens",
            field=models.BigIntegerField(default=0, db_default=0),
        ),
        migrations.AddField(
            model_name="usagetotal",
            name="cache_read_tokens",
            field=models.BigIntegerField(default=0, db_default=0),
        ),
        migrations.AddField(
            model_name="usagetotal",
            name="requests_without_kinds",
            field=models.BigIntegerField(default=0, db_default=0),
        ),
    ]
