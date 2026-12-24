"""Remove model pairs. The app is kept only so that this migration can run.

Model pairs were removed before any release; an install that ran an unreleased build
loses the pairs it stored. Reversing this migration restores an empty table, not the data.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("model_pairs", "0001_initial")]

    operations = [migrations.DeleteModel(name="ModelPair")]
