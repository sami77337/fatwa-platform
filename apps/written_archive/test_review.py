"""Current independent review authority, exact-bound append, no scholarly effects."""
from dataclasses import replace
from datetime import timedelta
import uuid
from unittest.mock import patch

from django.db import IntegrityError, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.casework import services as cases
from apps.written_archive import contract, review, services
from apps.written_archive.authority import ArchiveReviewAuthority
from apps.written_archive.models import ArchiveBatch, ArchiveRecord, ArchiveReviewEvent
from apps.written_archive.test_support import A, B, configured, example
from apps.written_archive.tests import DOMAIN_MODELS


class ReviewAuthority(ArchiveReviewAuthority):
    def __init__(self):
        self.until = timezone.now() + timedelta(minutes=20)
        self.denied = set()
        self.calls = []
        self.hook = None

    def projection_epoch(self):
        return repr((self.until, sorted(self.denied)))

    def authorize(self, **kwargs):
        self.calls.append(kwargs)
        if self.hook:
            self.hook(kwargs)
        if kwargs["action"] not in self.denied and kwargs["subject_id"] in {"admin", "operator"}:
            return self.until
        return None


class ArchiveReviewTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.common, self.store_authority, self.scanner = self.enterContext(configured())
        self.authority = ReviewAuthority()
        self.enterContext(override_settings(FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED=True,
                                           FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY=self.authority))
        _, _, raw = example()
        self.batch = services.stage(**self.common, namespace=A, raw=raw)
        self.row = ArchiveRecord.objects.get(batch_id=self.batch["id"], source_row_id="000001")
        self.exact = {
            **self.common, "subject_id": "operator", "namespace": A,
            "producer_batch_id": self.batch["producer_batch_id"], "source_row_id": self.row.source_row_id,
            "receipt_digest": self.batch["receipt_digest"], "record_sha256": self.row.record_sha256,
        }

    def append(self, **changes):
        return review.append_review(**{**self.exact, "previous_digest": "",
                                      "kind": "TECHNICAL", "finding": "ISSUE_NOTED", **changes})

    def history(self, **changes):
        return review.read_history(**{**self.exact, **changes})

    def test_exact_current_append_and_history_no_domain_effects(self):
        before = [m.objects.count() for m in DOMAIN_MODELS]
        self.assertEqual(self.history()["events"], [])
        one = self.append()
        two = self.append(previous_digest=one["digest"], kind="EDITORIAL",
                          finding="NO_ISSUE_NOTED")
        self.assertEqual(self.history()["events"], [one, two])
        self.assertEqual(two["sequence"], 2)
        append_grants = [call for call in self.authority.calls if call["action"] == "APPEND_REVIEW"]
        self.assertTrue(append_grants)
        self.assertEqual(append_grants[0]["resource"]["batch_id"], self.batch["id"])
        self.assertEqual(append_grants[0]["resource"]["record_id"], str(self.row.pk))
        self.assertEqual(append_grants[0]["resource"]["record_sha256"], self.row.record_sha256)
        self.assertEqual(two["previous_digest"], one["digest"])
        self.assertEqual(two["status"], "REVIEW_REQUIRED")
        for claim in ("source_rights_verified", "scientific_approval", "publication_authorized"):
            self.assertIs(two[claim], False)
        self.assertEqual([m.objects.count() for m in DOMAIN_MODELS], before)
        self.assertEqual(services.read_record(**self.common, namespace=A, source_row_id="000001")
                         ["status"], "REVIEW_REQUIRED")
        self.assertEqual(ArchiveBatch.objects.count(), 1)
        self.assertEqual(ArchiveRecord.objects.count(), 2)

    def test_wrong_pins_scope_self_review_and_replay_denied(self):
        for changes in ({"namespace": B}, {"producer_batch_id": "other"}, {"source_row_id": "000002"},
                        {"receipt_digest": "a"*64}, {"record_sha256": "b"*64}, {"subject_id": "admin"},
                        {"kind": "SCHOLARLY"}, {"finding": "APPROVED"}, {"previous_digest": "c"*64}):
            with self.assertRaises(cases.CaseConflict):
                self.append(**changes)
        self.assertEqual(ArchiveReviewEvent.objects.count(), 0)
        self.append()
        with self.assertRaises(cases.CaseConflict):
            self.append()

    def test_independent_current_grants_and_scan_required(self):
        with override_settings(FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY=None):
            with self.assertRaises(cases.CaseConflict): self.append()
        self.authority.denied.add("APPEND_REVIEW")
        with self.assertRaises(cases.CaseConflict): self.append()
        self.authority.denied.clear()
        self.store_authority.denied.add("READ_RECORD")
        with self.assertRaises(cases.CaseConflict): self.append()
        self.store_authority.denied.clear()
        self.scanner.changes = {"complete": False}
        with self.assertRaises(cases.CaseConflict): self.append()
        self.scanner.changes = {}
        self.assertEqual(ArchiveReviewEvent.objects.count(), 0)
        self.append()
        self.authority.denied.add("READ_REVIEW_HISTORY")
        with self.assertRaises(cases.CaseConflict): self.history()

    def test_revocation_after_insert_rolls_back(self):
        original = ArchiveReviewEvent.save
        def save(event, *args, **kwargs):
            original(event, *args, **kwargs)
            self.authority.denied.add("APPEND_REVIEW")
        with patch.object(ArchiveReviewEvent, "save", save):
            with self.assertRaises(cases.CaseConflict): self.append()
        self.assertEqual(ArchiveReviewEvent.objects.count(), 0)

    def test_sql_rewrite_delete_and_invalid_chain_rejected(self):
        self.append()
        event = ArchiveReviewEvent.objects.get()
        for operation in (
            lambda: ArchiveReviewEvent.objects.filter(pk=event.pk).update(finding="NO_ISSUE_NOTED"),
            lambda: ArchiveReviewEvent.objects.filter(pk=event.pk).delete(),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                operation()


    def test_sql_forged_exact_binding_and_stale_predecessor_rejected(self):
        one = self.append()
        for changes in (
            {"subject_id": "admin"}, {"batch_digest": "a"*64}, {"namespace": B},
            {"record_sha256": "b"*64}, {"previous_digest": "c"*64},
            {"kind": "SCHOLARLY"}, {"finding": "APPROVED"},
        ):
            original = ArchiveReviewEvent.objects.get(pk=one["id"])
            original.id = uuid.uuid4()
            original.sequence = 2
            original.previous_digest = one["digest"]
            for key, value in changes.items():
                setattr(original, key, value)
            original.canonical_payload = contract.canonical(review._body(original))
            original.digest = contract.digest(original.canonical_payload)
            with self.assertRaises(IntegrityError), transaction.atomic():
                original.save(force_insert=True)
        self.assertEqual(ArchiveReviewEvent.objects.count(), 1)

    def test_stale_reviewer_and_history_bound(self):
        original = self.common["provider"].identities["operator"]
        self.common["provider"].identities["operator"] = replace(original, active=False)
        with self.assertRaises(cases.CaseConflict):
            self.append()
        self.common["provider"].identities["operator"] = original
        previous = ""
        for index in range(8):
            event = self.append(previous_digest=previous)
            self.assertEqual(event["sequence"], index+1)
            previous = event["digest"]
        with self.assertRaises(cases.CaseConflict):
            self.append(previous_digest=previous)
        self.assertEqual(len(self.history()["events"]), 8)
