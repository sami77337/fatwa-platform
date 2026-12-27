import uuid
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name="ArchiveBatch",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("namespace", models.CharField(max_length=80)),
                ("producer_batch_id", models.CharField(max_length=80)),
                ("raw", models.BinaryField()),
                ("raw_size", models.PositiveIntegerField()),
                ("raw_sha256", models.CharField(max_length=64)),
                ("manifest_sha256", models.CharField(max_length=64)),
                ("preview_schema", models.CharField(max_length=80)),
                ("preview_payload", models.TextField()),
                ("preview_sha256", models.CharField(max_length=64)),
                ("scan_payload", models.TextField()),
                ("scan_sha256", models.CharField(max_length=64)),
                ("record_count", models.PositiveIntegerField()),
                ("provider_id", models.CharField(max_length=128)),
                ("subject_id", models.CharField(max_length=128)),
                ("auth_epoch", models.CharField(max_length=64)),
                ("canonical_payload", models.TextField()),
                ("digest", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("namespace", "producer_batch_id"), name="wa_batch_identity"),
                models.UniqueConstraint(fields=("namespace", "raw_sha256"), name="wa_batch_bytes"),
                models.CheckConstraint(condition=models.Q(("raw_size__gte", 1), ("raw_size__lte", 192000)), name="wa_batch_raw_bound"),
                models.CheckConstraint(condition=models.Q(("record_count__gte", 1), ("record_count__lte", 1000)), name="wa_batch_record_bound"),
            ]},
        ),
        migrations.CreateModel(
            name="ArchiveRecord",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("namespace", models.CharField(max_length=80)),
                ("source_row_id", models.CharField(max_length=80)),
                ("ordinal", models.PositiveIntegerField()),
                ("record_payload", models.TextField()),
                ("record_sha256", models.CharField(max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("batch", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="records", to="written_archive.archivebatch")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("namespace", "source_row_id"), name="wa_record_identity"),
                models.UniqueConstraint(fields=("batch", "ordinal"), name="wa_record_ordinal"),
                models.CheckConstraint(condition=models.Q(("ordinal__gte", 1), ("ordinal__lte", 1000)), name="wa_record_ordinal_bound"),
            ]},
        ),
    ]
