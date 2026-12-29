"""Native owned PostgreSQL immutable archive and current-access boundary evidence."""
from dataclasses import replace
from hashlib import sha256
from unittest.mock import PropertyMock, patch
import uuid

from django.conf import settings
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

    def test_read_rejects_store_configuration_disabled_by_final_epoch_callback(self):
        self.stage()
        verify = services._verify
        epoch = self.authority.projection_epoch
        verifications = 0

        def armed_verify(*args, **kwargs):
            nonlocal verifications
            verify(*args, **kwargs)
            verifications += 1

        def disabling_epoch():
            value = epoch()
            if verifications == 2:
                settings.FATWA_WRITTEN_ARCHIVE_STORE_ENABLED = False
            return value  # stale epoch from the authority no longer configured

        with override_settings(FATWA_WRITTEN_ARCHIVE_STORE_ENABLED=True), \
                patch.object(services, "_verify", side_effect=armed_verify), \
                patch.object(self.authority, "projection_epoch", side_effect=disabling_epoch):
            with self.assertRaises(cases.CaseConflict):
                self.read()
        self.assertEqual(verifications, 2)
        self.assertEqual(self.read()["receipt"]["status"], "REVIEW_REQUIRED")

    def test_stage_rejects_scanner_replaced_by_last_receipt_spec_callback(self):
        original_scanner = self.scanner
        callbacks_after_insert = 0

        def replacing_spec():
            nonlocal callbacks_after_insert
            if ArchiveBatch.objects.exists():
                callbacks_after_insert += 1
                # During the final receipt check: guard, two spec checks, then
                # another guard and two spec checks. Revoke at the last callback.
                if callbacks_after_insert == 6:
                    settings.FATWA_UPLOAD_SCANNER = None
            return original_scanner.current

        with override_settings(FATWA_UPLOAD_SCANNER=original_scanner), \
                patch.object(type(original_scanner), "spec", new_callable=PropertyMock,
                             side_effect=replacing_spec):
            with self.assertRaises(cases.CaseConflict):
                self.stage()
        self.assertEqual(callbacks_after_insert, 6)
        self.assertEqual(self.counts(), (0, 0))
        self.assertEqual(self.stage()["status"], "REVIEW_REQUIRED")

    def _plan_pins(self, source_row_id="000001"):
        staged = self.stage()
        record = ArchiveRecord.objects.get(batch_id=staged["id"], source_row_id=source_row_id)
        return {
            "namespace": A, "producer_batch_id": staged["producer_batch_id"],
            "receipt_digest": staged["receipt_digest"], "raw_sha256": staged["raw_sha256"],
            "source_row_id": source_row_id, "record_sha256": record.record_sha256,
        }

    def test_current_exact_record_plan_preserves_held_images_and_no_domain_write(self):
        pins = self._plan_pins()
        self.authority.actions.add("PLAN_CANONICAL")
        self.authority.denied.add("READ_ARCHIVE")  # no sibling/batch disclosure right
        models = (*DOMAIN_MODELS, ArchiveBatch, ArchiveRecord)
        before = [model.objects.count() for model in models]
        scans = len(self.scanner.calls)
        result = services.plan_record(**self.common, **pins)
        self.assertEqual(result["receipt_digest"], pins["receipt_digest"])
        plan = result["plan"]
        self.assertEqual(plan["status"], "PLAN_ONLY_REVIEW_REQUIRED")
        self.assertEqual(len(plan["records"]), 1)
        row = plan["records"][0]
        self.assertEqual(row["source_row_id"], "000001")
        self.assertEqual(row["source_record"]["question"], self.m["fatwas"][0]["question"])
        self.assertEqual(row["source_record"]["answer"], self.m["fatwas"][0]["answer"])
        self.assertEqual(row["state"], "HELD_FOR_MAPPING")
        self.assertIsNone(row["scalar_candidate"])
        self.assertIsNone(row["staff_answer_author"])
        self.assertIsNone(row["requester_identity"])
        self.assertEqual(row["historic_authorship"], "UNVERIFIED_NO_ATTRIBUTION_ASSIGNED")
        self.assertEqual({a["id"] for a in row["assets"]}, {"A", "B"})
        self.assertNotIn(self.m["fatwas"][1]["title"], repr(result))
        for flag in ("case_creation_authorized", "answer_creation_authorized",
                     "source_rights_verified", "scientific_approval", "publication_authorized"):
            self.assertIs(plan[flag], False)
        self.assertNotIn("raw", result)
        self.assertEqual([model.objects.count() for model in models], before)
        self.assertGreater(len(self.scanner.calls), scans)

    def test_selected_record_plan_returns_only_granted_projection(self):
        pins = self._plan_pins()
        self.authority.actions.add("PLAN_CANONICAL")
        self.authority.denied.add("READ_ARCHIVE")
        # Exact full-pin caller can read the same plan; the record-only
        # caller must not receive those undisclosed parent pins.
        full = services.plan_record(**self.common, **pins)["plan"]
        subset = {key: pins[key] for key in ("namespace", "source_row_id", "record_sha256")}
        with patch.object(self.authority, "authorize", wraps=self.authority.authorize) as grant:
            result = services.plan_selected_record(**self.common, **subset)
        self.assertEqual(set(result), {"plan"})
        projection = result["plan"]
        self.assertEqual(projection["plan_sha256"], full["plan_sha256"])
        self.assertEqual(projection["records"], [
            {key: value for key, value in full["records"][0].items() if key != "ordinal"}
        ])
        for field in ("producer_batch_id", "raw_sha256", "manifest_sha256", "receipt_digest"):
            self.assertNotIn(field, projection)
        self.assertFalse(projection["case_creation_authorized"])
        self.assertFalse(projection["source_rights_verified"])
        self.assertFalse(projection["publication_authorized"])
        grants = [call.kwargs for call in grant.call_args_list]
        self.assertNotIn("READ_ARCHIVE", {call["action"] for call in grants})
        for call in (call for call in grants if call["action"] == "PLAN_CANONICAL"):
            for key, value in pins.items():
                self.assertEqual(call["resource"][key], value)
        self.assertEqual(self.counts(), (1, 2))

    def test_plan_exact_scalar_and_independent_grant_resource(self):
        self.m["fatwas"][1]["question"] = [{"id": "q1", "type": "text", "text": "  سؤالٌ\n  "}]
        self.m["fatwas"][1]["source"] = {"source_id": "W", "locator": "fixture row two"}
        self.raw = package(self.m, self.files)
        pins = self._plan_pins("000002")
        self.authority.actions.add("PLAN_CANONICAL")
        with patch.object(self.authority, "authorize", wraps=self.authority.authorize) as grant:
            result = services.plan_record(**self.common, **pins)
        plan = result["plan"]
        row = plan["records"][0]
        self.assertEqual(row["state"], "TEXT_FIT_ONLY")
        self.assertEqual(row["scalar_candidate"], {
            "original_question": self.m["fatwas"][1]["question"][0]["text"],
            "historical_answer_text": self.m["fatwas"][1]["answer"][0]["text"],
        })
        self.assertEqual(row["assets"], [])
        self.assertEqual([s["id"] for s in row["sources"]], ["W"])
        resources = [c.kwargs["resource"] for c in grant.call_args_list
                     if c.kwargs["action"] == "PLAN_CANONICAL"]
        self.assertGreaterEqual(len(resources), 2)
        for resource in resources:
            for k, value in pins.items():
                self.assertEqual(resource[k], value)
            self.assertEqual(resource["plan_sha256"], plan["plan_sha256"])

    def test_plan_missing_grant_wrong_pin_and_scanner_deny(self):
        pins = self._plan_pins()
        with self.assertRaises(cases.CaseConflict):
            services.plan_record(**self.common, **pins)  # READ_RECORD alone insufficient
        self.authority.actions.add("PLAN_CANONICAL")
        for field, bad in (("namespace", B), ("producer_batch_id", "different"),
                           ("receipt_digest", "b" * 64), ("raw_sha256", "c" * 64),
                           ("record_sha256", "d" * 64), ("source_row_id", "000002")):
            with self.subTest(field=field), self.assertRaises(cases.CaseConflict):
                services.plan_record(**self.common, **{**pins, field: bad})
        for denied in ("READ_INDEX", "SCAN_READ", "READ_RECORD", "PLAN_CANONICAL"):
            self.authority.denied.add(denied)
            with self.subTest(denied=denied), self.assertRaises(cases.CaseConflict):
                services.plan_record(**self.common, **pins)
            self.authority.denied.clear()
        self.scanner.changes = {"complete": False}
        with self.assertRaises(cases.CaseConflict):
            services.plan_record(**self.common, **pins)
        self.scanner.changes = {}
        with self.assertRaises(cases.CaseConflict):
            services.plan_record(**{**self.common, "synthetic_fixtures_only": False}, **pins)
        self.assertEqual(services.plan_record(**self.common, **pins)["plan"]["records"][0]["state"],
                         "HELD_FOR_MAPPING")

    def test_plan_late_grant_revocation_discards_result(self):
        from tools.written_fatwa_preview import canonical_plan
        pins = self._plan_pins()
        self.authority.actions.add("PLAN_CANONICAL")
        original = canonical_plan.build_plan

        def revoke(*args, **kwargs):
            result = original(*args, **kwargs)
            self.authority.denied.add("PLAN_CANONICAL")
            return result

        with patch.object(canonical_plan, "build_plan", side_effect=revoke):
            with self.assertRaises(cases.CaseConflict):
                services.plan_record(**self.common, **pins)
        self.assertEqual(self.counts(), (1, 2))
        self.authority.denied.clear()
        self.assertEqual(services.plan_record(**self.common, **pins)["plan"]["status"],
                         "PLAN_ONLY_REVIEW_REQUIRED")
