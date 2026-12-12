from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("usage", "0005_savings_counters"),
    ]

    operations = [
        # Null on every existing row: trimming had no mode then.
        migrations.AddField(
            model_name="usagetotal",
            name="trim_mode",
            field=models.CharField(max_length=8, null=True, blank=True),
        ),
    ]
