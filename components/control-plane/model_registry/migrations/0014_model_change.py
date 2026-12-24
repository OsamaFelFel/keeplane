from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("model_registry", "0013_connection_usage_reading"),
    ]

    operations = [
        migrations.CreateModel(
            name="ModelChange",
            fields=[
                ("model_id", models.CharField(max_length=256, primary_key=True, serialize=False)),
                ("kind", models.CharField(max_length=8)),
                ("changed_at", models.DateTimeField()),
            ],
            options={"db_table": "accounts_modelchange"},
        ),
    ]
