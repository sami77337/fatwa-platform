"""Native lifecycle and rollback tests on the approved synthetic PG cluster."""

import json
from dataclasses import replace
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test import TransactionTestCase, override_settings

from apps.casework.services import CaseConflict
from apps.precise_citations.boundary import digest, seal

from .models import CandidateBatch, RerankAuditEntry
from .rerank import rerank
from .rerank_audit import DatabaseRerankAudit, read_boundary
from .rerank_audit_contract import audit_fields
from .rerank_audit_test_support import ReadFixtureAuthority
from .rerank_contract import PROMPT_VERSION, SCHEMA_VERSION, TASK, TASK_VERSION, AuditEvent
from .test_rerank import RankAdapter, RankAuthority
from .test_support import FEATURES, GatewayFixture


@override_settings(**FEATURES)
class RerankAuditTests(GatewayFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.ai_provider.raw = json.dumps({"candidates": [
            {"source_id": self.material["version_id"], "start": 0, "end": 9},
            {"source_id": self.material["version_id"], "start": 10, "end": 24},
        ]}).encode()
        self.run = self.request()
        self.batch = CandidateBatch.objects.get(run_id=self.run["id"])
        self.rank_authority = RankAuthority(self.receipt, self.batch)
        self.rank_provider = RankAdapter()
        self.audit = DatabaseRerankAudit()
        enabled = override_settings(
            FATWA_AI_CITATION_RERANK_ENABLED=True,
            FATWA_AI_RERANK_AUTHORITY=self.rank_authority,
            FATWA_AI_RERANK_PROVIDER=self.rank_provider,
            FATWA_AI_RERANK_AUDIT=self.audit,
            FATWA_AI_RERANK_AUDIT_DURABLE_ENABLED=True,
        )
        enabled.enable()
        self.addCleanup(enabled.disable)

    def rank(self):
        return rerank(**self.common, run_id=self.run["id"], expected_batch_digest=self.batch.digest,
                      query="عبارة محددة")

    def rows(self, attempt=None):
        result = RerankAuditEntry.objects.all()
        if attempt is not None:
            result = result.filter(attempt_id=attempt)
        return {row.stage: row for row in result}

    def event(self):
        return AuditEvent(
            str(uuid4()), TASK, TASK_VERSION, PROMPT_VERSION, SCHEMA_VERSION,
            self.rank_provider.spec, "a" * 64, "ADMITTED", "",
            run_id=self.run["id"], batch_digest=self.batch.digest,
        )

    def current_reader(self, attempt, rows):
        return ReadFixtureAuthority(
            self.receipt["public_ref"], attempt, rows["ADMISSION"].digest,
            rows["FINAL"].digest if "FINAL" in rows else "",
        )

    def test_success_has_two_sealed_rows_without_content_or_provider_key(self):
        original = list(CandidateBatch.objects.values())
        result = self.rank()
        rows = self.rows(result["audit_attempt_id"])
        self.assertEqual(set(rows), {"ADMISSION", "FINAL"})
        self.assertEqual(rows["ADMISSION"].status, "ADMITTED")
        self.assertEqual(rows["FINAL"].status, "SUCCEEDED")
        self.assertEqual(rows["FINAL"].rank_digest, digest(result["ranking"]))
        self.assertEqual(rows["FINAL"].batch_digest, self.batch.digest)
        self.assertEqual(rows["FINAL"].profile_digest, rows["ADMISSION"].profile_digest)
        for row in rows.values():
            self.assertNotIn(self.source_text[:9], row.canonical_payload)
            self.assertNotIn("عبارة محددة", row.canonical_payload)
            self.assertNotIn("rank-fixture", row.canonical_payload)
            self.assertTrue(all(identifier not in row.canonical_payload for identifier in result["ranking"]))
        self.assertEqual(list(CandidateBatch.objects.values()), original)

    def test_abstention_and_rejected_output_have_only_fixed_terminal_metadata(self):
        for raw, status in ((b'{"ranking":[]}', "ABSTAINED"),
                            (b'{"ranking":["invented"]}', "OUTPUT_REJECTED")):
            self.rank_provider.raw = raw
            result = self.rank()
            rows = self.rows(result["audit_attempt_id"])
            self.assertEqual(rows["FINAL"].status, status)
            self.assertEqual(rows["FINAL"].rank_digest, "")
            self.assertNotIn("invented", rows["FINAL"].canonical_payload)
            self.assertEqual(result["ranking"], ())

    def test_write_gate_denies_before_model_call(self):
        with override_settings(FATWA_AI_RERANK_AUDIT_DURABLE_ENABLED=False):
            with self.assertRaises(CaseConflict):
                self.rank()
        self.assertEqual(self.rank_provider.calls, [])
        self.assertEqual(RerankAuditEntry.objects.count(), 0)

    def test_post_provider_revocation_closes_admission_even_with_kill_switch(self):
        change = override_settings(FATWA_AI_CITATION_RERANK_ENABLED=False)
        self.rank_provider.hook = change.enable
        try:
            with self.assertRaises(CaseConflict):
                self.rank()
        finally:
            change.disable()
        rows = self.rows()
        self.assertEqual((rows["ADMISSION"].status, rows["FINAL"].status), ("ADMITTED", "REVOKED"))
        self.assertEqual(rows["FINAL"].rank_digest, "")

    def test_final_callback_revocation_rolls_back_success_then_records_one_revoke(self):
        authority = self.rank_authority

        class RevokingAudit(DatabaseRerankAudit):
            def record(inner, event):
                accepted = super().record(event)
                if event.status == "SUCCEEDED":
                    authority.denied.add(("USE", "CASE"))
                return accepted

        with override_settings(FATWA_AI_RERANK_AUDIT=RevokingAudit()):
            with self.assertRaises(CaseConflict):
                self.rank()
        self.assertEqual(RerankAuditEntry.objects.count(), 2)
        self.assertEqual(self.rows()["FINAL"].status, "REVOKED")
        self.assertEqual(self.rows()["FINAL"].rank_digest, "")

    def test_failed_admission_callback_rolls_back_and_model_never_runs(self):
        authority = self.rank_authority

        class RevokingAudit(DatabaseRerankAudit):
            def record(inner, event):
                accepted = super().record(event)
                if event.status == "ADMITTED":
                    authority.denied.add(("USE", "CASE"))
                return accepted

        with override_settings(FATWA_AI_RERANK_AUDIT=RevokingAudit()):
            with self.assertRaises(CaseConflict):
                self.rank()
        self.assertEqual(RerankAuditEntry.objects.count(), 0)
        self.assertEqual(self.rank_provider.calls, [])

    def test_audit_acceptance_failure_after_terminal_write_records_aborted_without_rank(self):
        class FailingAudit(DatabaseRerankAudit):
            def record(inner, event):
                accepted = super().record(event)
                if event.status == "SUCCEEDED":
                    raise RuntimeError("private diagnostic")
                return accepted

        with override_settings(FATWA_AI_RERANK_AUDIT=FailingAudit()):
            with self.assertRaises(CaseConflict):
                self.rank()
        self.assertEqual(RerankAuditEntry.objects.count(), 2)
        self.assertEqual(self.rows()["FINAL"].status, "ABORTED")
        self.assertEqual(self.rows()["FINAL"].rank_digest, "")

    def test_database_rejects_mutation_duplicate_and_orphan_or_mismatched_final(self):
        event = self.event()
        self.audit.record(event)
        orphan = replace(event, attempt_id=str(uuid4()), status="REVOKED")
        mismatch = replace(event, context_digest="b"*64, status="REVOKED")
        duplicate = event
        for bad in (orphan, mismatch, duplicate, replace(event, attempt_id=str(uuid4()), batch_digest="0"*64)):
            with self.subTest(status=bad.status), self.assertRaises(IntegrityError), transaction.atomic():
                seal(RerankAuditEntry(**audit_fields(bad)))
        self.audit.record(replace(event, status="ABORTED"))
        for operation in (
            lambda: RerankAuditEntry.objects.filter(attempt_id=event.attempt_id).update(status="REVOKED"),
            lambda: RerankAuditEntry.objects.filter(attempt_id=event.attempt_id).delete(),
            lambda: seal(RerankAuditEntry(**audit_fields(replace(event, status="REVOKED")))),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                operation()
        self.assertEqual(RerankAuditEntry.objects.filter(attempt_id=event.attempt_id).count(), 2)

    def test_read_requires_independent_current_exact_authority_and_displays_no_source(self):
        attempt = self.rank()["audit_attempt_id"]
        rows = self.rows(attempt)
        authority = self.current_reader(attempt, rows)
        with self.assertRaises(CaseConflict):
            with read_boundary(**self.common, attempt_id=attempt):
                pass
        with override_settings(FATWA_AI_RERANK_AUDIT_READ_ENABLED=True,
                               FATWA_AI_RERANK_AUDIT_READ_AUTHORITY=authority,
                               FATWA_AI_CITATION_RERANK_ENABLED=False,
                               FATWA_AI_RERANK_PROVIDER=None):
            with read_boundary(**self.common, attempt_id=attempt) as result:
                self.assertEqual(result["status"], "SUCCEEDED")
                self.assertNotIn("run_id", result)
                self.assertNotIn("rank-fixture", repr(result))
                self.assertNotIn(self.source_text[:9], repr(result))
            with self.assertRaises(CaseConflict):
                with read_boundary(**self.common, attempt_id=attempt):
                    authority.revoked = True
            with self.assertRaises(CaseConflict):
                with read_boundary(**self.common, attempt_id=attempt):
                    pass
            authority.revoked = False
            with self.assertRaises(CaseConflict):
                with read_boundary(**{**self.common, "subject_id": "other"}, attempt_id=attempt):
                    pass

    def test_incomplete_admission_is_not_success_or_retry_authority(self):
        event = self.event()
        self.audit.record(event)
        authority = self.current_reader(event.attempt_id, self.rows(event.attempt_id))
        with override_settings(FATWA_AI_RERANK_AUDIT_READ_ENABLED=True,
                               FATWA_AI_RERANK_AUDIT_READ_AUTHORITY=authority):
            with read_boundary(**self.common, attempt_id=event.attempt_id) as result:
                self.assertEqual(result["status"], "INCOMPLETE")
                self.assertEqual(result["rank_digest"], "")
                self.assertEqual(result["final_digest"], "")
