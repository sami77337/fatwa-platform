"""Append-only synthetic event metadata; not delivery or publication authority."""
from django.db import models
from django.db.models import Q


class EventLedgerEntry(models.Model):
    owner = models.CharField(max_length=90)
    stream = models.CharField(max_length=90)
    sequence = models.PositiveSmallIntegerField()
    action = models.CharField(max_length=12)
    event_id = models.CharField(max_length=64)
    state = models.CharField(max_length=20)
    previous_digest = models.CharField(max_length=64, blank=True)
    payload = models.TextField()
    payload_sha256 = models.CharField(max_length=64)
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("stream", "sequence"), name="re_ledger_sequence"),
            models.UniqueConstraint(fields=("stream", "event_id", "action"),
                                    name="re_ledger_event_action"),
            models.CheckConstraint(condition=Q(sequence__gte=1, sequence__lte=64),
                                   name="re_ledger_bound"),
        ]
