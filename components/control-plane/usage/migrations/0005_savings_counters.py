from django.db import migrations, models


def nullable(name):
    return migrations.AddField(
        model_name="usagetotal",
        name=name,
        field=models.BigIntegerField(null=True, blank=True),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("usage", "0004_cache_unreported"),
    ]

    operations = [
        # Null on every existing row: these were not counted ("not recorded").
        migrations.AddField(
            model_name="usagetotal",
            name="provider_kind",
            field=models.CharField(max_length=32, null=True, blank=True),
        ),
        *(
            nullable(name)
            for name in (
                "trimmed_chars",
                "trimmed_results",
                "recalls",
                "tool_cache_hits",
                "tool_cache_misses",
                "stored_answer_hits",
                "saved_input_tokens",
                "saved_output_tokens",
            )
        ),
    ]
