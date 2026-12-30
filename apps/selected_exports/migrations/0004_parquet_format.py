from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("selected_exports", "0003_xlsx_format")]

    operations = [
        migrations.RemoveConstraint(model_name="exportjob", name="selected_export_format"),
        migrations.AlterField(model_name="exportjob", name="format",
                              field=models.CharField(max_length=7)),
        migrations.AddConstraint(
            model_name="exportjob",
            constraint=models.CheckConstraint(
                condition=models.Q(format__in=["JSON", "CSV", "JSONL", "XLSX", "PARQUET"]),
                name="selected_export_format",
            ),
        ),
    ]
