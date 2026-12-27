from django.test import TransactionTestCase

from . import recovery_support
from .models import EventLedgerEntry


class RegisteredEventLedgerRecoveryTests(TransactionTestCase):
    def test_populate_and_fresh_current_restore_reader(self):
        pins = recovery_support.populate()
        self.assertEqual(EventLedgerEntry.objects.count(), 4)
        actual = recovery_support.verify_restored(pins)
        self.assertTrue(actual["exact_event_history_preserved"])
        self.assertTrue(actual["positive_reads_after_denial"])
        self.assertTrue(actual["receipt_is_not_downstream_work"])
        self.assertEqual(actual["denial_checks"], recovery_support.DENIAL_CHECKS)
