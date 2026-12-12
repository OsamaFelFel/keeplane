from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("usage", "0002_cache_tokens"),
    ]

    operations = [
        migrations.AddField(
            model_name="usagetotal",
            name="timed_out_turns",
            field=models.BigIntegerField(default=0, db_default=0),
        ),
    ]
