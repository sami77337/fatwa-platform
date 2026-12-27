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


class ArchiveReviewEvent(models.Model):
    """Immutable observation, not an approval or replacement record."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(ArchiveRecord, on_delete=models.PROTECT, related_name="review_events")
    namespace = models.CharField(max_length=80)
    producer_batch_id = models.CharField(max_length=80)
    batch_digest = models.CharField(max_length=64)
    record_sha256 = models.CharField(max_length=64)
    provider_id = models.CharField(max_length=128)
    subject_id = models.CharField(max_length=128)
    auth_epoch = models.CharField(max_length=64)
    role = models.CharField(max_length=20)
    kind = models.CharField(max_length=12)
    finding = models.CharField(max_length=20)
    sequence = models.PositiveIntegerField()
    previous_digest = models.CharField(max_length=64, blank=True)
    canonical_payload = models.TextField()
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["record", "sequence"], name="wa_review_sequence"),
            models.CheckConstraint(condition=Q(sequence__gte=1, sequence__lte=8), name="wa_review_bound"),
        ]
