from django.test import TransactionTestCase

from . import recovery_support
from .models import ArchiveBatch, ArchiveRecord, ArchiveReviewEvent


class ArchiveRecoveryAdapterTests(TransactionTestCase):
    def test_populates_and_verifies_actual_private_archive_and_immutable_records(self):
        pins = recovery_support.populate()
        self.assertEqual(ArchiveBatch.objects.count(),1)
        self.assertEqual(ArchiveRecord.objects.count(),2)
        self.assertEqual(ArchiveReviewEvent.objects.count(),1)
        result = recovery_support.verify_restored(pins)
        self.assertTrue(result["archive_exact_bytes_preserved"])
        self.assertTrue(result["review_event_chain_preserved"])
        self.assertTrue(result["positive_reads_after_denial"])
        self.assertEqual(result["denial_checks"], recovery_support.DENIAL_CHECKS)
        self.assertFalse(result["publication_authorized"])
