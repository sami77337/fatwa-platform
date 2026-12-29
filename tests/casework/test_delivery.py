"""Synthetic end-to-end case/approval/provider evidence, using actual PostgreSQL."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import replace
from datetime import timedelta
from threading import Event
from time import monotonic
from unittest.mock import patch

from django.db import IntegrityError, connection, connections, transaction
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone

from apps.casework import delivery as d
from apps.casework import services as s
from apps.casework.models import CaseDecision, CaseDelivery
from apps.delivery_planner.planner import InvalidPlan
from apps.delivery_queue import services as queue
from apps.delivery_queue.models import (
    ApprovalClaim,
    DeliveryAuditEvent,
    DeliveryIntent,
    ProviderReceipt,
    ProviderSignatureEvidence,
    SignedDeliveryContext,
)
from tests.casework.delivery_fixtures import CaseDeliveryFixture
from tests.casework.test_core import TestDirectory


class DeliveryProbeIdentityTests(SimpleTestCase):
    def test_forward_probe_distinguishes_validated_client_and_observed_server(self):
        from contextlib import ExitStack
        from unittest.mock import MagicMock

        from django.conf import settings

        from apps.intake_workflow.contracts import DATABASE_ROLE
        from apps.intake_workflow.guards import DatabaseTarget
        from tests.casework.forward_migration_probe import read_database_identity

        configured = {"HOST": "127.0.0.1", "PORT": "15432"}
        expected = {
            "database": "wave7_synthetic_probe_fixture",
            "role": DATABASE_ROLE,
            "owner": DATABASE_ROLE,
            "version": 180007,
            "oid": 12345,
            "client_host": "127.0.0.1",
            "client_port": 15432,
            "server_host": "172.18.0.2",
            "server_port": 5432,
        }
        target = DatabaseTarget(
            "default", expected["database"], expected["database"], "test_" + expected["database"]
        )
        backend = MagicMock()
        backend.settings_dict = dict(configured)
        backend.cursor.return_value.__enter__.return_value.fetchone.return_value = (
            expected["database"], DATABASE_ROLE, expected["version"], expected["oid"],
            DATABASE_ROLE, expected["server_host"], expected["server_port"],
        )
        with ExitStack() as stack:
            stack.enter_context(patch.dict(settings.DATABASES["default"], configured))
            guard = stack.enter_context(patch(
                "apps.intake_workflow.guards.validate_write_configuration", return_value=target
            ))
            stack.enter_context(patch("tests.casework.forward_migration_probe.connection", backend))
            self.assertEqual(read_database_identity(), expected)
            guard.assert_called_once_with(synthetic_fixtures_only=True)

            # The observed settings must still match the approved client endpoint.
            for key, bad in (("HOST", "172.18.0.2"), ("PORT", "5432")):
                with self.subTest(key=key):
                    backend.settings_dict = {**configured, key: bad}
                    with self.assertRaises(AssertionError):
                        read_database_identity()
            backend.settings_dict = dict(configured)

            # An observed external server address or invalid server port fails closed.
            cursor = backend.cursor.return_value.__enter__.return_value
            for host, port in (("8.8.8.8", 5432), ("172.18.0.2", 0)):
                with self.subTest(host=host, port=port):
                    cursor.fetchone.return_value = (
                        expected["database"], DATABASE_ROLE, expected["version"], expected["oid"],
                        DATABASE_ROLE, host, port,
                    )
                    with self.assertRaises(AssertionError):
                        read_database_identity()


class ProbeDropBudgetTests(SimpleTestCase):
    def test_maintenance_drop_restores_previous_session_value_on_success_and_failure(self):
        from unittest.mock import Mock, call

        from psycopg import sql

        from tests.casework.forward_migration_probe import maintenance_drop_budget

        drop = sql.SQL("DROP DATABASE {}").format(sql.Identifier("wave7_synthetic_probe_fixture"))
        set_timeout = "SELECT set_config('statement_timeout', %s, false)"
        for failed in (False, True):
            with self.subTest(failed=failed):
                cursor = Mock()
                cursor.fetchone.return_value = ("1709ms",)
                if failed:
                    def execute(query, *args):
                        if query == drop:
                            raise RuntimeError("synthetic DROP failure")

                    cursor.execute.side_effect = execute
                    with self.assertRaisesRegex(RuntimeError, "synthetic DROP failure"):
                        with maintenance_drop_budget(cursor):
                            cursor.execute(drop)
                else:
                    with maintenance_drop_budget(cursor):
                        cursor.execute(drop)
                self.assertEqual(cursor.execute.call_args_list, [
                    call("SHOW statement_timeout"),
                    call(set_timeout, ["30s"]),
                    call(drop),
                    call(set_timeout, ["1709ms"]),
                ])


class CaseDeliveryTests(CaseDeliveryFixture, TransactionTestCase):
    def test_composed_fixture_intakes_stay_separate_and_preserve_each_seed_replay(self):
        self.approve()
        before = s.read_case(**self.staff())
        repeated = self.intake("a")
        self.assertEqual(repeated["case_id"], self.a["case_id"])

        independent = CaseDeliveryFixture()
        independent.setUp()
        self.assertNotEqual(independent.a["case_id"], self.a["case_id"])
        self.assertEqual(independent.intake("a")["case_id"], independent.a["case_id"])
        self.assertEqual(s.read_case(**self.staff()), before)
        self.assertEqual(s.read_case(**independent.staff())["revision"], 1)

    def test_journey_binds_human_answer_all_signed_parts_and_private_case(self):
        b = self.intake("b")
        approved = self.approve()
        self.assertFalse(self.status()["delivery_verified"])
        result = self.stage()
        self.assertEqual(result["status"], "STAGED_NOT_SENT")
        self.assertGreater(result["part_count"], 1)
        segments = []
        lease = self.reserve()
        segments.append(
            d.resolve_case_delivery_text(
                **self.staff(),
                lease=lease,
                verify_receipt=self.approval_verifier,
            ).exact_text
        )
        self.record(lease, self.event(lease, reported="ACCEPTED"))
        self.assertFalse(self.status()["delivery_verified"])
        self.assertEqual(self.status()["verified_parts"], 0)
        self.record(lease)
        self.assertFalse(self.status()["delivery_verified"])
        while lease := self.reserve():
            segments.append(
                d.resolve_case_delivery_text(
                    **self.staff(),
                    lease=lease,
                    verify_receipt=self.approval_verifier,
                ).exact_text
            )
            self.record(lease)
        self.assertEqual("".join(segments), approved["answers"][-1]["text"])
        before = list(DeliveryAuditEvent.objects.values())
        status = self.status()
        self.assertTrue(status["delivery_verified"])
        self.assertFalse(status["read_confirmed"])
        self.assertEqual(status["delivery_status"], "PROVIDER_REPORTED_DELIVERY_VERIFIED")
        self.assertFalse(self.status(b)["delivery_verified"])
        self.assertEqual(before, list(DeliveryAuditEvent.objects.values()))
        for secret in (
            b["public_ref"],
            self.a["case_id"],
            self.a["token"],
            approved["answers"][-1]["text"],
            result["plan_sha256"],
            "signature_b64url",
        ):
            self.assertNotIn(secret, str(status))

    def test_expiry_during_final_case_identity_check_cannot_commit_provider_receipt(self):
        self.approve()
        self.stage()
        lease = self.reserve()
        event = self.event(lease, expires_at=(self.now + timedelta(seconds=5)).isoformat())
        before = list(DeliveryAuditEvent.objects.values())
        resolve = self.directory.resolve
        advanced = False

        def delayed(subject):
            nonlocal advanced
            if ProviderReceipt.objects.filter(pk=event.receipt_reference).exists():
                advanced = True
                self.now += timedelta(seconds=6)
            return resolve(subject)

        with patch.object(self.directory, "resolve", side_effect=delayed):
            with self.assertRaisesRegex(queue.QueueConflict, "provider_receipt_unverified"):
                self.record(lease, event)
        self.assertTrue(advanced)
        self.assertEqual(ProviderReceipt.objects.count(), 0)
        self.assertEqual(ProviderSignatureEvidence.objects.count(), 0)
        self.assertEqual(DeliveryIntent.objects.get(pk=lease.intent_key).state, "LEASED")
        self.assertEqual(before, list(DeliveryAuditEvent.objects.values()))
        queue.verify_audit_chain()

    def test_revocation_during_final_case_identity_check_cannot_commit_provider_receipt(self):
        self.approve()
        self.stage()
        lease = self.reserve()
        event = self.event(lease)
        before = list(DeliveryAuditEvent.objects.values())
        revoked = set()
        self.directory.projection_epoch = lambda: repr((
            self.directory.epoch, self.directory.role, sorted(self.directory.refs),
        ))
        self.channel_verifier = self.verifier(is_key_revoked=lambda key: key in revoked)
        resolve = self.directory.resolve

        def changed(subject):
            if ProviderReceipt.objects.filter(pk=event.receipt_reference).exists():
                revoked.add(event.key_id)
            return resolve(subject)

        with patch.object(self.directory, "resolve", side_effect=changed):
            with self.assertRaisesRegex(queue.QueueConflict, "provider_receipt_unverified"):
                self.record(lease, event)
        self.assertIn(event.key_id, revoked)
        self.assertEqual(ProviderReceipt.objects.count(), 0)
        self.assertEqual(ProviderSignatureEvidence.objects.count(), 0)
        self.assertEqual(DeliveryIntent.objects.get(pk=lease.intent_key).state, "LEASED")
        self.assertEqual(before, list(DeliveryAuditEvent.objects.values()))
        queue.verify_audit_chain()

    def test_final_provider_callback_cannot_outlive_case_identity_generation(self):
        self.approve()
        self.stage()
        lease = self.reserve()
        event = self.event(lease)
        self.directory.projection_epoch = lambda: repr((
            self.directory.epoch, self.directory.role, sorted(self.directory.refs),
        ))
        before = list(DeliveryAuditEvent.objects.values())
        final_identity_checked = False
        resolve = self.directory.resolve

        def directory_read(subject):
            nonlocal final_identity_checked
            if ProviderReceipt.objects.filter(pk=event.receipt_reference).exists():
                final_identity_checked = True
            return resolve(subject)

        def key_status(key):
            if final_identity_checked:
                self.directory.epoch = "changed-in-final-key-status"
            return False

        self.channel_verifier = self.verifier(is_key_revoked=key_status)
        with patch.object(self.directory, "resolve", side_effect=directory_read):
            with self.assertRaisesRegex(s.CaseConflict, "case_approver_identity_changed"):
                self.record(lease, event)
        self.assertEqual(self.directory.epoch, "changed-in-final-key-status")
        self.assertEqual(ProviderReceipt.objects.count(), 0)
        self.assertEqual(ProviderSignatureEvidence.objects.count(), 0)
        self.assertEqual(DeliveryIntent.objects.get(pk=lease.intent_key).state, "LEASED")
        self.assertEqual(before, list(DeliveryAuditEvent.objects.values()))
        queue.verify_audit_chain()

    def test_dynamic_provider_key_status_with_stable_identity_and_exact_replay(self):
        self.approve()
        self.stage()
        lease = self.reserve()
        event = self.event(lease)
        self.directory.projection_epoch = lambda: repr((
            self.directory.epoch, self.directory.role, sorted(self.directory.refs),
        ))
        self.channel_verifier = self.verifier(is_key_revoked=lambda key: False)
        result = self.record(lease, event)
        before = list(DeliveryAuditEvent.objects.values())
        self.assertEqual(self.record(lease, event), result)
        self.assertEqual(before, list(DeliveryAuditEvent.objects.values()))
        self.assertEqual(ProviderReceipt.objects.count(), 1)
        self.assertEqual(ProviderSignatureEvidence.objects.count(), 1)
        queue.verify_audit_chain()

    def test_dynamic_provider_key_status_without_identity_generation_fails_closed(self):
        self.approve()
        self.stage()
        lease = self.reserve()
        self.channel_verifier = self.verifier(is_key_revoked=lambda key: False)
        with self.assertRaisesRegex(s.CaseConflict, "answer_editor_identity_snapshot_required"):
            self.record(lease)
        self.assertEqual(ProviderReceipt.objects.count(), 0)
        self.assertEqual(DeliveryIntent.objects.get(pk=lease.intent_key).state, "LEASED")

    def test_scholarly_approval_and_explicit_split_required_before_return(self):
        with self.assertRaises(s.CaseConflict):
            self.request()
        self.approve()
        with self.assertRaises(ValueError):
            d.prepare_case_delivery(**self.staff(), max_chars=24, split=False)
        with self.assertRaises(queue.QueueConflict):
            self.stage(verify_receipt=lambda receipt: True)
        self.assertEqual(ApprovalClaim.objects.count(), 0)

    def test_wrong_signed_case_facts_answer_plan_or_mufti_cannot_stage(self):
        self.approve()
        request = self.request()
        for change in (
            {"case_key": "foreign-case"},
            {"source_digest": "a" * 64},
            {"reply_digest": "b" * 64},
            {"answer_sha256": "c" * 64},
            {"answer_revision": 2},
            {"plan_sha256": "d" * 64},
            {"approver_id": "another-mufti"},
            {"approver_role": "ORGANIZER_ADMIN"},
        ):
            with self.subTest(change=change), self.assertRaises((s.CaseConflict, InvalidPlan)):
                self.stage(receipt=self.receipt(request, **change))
        self.assertEqual(CaseDelivery.objects.count(), 0)
        self.assertEqual(ApprovalClaim.objects.count(), 0)

    def test_tampered_expired_or_revoked_mufti_signature_does_not_stage(self):
        self.approve()
        request = self.request()
        for receipt in (
            replace(self.receipt(request), signature_b64url="x" * 86),
            self.receipt(request, expires_at=(self.now - timedelta(seconds=1)).isoformat()),
        ):
            with self.assertRaises(InvalidPlan):
                self.stage(receipt=receipt)
        self.revoked = True
        with self.assertRaises(InvalidPlan):
            self.stage()
        self.assertEqual(DeliveryIntent.objects.count(), 0)

    def test_same_receipt_is_idempotent_and_replacement_is_rejected(self):
        self.approve()
        receipt = self.receipt(self.request())
        first = self.stage(receipt=receipt)
        before = list(DeliveryAuditEvent.objects.values())
        self.assertEqual(first, self.stage(receipt=receipt))
        self.assertEqual(before, list(DeliveryAuditEvent.objects.values()))
        with self.assertRaisesRegex(s.CaseConflict, "already_bound"):
            self.stage()
        self.assertEqual(ApprovalClaim.objects.count(), 1)
        self.assertEqual(CaseDelivery.objects.count(), 1)

    def test_bridge_failure_rolls_back_claim_manifest_context_and_audit(self):
        self.approve()
        with patch.object(
            CaseDelivery.objects, "create", side_effect=RuntimeError("synthetic-fault")
        ):
            with self.assertRaises(RuntimeError):
                self.stage()
        for model in (
            CaseDelivery,
            ApprovalClaim,
            DeliveryIntent,
            SignedDeliveryContext,
            DeliveryAuditEvent,
        ):
            self.assertEqual(model.objects.count(), 0)
        self.stage()

    def test_cross_case_signed_event_and_lease_are_rejected(self):
        b = self.intake("b")
        self.directory.refs = frozenset([self.a["public_ref"], b["public_ref"]])
        for case in (self.a, b):
            self.approve(case)
            self.stage(case)
        a_lease, b_lease = self.reserve(), self.reserve(b)
        with self.assertRaises(s.CaseConflict):
            self.record(a_lease, case=b)
        with self.assertRaises(queue.QueueConflict):
            self.record(b_lease, self.event(a_lease))
        with self.assertRaises(queue.QueueConflict):
            d.resolve_case_delivery_text(
                **self.staff(b),
                lease=a_lease,
                verify_receipt=self.approval_verifier,
            )
        self.assertEqual(ProviderReceipt.objects.count(), 0)

    def test_wrong_part_attempt_or_signature_never_records_evidence(self):
        self.approve()
        self.stage()
        lease = self.reserve()
        for event in (
            self.event(lease, part_digest="a" * 64),
            self.event(lease, attempt_sha256="b" * 64),
            replace(self.event(lease), signature_b64url="x" * 86),
        ):
            with self.assertRaises(queue.QueueConflict):
                self.record(lease, event)
        self.assertEqual(ProviderSignatureEvidence.objects.count(), 0)

    def test_followup_invalidates_old_plan_receipt_reservation_and_projection(self):
        approved = self.approve()
        receipt = self.receipt(self.request())
        self.stage(receipt=receipt)
        lease = self.reserve()
        s.add_followup(
            token=self.a["token"],
            text="واقعة جديدة اصطناعية",
            expected_revision=approved["revision"],
            synthetic_fixtures_only=True,
        )
        for operation in (
            lambda: self.stage(receipt=receipt),
            self.reserve,
            lambda: self.record(lease),
            lambda: d.resolve_case_delivery_text(
                **self.staff(),
                lease=lease,
                verify_receipt=self.approval_verifier,
            ),
        ):
            with self.assertRaises(s.CaseConflict):
                operation()
        self.assertFalse(self.status()["delivery_verified"])
        self.assertEqual(CaseDelivery.objects.count(), 1)
        self.approve()
        with self.assertRaises(InvalidPlan):
            self.stage(receipt=receipt)
        self.stage()
        self.assertEqual(CaseDelivery.objects.count(), 2)
        with self.assertRaises(s.CaseConflict):
            self.record(lease)
        self.deliver()
        self.assertTrue(self.status()["delivery_verified"])

    def test_new_answer_or_clarification_hides_previous_complete_evidence(self):
        self.approve()
        self.stage()
        self.deliver()
        self.assertTrue(self.status()["delivery_verified"])
        current = s.read_case(**self.staff())
        s.request_clarification(
            **self.staff(),
            text="استيضاح اصطناعي",
            expected_revision=current["revision"],
            expected_evidence_version=current["evidence_version"],
        )
        self.assertFalse(self.status()["delivery_verified"])
        self.approve()
        self.assertEqual(self.status()["delivery_status"], "NOT_STAGED")
        self.assertFalse(self.status()["delivery_verified"])

    def test_unsigned_legacy_callbacks_do_not_count_as_delivery_proof(self):
        self.approve()
        self.stage()
        while lease := self.reserve():
            queue.record_receipt(
                lease=lease,
                receipt_reference="legacy-" + secrets.token_hex(8),
                provider_message_id="legacy-message",
                reported="DELIVERED",
                verify_provider_receipt=lambda _: True,
            )
        self.assertFalse(self.status()["delivery_verified"])
        self.assertEqual(self.status()["delivery_status"], "PROVIDER_EVIDENCE_INCOMPLETE")

    def test_missing_revoked_or_unavailable_provider_verifier_fails_closed(self):
        self.approve()
        self.stage()
        self.deliver()
        self.assertTrue(self.status()["delivery_verified"])
        for verifier in (
            None,
            lambda _: True,
            self.verifier(revoked_key_ids=frozenset({"channel-key"})),
            self.verifier(is_key_revoked=lambda _: (_ for _ in ()).throw(RuntimeError())),
        ):
            with self.subTest(verifier=type(verifier).__name__):
                self.assertFalse(self.status(verifier=verifier)["delivery_verified"])

    def test_scoped_identity_and_epoch_required_for_preparation_and_reservation(self):
        self.approve()
        self.stage()
        for directory in (
            TestDirectory(["foreign-case"]),
            TestDirectory([self.a["public_ref"]], role="ORGANIZER_ADMIN"),
            TestDirectory([self.a["public_ref"]], epoch="epoch-2"),
        ):
            with self.assertRaises(s.CaseConflict):
                d.prepare_case_delivery(**self.staff(provider=directory))
            with self.assertRaises(s.CaseConflict):
                self.reserve(provider=directory)
        with self.assertRaises(queue.QueueConflict):
            self.reserve(verify_worker=lambda *_: False)
        self.revoked = True
        with self.assertRaises(queue.QueueConflict):
            self.reserve()
        self.assertFalse(DeliveryIntent.objects.exclude(state="STAGED").exists())

    def test_access_rotation_revocation_and_expiry_do_not_leak_proof(self):
        self.approve()
        self.stage()
        self.deliver()
        rotated = s.rotate_access(**self.staff(), requester_id="requester-a")
        with self.assertRaises(s.CaseConflict):
            self.status()
        self.a["token"] = rotated["token"]
        self.assertTrue(self.status()["delivery_verified"])
        with patch.object(s.timezone, "now", return_value=timezone.now() + timedelta(days=8)):
            with self.assertRaises(s.CaseConflict):
                self.status()
        s.revoke_access(**self.staff(), requester_id="requester-a")
        with self.assertRaises(s.CaseConflict):
            self.status()

    def test_bridge_is_immutable_and_database_rejects_cross_case_binding(self):
        self.approve()
        self.stage()
        b = self.intake("b")
        self.directory.refs |= frozenset([b["public_ref"]])
        self.approve(b)
        b_decision = CaseDecision.objects.get(case_id=b["case_id"])
        for action in (
            lambda: CaseDelivery.objects.update(max_chars=50),
            lambda: CaseDelivery.objects.all().delete(),
            lambda: CaseDelivery.objects.create(
                decision=b_decision,
                approval=ApprovalClaim.objects.get(),
                max_chars=24,
                split=True,
            ),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                action()
        self.assertEqual(CaseDelivery.objects.count(), 1)

    def test_concurrent_duplicate_staging_creates_one_binding_and_manifest(self):
        self.approve()
        receipt = self.receipt(self.request())

        def stage(_):
            connections.close_all()
            try:
                return self.stage(receipt=receipt)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(stage, range(2)))
        self.assertEqual(results[0], results[1])
        self.assertEqual(CaseDelivery.objects.count(), 1)
        self.assertEqual(ApprovalClaim.objects.count(), 1)

    def test_guard_probe_cleanup_waits_for_real_backend_exit_but_never_drops_active_database(self):
        from time import sleep
        from uuid import uuid4

        import psycopg
        from psycopg import sql

        from apps.intake_workflow import guards
        from tests.casework.forward_migration_probe import (
            maintenance_drop_budget,
            read_database_identity,
            wait_for_probe_database_idle,
        )

        parent = guards.require_owned_database(synthetic_fixtures_only=True)
        identity = read_database_identity()
        self.assertEqual((identity["database"], identity["oid"]), (parent.database_name, parent.database_oid))
        name = "wave7_synthetic_probe_" + uuid4().hex[:12]

        def probe_identity(cursor):
            cursor.execute(
                "SELECT oid::bigint, pg_get_userbyid(datdba) FROM pg_database WHERE datname=%s",
                [name],
            )
            return cursor.fetchone()

        child = None
        with connection.cursor() as cursor:
            self.assertIsNone(probe_identity(cursor))
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            created = probe_identity(cursor)
        self.assertIsNotNone(created)
        oid, owner = created
        self.assertEqual(owner, identity["role"])
        self.assertNotEqual(oid, parent.database_oid)
        try:
            # Actual native backend, with no writes or fixture data in the child.
            child = psycopg.connect(
                dbname=name, user=identity["role"], host=identity["client_host"],
                port=identity["client_port"], connect_timeout=3, autocommit=True,
            )
            with child.cursor() as child_cursor:
                child_cursor.execute("SELECT current_database()")
                self.assertEqual(child_cursor.fetchone()[0], name)
            with connection.cursor() as cursor:
                for wrong in ((oid + 1, owner), (oid, "unexpected-owner")):
                    with self.assertRaisesRegex(AssertionError, "historical_probe_database_identity_changed"):
                        wait_for_probe_database_idle(cursor, name=name, expected=wrong, timeout=0)
                # Exercise the real positive deadline with the backend held
                # throughout, not only the immediate timeout branch.
                with patch("tests.casework.forward_migration_probe.sleep", wraps=sleep) as poll_sleep:
                    with self.assertRaisesRegex(AssertionError, "historical_probe_database_not_idle"):
                        wait_for_probe_database_idle(cursor, name=name, expected=created, timeout=0.15)
                self.assertGreater(poll_sleep.call_count, 0)
                # Active session was neither cancelled nor force-dropped.
                self.assertEqual(probe_identity(cursor), created)
                with child.cursor() as child_cursor:
                    child_cursor.execute("SELECT 1")
                    self.assertEqual(child_cursor.fetchone()[0], 1)

                natural_exit = Event()

                def release_backend_then_poll(delay):
                    if not natural_exit.is_set():
                        child.close()
                        natural_exit.set()
                    sleep(delay)

                # The first real activity read observes the open backend. The
                # connection exits only when the bounded poll releases it, so
                # the old one-shot cleanup assertion deterministically fails.
                with patch("tests.casework.forward_migration_probe.sleep", side_effect=release_backend_then_poll):
                    wait_for_probe_database_idle(cursor, name=name, expected=created)
                self.assertTrue(natural_exit.is_set())
                cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE datid=%s", [oid])
                self.assertEqual(cursor.fetchone()[0], 0)
        finally:
            if child is not None:
                child.close()
            self.assertEqual(guards.require_owned_database(synthetic_fixtures_only=True), parent)
            self.assertEqual(read_database_identity(), identity)
            with connection.cursor() as cursor:
                self.assertEqual(probe_identity(cursor), created)
                # Only the just-created DB, no FORCE; PostgreSQL refuses to
                # drop a live backend even if the regression fails.
                with maintenance_drop_budget(cursor):
                    cursor.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
                self.assertIsNone(probe_identity(cursor))


    def test_guard_migration_preserves_populated_bindings_and_signed_evidence(self):
        import json
        import os
        import subprocess
        import sys
        from pathlib import Path
        from uuid import uuid4

        from django.conf import settings
        from django.db.migrations.recorder import MigrationRecorder
        from psycopg import sql

        from apps.intake_workflow import guards
        from tests.casework.forward_migration_probe import (
            maintenance_drop_budget, read_database_identity, wait_for_probe_database_idle,
        )

        self.approve()
        self.stage()
        self.deliver()
        self.assertTrue(self.status()["delivery_verified"])
        parent = guards.require_synthetic_write(synthetic_fixtures_only=True)
        self.assertEqual(parent.database_name, settings.WAVE7_TEST_DATABASE_NAME)
        models = (CaseDelivery, ApprovalClaim, DeliveryIntent, ProviderReceipt, ProviderSignatureEvidence)
        before = [list(model.objects.order_by("pk").values()) for model in models]
        migrations_before = set(MigrationRecorder(connection).applied_migrations())
        # Same fixed synthetic role and server as the existing Foundation probe
        # and runner. Pin the exact newly-created DB OID before a child can write;
        # never reuse or force-drop an unknown/replaced/active database.
        identity = read_database_identity()
        self.assertEqual((identity["database"], identity["oid"]), (parent.database_name, parent.database_oid))
        name = "wave7_synthetic_probe_" + uuid4().hex[:12]

        def probe_identity(cursor):
            cursor.execute(
                "SELECT oid::bigint, pg_get_userbyid(datdba) FROM pg_database WHERE datname=%s",
                [name],
            )
            return cursor.fetchone()

        with connection.cursor() as cursor:
            self.assertIsNone(probe_identity(cursor))
            cursor.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            created = probe_identity(cursor)
        self.assertIsNotNone(created)
        oid, owner = created
        self.assertEqual(owner, identity["role"])
        self.assertNotEqual(oid, parent.database_oid)
        try:
            env = dict(
                os.environ, PGDATABASE=name, PGTESTDATABASE="test_" + name,
                PGHOST=identity["client_host"], PGPORT=str(identity["client_port"]),
                PGUSER=identity["role"],
                DJANGO_SETTINGS_MODULE="config.settings.casework_test",
            )
            expected = {**identity, "database": name, "oid": oid, "owner": owner}
            command = [sys.executable, "-m", "tests.casework.forward_migration_probe"]
            root = Path(__file__).resolve().parents[2]
            # A wrong OID or observed server endpoint must fail before the first write.
            for wrong in (
                {**expected, "oid": oid + 1},
                {**expected, "server_port": expected["server_port"] % 65535 + 1},
            ):
                rejected = subprocess.run(
                    [*command, settings.SETTINGS_MODULE], cwd=root, env=env,
                    input=json.dumps(wrong), capture_output=True, text=True, timeout=30,
                )
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("historical_probe_database_identity_mismatch", rejected.stderr)
            empty = subprocess.run(
                [*command, "--assert-empty"], cwd=root, env=env, input=json.dumps(expected),
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(empty.returncode, 0, empty.stderr)
            self.assertIn("HISTORICAL_PROBE_EMPTY_VERIFIED", empty.stdout)

            result = subprocess.run(
                [*command, settings.SETTINGS_MODULE], cwd=root, env=env,
                input=json.dumps(expected), capture_output=True, text=True,
                # Enclosing limit exceeds the 120+60 second nested bounds and
                # allows the bounded historical fixture and migration setup.
                timeout=420,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("HISTORICAL_FORWARD_EVIDENCE_VERIFIED", result.stdout)
        finally:
            self.assertEqual(guards.require_owned_database(synthetic_fixtures_only=True), parent)
            self.assertEqual(read_database_identity(), identity)
            with connection.cursor() as cursor:
                wait_for_probe_database_idle(cursor, name=name, expected=created)
                self.assertEqual(guards.require_owned_database(synthetic_fixtures_only=True), parent)
                self.assertEqual(read_database_identity(), identity)
                self.assertEqual(probe_identity(cursor), created)
                # Do not cancel sessions or use FORCE. Refuse on identity drift.
                with maintenance_drop_budget(cursor):
                    cursor.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
                self.assertIsNone(probe_identity(cursor))
        self.assertEqual(guards.require_owned_database(synthetic_fixtures_only=True), parent)
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in models])
        self.assertEqual(migrations_before, set(MigrationRecorder(connection).applied_migrations()))

        self.assertTrue(self.status()["delivery_verified"])
        with self.assertRaises(IntegrityError), transaction.atomic():
            CaseDelivery.objects.update(split=False)
        self.assertEqual(before, [list(model.objects.order_by("pk").values()) for model in models])

    def test_synthetic_ack_required_and_preparation_does_not_write(self):
        self.approve()
        before = list(DeliveryAuditEvent.objects.values())
        self.request()
        self.assertEqual(before, list(DeliveryAuditEvent.objects.values()))
        self.assertEqual(CaseDelivery.objects.count(), 0)
        with self.assertRaises(s.CaseConflict):
            d.prepare_case_delivery(**{**self.staff(), "synthetic_fixtures_only": False})
        with self.assertRaises(s.CaseConflict):
            d.requester_delivery_status(self.a["token"], verifier=self.channel_verifier)

    def test_queue_guard_rejects_arbitrary_transactions_and_expired_context(self):
        with transaction.atomic(), self.assertRaises(queue.QueueConflict):
            with queue.synthetic_queue_atomic():
                self.fail("unguarded caller transaction accepted")
        with queue.synthetic_queue_atomic():
            context = copy_context()
            queue._postgres_only()
        with self.assertRaisesRegex(queue.QueueConflict, "owned_queue_transaction_changed"):
            context.run(queue._postgres_only)
        with transaction.atomic(), self.assertRaises(queue.QueueConflict):
            queue._postgres_only()
        # A fresh service call must still perform its ordinary preflight.
        with patch.object(
            queue, "require_synthetic_write", side_effect=queue.SyntheticWriteDenied("TEST_DENIED")
        ):
            with self.assertRaises(queue.QueueConflict):
                self.request()

    def test_queue_unit_rechecks_configuration_and_connection_identity(self):
        import os

        with queue.synthetic_queue_atomic():
            with patch.dict(os.environ, {"FATWA_PRODUCTION": "1"}):
                with self.assertRaises(queue.QueueConflict):
                    queue._postgres_only()
            raw = connection.connection
            try:
                connection.connection = object()
                with self.assertRaisesRegex(queue.QueueConflict, "owned_queue_transaction_changed"):
                    queue._postgres_only()
            finally:
                connection.connection = raw

    def test_identity_epoch_changed_inside_commit_rejects_every_write(self):
        self.approve()
        receipt = self.receipt(self.request())
        original = self.directory.resolve
        calls = 0

        def changed(subject):
            nonlocal calls
            calls += 1
            if calls >= 3:
                self.directory.epoch = "epoch-revoked"
            return original(subject)

        with patch.object(self.directory, "resolve", side_effect=changed):
            with self.assertRaises(queue.QueueConflict):
                self.stage(receipt=receipt)
        self.assertEqual(ApprovalClaim.objects.count(), 0)
        self.assertEqual(CaseDelivery.objects.count(), 0)

    def test_staging_waits_for_followup_then_rejects_the_old_approval(self):
        approved = self.approve()
        receipt = self.receipt(self.request())
        followup_locked, staging_started, release = Event(), Event(), Event()
        original_event = s._event
        backend = {}

        def held_event(case, action, *args, **kwargs):
            result = original_event(case, action, *args, **kwargs)
            if action == "FOLLOWUP":
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    backend["followup"] = cursor.fetchone()[0]
                followup_locked.set()
                if not release.wait(20):
                    raise RuntimeError("synthetic-race-timeout")
            return result

        def followup():
            connections.close_all()
            try:
                return s.add_followup(
                    token=self.a["token"],
                    text="واقعة متزامنة اصطناعية",
                    expected_revision=approved["revision"],
                    synthetic_fixtures_only=True,
                )
            finally:
                connections.close_all()

        def stage():
            connections.close_all()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    backend["staging"] = cursor.fetchone()[0]
                staging_started.set()
                return self.stage(receipt=receipt)
            finally:
                connections.close_all()

        with (
            patch.object(s, "_event", side_effect=held_event),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            first = pool.submit(followup)
            try:
                self.assertTrue(followup_locked.wait(10))
                second = pool.submit(stage)
                self.assertTrue(staging_started.wait(10))
                # Dependency locking can correctly block before the first
                # identity callback. Observe the actual PostgreSQL blocker,
                # rather than requiring an obsolete callback ordering.
                deadline = monotonic() + 5
                blockers = []
                while monotonic() < deadline:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_blocking_pids(%s)", [backend["staging"]])
                        blockers = cursor.fetchone()[0]
                    if backend["followup"] in blockers:
                        break
                    if second.done():
                        second.result()
                        self.fail("staging completed while followup held its canonical lock")
                    release.wait(0.02)
                self.assertIn(backend["followup"], blockers)
                self.assertFalse(second.done())
            finally:
                release.set()
            self.assertEqual(first.result(timeout=10)["status"], "UNDER_REVIEW")
            with self.assertRaises(s.CaseConflict):
                second.result(timeout=10)
        self.assertEqual(ApprovalClaim.objects.count(), 0)
        self.assertEqual(CaseDelivery.objects.count(), 0)

    def test_historical_signature_stays_verifiable_without_resend_or_read_claim(self):
        self.approve()
        self.stage()
        self.deliver()
        before = list(ProviderSignatureEvidence.objects.order_by("pk").values())
        self.now += timedelta(days=1)
        self.assertTrue(self.status()["delivery_verified"])
        self.assertFalse(self.status()["read_confirmed"])
        self.assertEqual(before, list(ProviderSignatureEvidence.objects.order_by("pk").values()))

    def test_epoch_change_during_signature_verification_rolls_back_staging(self):
        self.approve()
        receipt = self.receipt(self.request())
        original = self.approval_verifier._identity_lookup

        def revoke_epoch(subject):
            self.directory.epoch = "epoch-changed-during-signature"
            return original(subject)

        with patch.object(self.approval_verifier, "_identity_lookup", side_effect=revoke_epoch):
            with self.assertRaises((queue.QueueConflict, s.CaseConflict)):
                self.stage(receipt=receipt)
        self.assertEqual(ApprovalClaim.objects.count(), 0)
        self.assertEqual(CaseDelivery.objects.count(), 0)

    def test_provider_audit_failure_rolls_back_receipt_and_case_projection(self):
        self.approve()
        self.stage()
        lease = self.reserve()
        before = list(DeliveryAuditEvent.objects.order_by("pk").values())
        with patch.object(queue, "_audit", side_effect=RuntimeError("synthetic-audit-failure")):
            with self.assertRaises(RuntimeError):
                self.record(lease)
        self.assertEqual(ProviderReceipt.objects.count(), 0)
        self.assertEqual(ProviderSignatureEvidence.objects.count(), 0)
        self.assertEqual(before, list(DeliveryAuditEvent.objects.order_by("pk").values()))
        self.assertFalse(self.status()["delivery_verified"])
        self.assertEqual(DeliveryIntent.objects.get(pk=lease.intent_key).state, "LEASED")
