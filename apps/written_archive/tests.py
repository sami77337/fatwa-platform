"""Native owned PostgreSQL immutable archive and current-access boundary evidence."""
from dataclasses import replace
from hashlib import sha256
from unittest.mock import patch
import uuid

from django.db import IntegrityError, transaction
from django.test import TransactionTestCase, override_settings

from apps.casework import services as cases
from apps.casework.models import AnswerRevision, Case, CaseDecision
from apps.experimental_publication.models import PublicationEdition
from apps.upload_security.models import QuarantinedFile, ScanAttempt, UploadAdmission
from tools.written_fatwa_preview.bundle import read_bundle
from tools.written_fatwa_preview.test_bundle import package
from . import contract, services
from .models import ArchiveBatch, ArchiveRecord
from .test_support import A, B, configured, example

DOMAIN_MODELS = (Case, AnswerRevision, CaseDecision, PublicationEdition, QuarantinedFile,
                 ScanAttempt, UploadAdmission)


class ArchiveTests(TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.common, self.authority, self.scanner = self.enterContext(configured())
        self.m, self.files, self.raw = example()

    def stage(self, raw=None, namespace=A, **changes):
        return services.stage(**{**self.common, **changes}, namespace=namespace,
                              raw=self.raw if raw is None else raw)

    def read(self, namespace=A, **changes):
        return services.read_batch(**{**self.common, **changes}, namespace=namespace,
                                   producer_batch_id=self.m["batch_id"])

    def counts(self):
        return ArchiveBatch.objects.count(), ArchiveRecord.objects.count()

    def test_stage_read_exact_zip_multiple_records_no_other_domain_writes(self):
        before = [model.objects.count() for model in DOMAIN_MODELS]
        staged = self.stage()
        self.assertEqual(self.counts(), (1, 2))
        batch = ArchiveBatch.objects.get(pk=staged["id"])
        self.assertEqual(bytes(batch.raw), self.raw)
        self.assertEqual(batch.raw_sha256, sha256(self.raw).hexdigest())
        self.assertEqual(list(batch.records.order_by("ordinal").values_list("source_row_id", flat=True)),
                         ["000001", "000002"])
        actual = self.read()
        self.assertEqual(actual["receipt"], staged)
        self.assertEqual(actual["preview"], read_bundle(self.raw))
        self.assertFalse(actual["preview"]["source_rights_verified"])
        self.assertFalse(actual["preview"]["scientific_approval"])
        self.assertFalse(actual["preview"]["publication_authorized"])
        self.assertEqual(len(self.scanner.calls),14)
        one = services.read_record(**self.common, namespace=A, source_row_id="000002")
        self.assertEqual(one["record"], actual["preview"]["records"][1])
        self.assertNotIn("preview",one)
        self.assertNotIn("receipt",one)
        self.assertEqual([model.objects.count() for model in DOMAIN_MODELS], before)

    def test_replay_and_conflicting_ids_fail_entire_batch(self):
        first = self.stage()
        self.assertEqual(self.stage(), first)
        self.m["fatwas"][0]["title"] = "عنوان آخر"
        with self.assertRaises(cases.CaseConflict):
            self.stage(raw=package(self.m, self.files))
        self.m["batch_id"] = "new-batch"
        self.m["fatwas"][1]["id"] = "999999"
        with self.assertRaises(cases.CaseConflict):
            self.stage(raw=package(self.m, self.files))
        self.assertEqual(self.counts(), (1, 2))
        self.assertFalse(ArchiveRecord.objects.filter(source_row_id="999999").exists())
        with self.assertRaises(cases.CaseConflict):
            self.stage(subject_id="operator")  # no replacement of uploader
        other = self.stage(namespace=B)
        self.assertNotEqual(first["id"], other["id"])
        self.assertEqual(first["raw_sha256"], other["raw_sha256"])
        self.assertEqual(self.counts(), (2, 4))

    def test_missing_grants_and_blocked_scanner_cannot_write(self):
        self.authority.denied.add("SCAN_STAGE")
        with self.assertRaises(cases.CaseConflict): self.stage()
        self.assertEqual(self.scanner.calls, [])
        self.authority.denied.clear()
        self.authority.denied.add("STORE")
        with self.assertRaises(cases.CaseConflict): self.stage()
        self.assertEqual(self.counts(), (0, 0))
        self.authority.denied.clear()
        self.scanner.changes = {"status":"BLOCKED"}
        with self.assertRaises(cases.CaseConflict): self.stage()
        self.assertEqual(self.counts(), (0, 0))
        self.scanner.changes = {}
        with override_settings(FATWA_WRITTEN_ARCHIVE_STORE_ENABLED=False):
            with self.assertRaises(cases.CaseConflict): self.stage()
        with self.assertRaises(cases.CaseConflict): self.stage(synthetic_fixtures_only=False)
        self.assertEqual(self.counts(), (0, 0))

    def test_grant_revocation_in_transaction_rolls_back_both_tables(self):
        real = services._verify
        def revoke(*args, **kwargs):
            real(*args, **kwargs)
            self.authority.denied.add("STORE")
        with patch.object(services, "_verify", side_effect=revoke), self.assertRaises(cases.CaseConflict):
            self.stage()
        self.assertEqual(self.counts(), (0, 0))

    def test_source_index_and_record_read_do_not_imply_all_records(self):
        self.stage()
        self.authority.denied.add("READ_ARCHIVE")
        with self.assertRaises(cases.CaseConflict):
            self.read()
        self.assertEqual(services.read_record(**self.common, namespace=A, source_row_id="000001")
                         ["record"]["id"],"000001")
        self.authority.denied.add("READ_RECORD")
        with self.assertRaises(cases.CaseConflict):
            services.read_record(**self.common, namespace=A, source_row_id="000001")
        self.assertEqual(self.counts(), (1, 2))

    def test_read_rechecks_inactive_identity_scanner_and_namespace(self):
        self.stage()
        with self.assertRaises(cases.CaseConflict): self.read(namespace=B)
        original = self.common["provider"].identities["admin"]
        self.common["provider"].identities["admin"] = replace(original, active=False)
        with self.assertRaises(cases.CaseConflict): self.read()
        self.common["provider"].identities["admin"] = original
        self.scanner.changes = {"complete":False}
        with self.assertRaises(cases.CaseConflict): self.read()
        self.scanner.changes = {}
        self.assertEqual(self.read()["receipt"]["status"],"REVIEW_REQUIRED")

    def test_sql_rewrites_and_partial_insert_rejected(self):
        staged = self.stage()
        batch = ArchiveBatch.objects.get(pk=staged["id"])
        first = batch.records.first()
        for call in (
            lambda: ArchiveBatch.objects.filter(pk=batch.pk).update(raw=b"tampered"),
            lambda: ArchiveRecord.objects.filter(pk=first.pk).update(namespace=B),
            lambda: ArchiveRecord.objects.filter(pk=first.pk).delete(),
            lambda: ArchiveRecord.objects.create(batch=batch, namespace=B, ordinal=first.ordinal,
                         source_row_id=first.source_row_id, record_payload=first.record_payload,
                         record_sha256=first.record_sha256),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic(): call()
        # Same valid raw and projection in a distinct namespace, valid seal;
        # only the deferred archive completeness trigger is expected to reject.
        original_id = batch.id
        batch.id, batch.namespace = uuid.uuid4(), B
        batch.canonical_payload = contract.canonical(services._seal_body(batch))
        batch.digest = contract.digest(batch.canonical_payload)
        with self.assertRaises(IntegrityError), transaction.atomic():
            batch.save(force_insert=True)
        self.assertFalse(ArchiveBatch.objects.filter(namespace=B).exists())
        self.assertTrue(ArchiveBatch.objects.filter(pk=original_id).exists())
        self.assertEqual(self.counts(), (1,2))

    def test_sql_forged_preview_claim_and_bad_source_digest_rejected(self):
        staged = self.stage()
        for mode in ("raw", "missing_publication_flag", "scientific_approval"):
            with self.subTest(mode=mode):
                batch = ArchiveBatch.objects.get(pk=staged["id"])
                batch.id, batch.namespace = uuid.uuid4(), B
                if mode == "raw":
                    batch.raw = b"changed"
                else:
                    preview = read_bundle(self.raw)
                    if mode == "missing_publication_flag":
                        del preview["publication_authorized"]
                    else:
                        preview["scientific_approval"] = True
                    batch.preview_payload = contract.canonical(preview)
                    batch.preview_sha256 = contract.digest(batch.preview_payload)
                batch.canonical_payload = contract.canonical(services._seal_body(batch))
                batch.digest = contract.digest(batch.canonical_payload)
                with self.assertRaises(IntegrityError), transaction.atomic():
                    batch.save(force_insert=True)
        self.assertEqual(self.counts(), (1,2))

    def test_read_rejects_late_authority_change_without_data(self):
        self.stage()
        real = services._verify
        def revoke(*args,**kwargs):
            real(*args,**kwargs)
            self.authority.denied.add("READ_ARCHIVE")
        with patch.object(services,"_verify", side_effect=revoke), self.assertRaises(cases.CaseConflict):
            self.read()
        self.authority.denied.clear()
        self.assertEqual(self.read()["preview"]["status"],"REVIEW_REQUIRED")
