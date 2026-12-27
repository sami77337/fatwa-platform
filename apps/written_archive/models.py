"""Write-once case-independent archives; no live source-right or scholarly decision."""
import uuid

from django.db import models
from django.db.models import Q


class ArchiveBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    namespace = models.CharField(max_length=80)
    producer_batch_id = models.CharField(max_length=80)
    raw = models.BinaryField()
    raw_size = models.PositiveIntegerField()
    raw_sha256 = models.CharField(max_length=64)
    manifest_sha256 = models.CharField(max_length=64)
    preview_schema = models.CharField(max_length=80)
    preview_payload = models.TextField()
    preview_sha256 = models.CharField(max_length=64)
    scan_payload = models.TextField()
    scan_sha256 = models.CharField(max_length=64)
    record_count = models.PositiveIntegerField()
    provider_id = models.CharField(max_length=128)
    subject_id = models.CharField(max_length=128)
    auth_epoch = models.CharField(max_length=64)
    canonical_payload = models.TextField()
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["namespace", "producer_batch_id"], name="wa_batch_identity"),
            models.UniqueConstraint(fields=["namespace", "raw_sha256"], name="wa_batch_bytes"),
            models.CheckConstraint(condition=Q(raw_size__gte=1, raw_size__lte=192000), name="wa_batch_raw_bound"),
            models.CheckConstraint(condition=Q(record_count__gte=1, record_count__lte=1000), name="wa_batch_record_bound"),
        ]


class ArchiveRecord(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch = models.ForeignKey(ArchiveBatch, related_name="records", on_delete=models.PROTECT)
    namespace = models.CharField(max_length=80)
    source_row_id = models.CharField(max_length=80)
    ordinal = models.PositiveIntegerField()
    record_payload = models.TextField()
    record_sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["namespace", "source_row_id"], name="wa_record_identity"),
            models.UniqueConstraint(fields=["batch", "ordinal"], name="wa_record_ordinal"),
            models.CheckConstraint(condition=Q(ordinal__gte=1, ordinal__lte=1000), name="wa_record_ordinal_bound"),
        ]
