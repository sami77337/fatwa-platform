"""Child-only synthetic historical delivery fixture and forward verification.

The historical schema does not contain answer_media (which depends on 0004).
Use historical ORM only for its two historical fixture rows; use the real case
intake, draft, signed queue adapter and provider verifier for the rest.
"""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import asdict
from time import monotonic, sleep
from unittest import TestCase

import django
from django.core.management import call_command
from django.db import IntegrityError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder


def read_database_identity():
    """Read-only identity check using the original synthetic connection contract."""
    from ipaddress import ip_address

    from django.conf import settings

    from apps.intake_workflow.contracts import DATABASE_ROLE
    from apps.intake_workflow.guards import validate_write_configuration

    target = validate_write_configuration(synthetic_fixtures_only=True)
    configured = settings.DATABASES[target.using]
    client_host, client_port = configured["HOST"], int(configured["PORT"])
    check = TestCase()
    check.assertEqual(client_host, "127.0.0.1")
    check.assertEqual(connection.settings_dict["HOST"], client_host)
    check.assertEqual(int(connection.settings_dict["PORT"]), client_port)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_database(), current_user, current_setting('server_version_num')::int, "
            "d.oid::bigint, pg_get_userbyid(d.datdba), host(inet_server_addr()), inet_server_port() "
            "FROM pg_database d WHERE d.datname=current_database()"
        )
        row = cursor.fetchone()
    check.assertIsNotNone(row)
    name, role, version, oid, owner, server_host, server_port = row
    check.assertEqual(name, target.database_name)
    check.assertEqual((role, owner), (DATABASE_ROLE, DATABASE_ROLE))
    # Docker port mappings and loopback proxies can expose a different
    # server-side address/port. Pin both observed values without redirecting
    # the child away from the original guarded loopback client endpoint.
    address = ip_address(server_host)
    check.assertTrue((address.is_loopback or address.is_private) and not address.is_unspecified)
    check.assertTrue(type(server_port) is int and 1 <= server_port <= 65535)
    check.assertIn(version // 10000, (17, 18))
    return dict(
        database=name, role=role, version=version, oid=oid, owner=owner,
        client_host=client_host, client_port=client_port,
        server_host=server_host, server_port=server_port,
    )



def wait_for_probe_database_idle(cursor, *, name, expected, timeout=5.0):
    """Require natural backend exit for the exact owned probe, never cancel or force.

    A child process exiting does not synchronize PostgreSQL's backend exit or
    stats visibility. Refresh the snapshot on each bounded attempt and pin BOTH
    the database OID and owner every time, including the final zero count.
    """
    deadline = monotonic() + timeout
    while True:
        cursor.execute("SELECT pg_stat_clear_snapshot()")
        cursor.execute(
            "SELECT d.oid::bigint, pg_get_userbyid(d.datdba), "
            "(SELECT count(*) FROM pg_stat_activity a WHERE a.datid=d.oid) "
            "FROM pg_database d WHERE d.datname=%s",
            [name],
        )
        observed = cursor.fetchone()
        if observed is None or observed[:2] != expected:
            raise AssertionError("historical_probe_database_identity_changed")
        if observed[2] == 0:
            return
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise AssertionError(f"historical_probe_database_not_idle: {observed[2]} backend(s)")
        sleep(min(0.05, remaining))


@contextmanager
def maintenance_drop_budget(cursor):
    """Bound only the invocation's maintenance DROP, matching the Wave7 runner."""
    cursor.execute("SHOW statement_timeout")
    previous_timeout = cursor.fetchone()[0]
    try:
        cursor.execute("SELECT set_config('statement_timeout', %s, false)", ["30s"])
        yield
    finally:
        cursor.execute("SELECT set_config('statement_timeout', %s, false)", [previous_timeout])


def verify_forward(current_profile):
    from apps.casework import delivery as d
    from apps.casework import services as s
    from apps.casework.models import CaseDecision, CaseDelivery
    from apps.delivery_planner.planner import Capabilities
    from apps.delivery_planner.trusted_identity import canonical_plan_sha256
    from apps.delivery_queue import approval_adapter as adapter
    from apps.delivery_queue.models import (
        ApprovalClaim,
        DeliveryAttempt,
        DeliveryAuditEvent,
        DeliveryAuditHead,
        DeliveryIntent,
        ProviderReceipt,
        ProviderSignatureEvidence,
        SignedDeliveryContext,
    )
    from apps.delivery_queue.signed_provider_receipts import record_signed_provider_event
    from apps.intake_workflow.guards import (
        initialize_synthetic_database,
        require_owned_database,
        require_synthetic_write,
    )
    from tests.casework.delivery_fixtures import CaseDeliveryFixture

    check = TestCase()
    expected_identity = json.load(sys.stdin)
    if read_database_identity() != expected_identity:
        raise AssertionError("historical_probe_database_identity_mismatch")
    db_name = os.environ["PGDATABASE"]
    check.assertTrue(db_name.startswith("wave7_synthetic_probe_"))
    check.assertEqual(os.environ["PGTESTDATABASE"], "test_" + db_name)
    owned = initialize_synthetic_database(synthetic_fixtures_only=True)
    check.assertEqual(
        (owned.database_name, owned.database_oid), (db_name, expected_identity["oid"])
    )
    call_command("migrate", "intake_workflow", interactive=False, verbosity=0)
    call_command("migrate", "casework", "0003", interactive=False, verbosity=0)
    check.assertEqual(require_synthetic_write(synthetic_fixtures_only=True), owned)
    executor = MigrationExecutor(connection)
    check.assertIn(("casework", "0003_case_delivery"), executor.loader.applied_migrations)
    check.assertNotIn(("casework", "0004_case_delivery_guards"), executor.loader.applied_migrations)
    check.assertNotIn("answer_media_answermanifest", connection.introspection.table_names())
    old_apps = executor.loader.project_state([("casework", "0003_case_delivery")]).apps
    old_decision = old_apps.get_model("casework", "CaseDecision")
    old_delivery = old_apps.get_model("casework", "CaseDelivery")

    fixture = CaseDeliveryFixture()
    fixture.setUp()
    args = fixture.staff()
    draft = s.read_case(**args)
    draft = s.save_answer(
        **args,
        text="  \u062c\u0648\u0627\u0628 \u0628\u0634\u0631\u064a \u0627\u0635\u0637\u0646\u0627\u0639\u064a.\n\u062a\u0641\u0635\u064a\u0644 \u0645\u062d\u0641\u0648\u0638 \u062d\u0631\u0641\u064a\u064b\u0627.  ",
        expected_revision=draft["revision"],
        expected_evidence_version=draft["evidence_version"],
    )
    # Historical synthetic fixture only: current record_decision requires the
    # later answer_media schema. Keep actual owned/scoped identity context and
    # the canonical event, with the historical model's exact decision fields.
    with s._staff_case(
        args["case_id"],
        args["subject_id"],
        args["provider"],
        True,
        expected_revision=draft["revision"],
        expected_evidence_version=draft["evidence_version"],
    ) as (case, identity):
        answer = case.answers.get(revision=case.answer_revision)
        old = old_decision.objects.create(
            case_id=case.pk,
            answer_id=answer.pk,
            evidence_version=case.evidence_version,
            action="APPROVE",
            note="",
            subject_id=identity.subject_id,
            provider_id=args["provider"].provider_id,
            auth_epoch=identity.auth_epoch,
        )
        decision = CaseDecision.objects.get(pk=old.pk)
        case.stage, case.approved_answer = "ANSWERED", answer
        s._event(case, "APPROVE", identity.subject_id, answer=answer, decision=decision)

    # Current case delivery preparation also requires answer_media. Construct
    # the identical text-only historical plan with the existing signing adapter.
    with d._staff_case(args["case_id"], args["subject_id"], args["provider"], True) as (
        case,
        identity,
    ):
        decision, answer, evidence = d._current(case)
        d._approver(decision, identity, args["provider"])
        check.assertEqual(s._delivery_origin_for_locked_case(case)["channel"].lower(), "website")
        prepared = adapter.prepare_text_return(
            title="",
            body=answer.text,
            evidence=evidence,
            source_peer_key="case-origin:"
            + d._hash(
                [
                    str(case.pk),
                    case.requester_id,
                    case.source.channel,
                    case.source.source_event_id,
                ]
            ),
            capabilities=Capabilities(d.CHANNEL, d.PROFILE, frozenset({"text"}), 24, True),
            explicit_human_choice=True,
        )
        receipt = fixture.receipt(
            {
                "evidence": asdict(evidence),
                "plan_sha256": canonical_plan_sha256(prepared.plan),
            }
        )
        current = d._evidence_reader(case, decision, args["provider"], args["subject_id"])
        rows = adapter.commit_signed_approved_plan(
            receipt=receipt,
            evidence=evidence,
            plan=prepared.plan,
            verify_receipt=fixture.approval_verifier,
            read_current_evidence=current,
        )
        current(case.public_ref)
        old_delivery.objects.create(
            decision_id=decision.pk,
            approval_id=receipt.receipt_id,
            max_chars=24,
            split=True,
        )
        check.assertGreater(len(rows), 1)
        check.assertTrue(all(row.state == "STAGED" for row in rows))
    expected_parts = len(rows)
    # Real queue lease and separately signed provider event; no transport.
    for _ in range(expected_parts + 1):
        with d._staff_case(args["case_id"], args["subject_id"], args["provider"], True) as (
            case,
            identity,
        ):
            decision, _, _ = d._current(case)
            d._approver(decision, identity, args["provider"])
            current = d._evidence_reader(case, decision, args["provider"], args["subject_id"])
            claim = ApprovalClaim.objects.get(pk=receipt.receipt_id)
            lease = adapter.reserve_signed_plan(
                plan_fingerprint=claim.plan_fingerprint,
                worker_id="synthetic-worker",
                verify_worker=lambda worker, plan: worker == "synthetic-worker",
                verify_receipt=fixture.approval_verifier,
                read_current_evidence=current,
            )
            if lease is None:
                break
            record_signed_provider_event(
                lease=lease, event=fixture.event(lease), verifier=fixture.channel_verifier
            )
            current(case.public_ref)
    else:
        check.fail("synthetic delivery did not exhaust its bounded leases")

    models = (
        CaseDelivery,
        ApprovalClaim,
        DeliveryIntent,
        ProviderReceipt,
        ProviderSignatureEvidence,
        SignedDeliveryContext,
        DeliveryAttempt,
        DeliveryAuditHead,
        DeliveryAuditEvent,
        CaseDecision,
    )

    def snapshot():
        return [list(model.objects.order_by("pk").values()) for model in models]

    before = snapshot()
    check.assertTrue(all(before))
    check.assertEqual(
        [len(rows) for rows in before[:5]], [1, 1, expected_parts, expected_parts, expected_parts]
    )
    check.assertEqual(require_owned_database(synthetic_fixtures_only=True), owned)
    historical_plan = MigrationExecutor(connection)
    target = ("casework", "0004_case_delivery_guards")
    check.assertEqual(
        [
            (migration.app_label, migration.name, backwards)
            for migration, backwards in historical_plan.migration_plan([target])
        ],
        [(*target, False)],
    )
    migrations_before = set(MigrationRecorder(connection).applied_migrations())
    check.assertNotIn(
        ("research_workspace", "0003_approved_fatwa_resource_kind"), migrations_before
    )
    call_command("migrate", "casework", "0004", interactive=False, verbosity=0)
    check.assertEqual(
        set(MigrationRecorder(connection).applied_migrations()), migrations_before | {target}
    )
    check.assertEqual(before, snapshot())
    with check.assertRaises(IntegrityError), transaction.atomic():
        CaseDelivery.objects.update(split=False)
    check.assertEqual(before, snapshot())

    # Switch to the actual enclosing test composition only in a fresh process.
    # Never reverse the shared graph or the forward-only collection migration.
    env = dict(os.environ, DJANGO_SETTINGS_MODULE=current_profile)
    result = subprocess.run(
        [sys.executable, "-m", "tests.casework.forward_migration_probe", "--forward-current"],
        env=env,
        input=json.dumps(expected_identity),
        capture_output=True,
        text=True,
        timeout=120,
    )
    check.assertEqual(result.returncode, 0, result.stderr)
    check.assertIn("FULL_FORWARD_PLAN_VERIFIED", result.stdout)
    connection.close()
    check.assertEqual(require_owned_database(synthetic_fixtures_only=True), owned)
    check.assertEqual(before, snapshot())

    payload = json.dumps(
        {
            "token": fixture.a["token"],
            "public_key": fixture.channel_key.public_key().public_bytes_raw().hex(),
            "clock": fixture.now.isoformat(),
            "parts": expected_parts,
            "identity": expected_identity,
        }
    )
    result = subprocess.run(
        [sys.executable, "-m", "tests.casework.forward_migration_probe", "--verify-current"],
        env=env,
        input=payload,
        text=True,
        capture_output=True,
        timeout=60,
    )
    check.assertEqual(result.returncode, 0, result.stderr)
    check.assertIn("CURRENT_NATIVE_PROVIDER_STATUS_VERIFIED", result.stdout)
    check.assertEqual(before, snapshot())

    with check.assertRaises(IntegrityError), transaction.atomic():
        CaseDelivery.objects.update(split=False)
    check.assertEqual(before, snapshot())
    print("HISTORICAL_FORWARD_EVIDENCE_VERIFIED")


def assert_empty():
    check = TestCase()
    check.assertEqual(read_database_identity(), json.load(sys.stdin))
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('public.wave7_synthetic_ownership')")
        check.assertIsNone(cursor.fetchone()[0])
    check.assertEqual(connection.introspection.table_names(), [])
    print("HISTORICAL_PROBE_EMPTY_VERIFIED")


def forward_current():
    """Verify the enclosing composition's complete forward-only plan on the exact child DB."""
    from apps.intake_workflow.guards import require_owned_database

    check = TestCase()
    data = json.load(sys.stdin)
    check.assertEqual(read_database_identity(), data)
    owned = require_owned_database(synthetic_fixtures_only=True)
    check.assertEqual((owned.database_name, owned.database_oid), (data["database"], data["oid"]))
    executor = MigrationExecutor(connection)
    before = set(MigrationRecorder(connection).applied_migrations())
    research = ("research_workspace", "0003_approved_fatwa_resource_kind")
    check.assertNotIn(research, before)
    targets = executor.loader.graph.leaf_nodes()
    plan = executor.migration_plan(targets)
    check.assertFalse(any(backwards for _, backwards in plan))
    planned = {(migration.app_label, migration.name) for migration, _ in plan}
    if research in executor.loader.graph.nodes:
        check.assertIn(research, planned)
        (operation,) = executor.loader.graph.nodes[research].operations
        check.assertFalse(operation.reversible)
    call_command("migrate", interactive=False, verbosity=0)
    check.assertEqual(require_owned_database(synthetic_fixtures_only=True), owned)
    check.assertEqual(set(MigrationRecorder(connection).applied_migrations()), before | planned)
    executor = MigrationExecutor(connection)
    check.assertFalse(executor.migration_plan(executor.loader.graph.leaf_nodes()))
    print("FULL_FORWARD_PLAN_VERIFIED")


def verify_current():
    from datetime import datetime

    from apps.casework import delivery as d
    from apps.delivery_queue.signed_provider_receipts import Ed25519ProviderEventVerifier
    from apps.intake_workflow.guards import require_owned_database

    check = TestCase()
    data = json.load(sys.stdin)
    expected_identity = data["identity"]
    check.assertEqual(read_database_identity(), expected_identity)
    owned = require_owned_database(synthetic_fixtures_only=True)
    check.assertEqual(
        (owned.database_name, owned.database_oid),
        (expected_identity["database"], expected_identity["oid"]),
    )
    executor = MigrationExecutor(connection)
    check.assertFalse(executor.migration_plan(executor.loader.graph.leaf_nodes()))
    verifier = Ed25519ProviderEventVerifier(
        issuer="synthetic-channel",
        audience="synthetic-case-delivery",
        provider=d.CHANNEL,
        trusted_public_keys={"channel-key": bytes.fromhex(data["public_key"])},
        clock=lambda: datetime.fromisoformat(data["clock"]),
    )
    status = d.requester_delivery_status(
        data["token"], synthetic_fixtures_only=True, verifier=verifier
    )
    check.assertTrue(status["delivery_verified"])
    check.assertFalse(status["read_confirmed"])
    check.assertEqual(status["delivery_status"], "PROVIDER_REPORTED_DELIVERY_VERIFIED")
    check.assertEqual(status["verified_parts"], data["parts"])
    check.assertEqual(status["expected_parts"], data["parts"])
    print("CURRENT_NATIVE_PROVIDER_STATUS_VERIFIED")


if __name__ == "__main__":
    django.setup()
    try:
        if sys.argv[1:] == ["--assert-empty"]:
            assert_empty()
        elif sys.argv[1:] == ["--forward-current"]:
            forward_current()
        elif sys.argv[1:] == ["--verify-current"]:
            verify_current()
        elif len(sys.argv) == 2:
            verify_forward(sys.argv[1])
        else:
            raise RuntimeError("expected an enclosing test profile")
    finally:
        # Explicitly release every child connection even on identity rejection.
        # The parent still independently checks database identity and idleness.
        connections.close_all()
