from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("selected_exports", "0002_integrity")]

    operations = [
        migrations.RemoveConstraint(model_name="exportjob", name="selected_export_format"),
        migrations.AddConstraint(
            model_name="exportjob",
            constraint=models.CheckConstraint(
                condition=models.Q(format__in=["JSON", "CSV", "JSONL", "XLSX"]),
                name="selected_export_format",
            ),
        ),
    ]
