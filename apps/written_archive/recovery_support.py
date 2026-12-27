"""Synthetic exact ZIP recovery adapter; no current identity or grant restored from DB."""
from dataclasses import replace

from django.db import IntegrityError, transaction
from django.test import override_settings

from apps.casework import services as cases
from . import services, review
from .models import ArchiveBatch, ArchiveRecord, ArchiveReviewEvent
from .test_review import ReviewAuthority
from .test_support import A, configured, example

TABLES = (ArchiveBatch._meta.db_table, ArchiveRecord._meta.db_table, ArchiveReviewEvent._meta.db_table)
FUNCTIONS = ("wa_batch_guard()", "wa_record_guard()", "wa_batch_complete()", "wa_review_guard()")
TRIGGERS = ("wa_batch_guard", "wa_record_guard", "wa_batch_complete", "wa_review_guard")
DENIAL_CHECKS = {
    "store_disabled": 1,
    "missing_store_authority": 1,
    "inactive_current_identity": 1,
    "foreign_namespace": 1,
    "revoked_archive_read": 1,
    "incomplete_current_scan": 1,
    "missing_review_authority": 1,
    "revoked_review_history": 1,
}


def _pins(batch_id):
    batch = ArchiveBatch.objects.get(pk=batch_id)
    return {
        "raw_hex": bytes(batch.raw).hex(),
        "raw_sha256": batch.raw_sha256,
        "preview_sha256": batch.preview_sha256,
        "scan_sha256": batch.scan_sha256,
        "receipt_digest": batch.digest,
        "review_events": [review._result(event) for event in ArchiveReviewEvent.objects.filter(
            record__batch=batch).order_by("record_id", "sequence")],
        "record_rows": [
            {"id": str(row.id), "ordinal": row.ordinal, "source_row_id": row.source_row_id,
             "record_sha256": row.record_sha256, "namespace": row.namespace}
            for row in batch.records.order_by("ordinal")
        ],
    }


def populate():
    manifest, _, raw = example()
    with configured() as (common, _, __):
        receipt = services.stage(**common, namespace=A, raw=raw)
        actual = services.read_batch(**common, namespace=A, producer_batch_id=manifest["batch_id"])
        assert actual["receipt"] == receipt
        assert len(actual["preview"]["records"]) == 2
        assert actual["preview"]["source_rights_verified"] is False
        row = ArchiveRecord.objects.get(batch_id=receipt["id"], source_row_id="000001")
        exact = {
            "namespace": A, "producer_batch_id": manifest["batch_id"],
            "source_row_id": row.source_row_id, "receipt_digest": receipt["receipt_digest"],
            "record_sha256": row.record_sha256,
        }
        with override_settings(FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED=True,
                               FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY=ReviewAuthority()):
            event = review.append_review(**{**common, "subject_id": "operator"}, **exact,
                                         kind="TECHNICAL", finding="ISSUE_NOTED", previous_digest="")
        pins = _pins(receipt["id"])
        assert pins["review_events"] == [event]
        assert pins["raw_hex"] == raw.hex()
        return {
            "receipt": receipt, "namespace": A, "producer_batch_id": manifest["batch_id"],
            "expected": actual, "pins": pins, "review_exact": exact, "review_history": [event],
        }


def verify_restored(pins):
    batch_id = pins["receipt"]["id"]
    before = _pins(batch_id)
    assert before == pins["pins"]
    checks = dict.fromkeys(DENIAL_CHECKS, 0)
    # New independent trusted synthetic service reader. No cookie, prior grant,
    # auth secret or permission context is recovered from the archive rows.
    with configured() as (common, authority, scanner):
        def read(namespace=pins["namespace"]):
            return services.read_batch(**common, namespace=namespace,
                                       producer_batch_id=pins["producer_batch_id"])

        def deny(name, call=read):
            try:
                call()
            except cases.CaseConflict:
                checks[name] += 1
            else:
                raise AssertionError("written archive restored a current grant: " + name)

        def positive():
            assert read() == pins["expected"]
            actual = services.read_record(**common, namespace=pins["namespace"],
                                          source_row_id="000002")
            assert actual["record"] == pins["expected"]["preview"]["records"][1]
            assert actual["scientific_approval"] is False
            assert actual["publication_authorized"] is False
            assert actual["source_rights_verified"] is False

        positive()
        with override_settings(FATWA_WRITTEN_ARCHIVE_STORE_ENABLED=False):
            deny("store_disabled")
        with override_settings(FATWA_WRITTEN_ARCHIVE_STORE_AUTHORITY=None):
            deny("missing_store_authority")
        actor = common["provider"].identities["admin"]
        common["provider"].identities["admin"] = replace(actor, active=False)
        deny("inactive_current_identity")
        common["provider"].identities["admin"] = actor
        deny("foreign_namespace", lambda: read("outside-mandate"))
        authority.denied.add("READ_ARCHIVE")
        deny("revoked_archive_read")
        authority.denied.clear()
        scanner.changes = {"complete": False}
        deny("incomplete_current_scan")
        scanner.changes = {}
        positive()
        reviewer = {**common, "subject_id": "operator"}
        current_review_authority = ReviewAuthority()
        def history():
            return review.read_history(**reviewer, **pins["review_exact"])
        with override_settings(FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED=True,
                               FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY=None):
            deny("missing_review_authority", history)
        with override_settings(FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED=True,
                               FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY=current_review_authority):
            assert history()["events"] == pins["review_history"]
            current_review_authority.denied.add("READ_REVIEW_HISTORY")
            deny("revoked_review_history", history)
            current_review_authority.denied.clear()
            assert history()["events"] == pins["review_history"]

    for call in (
        lambda: ArchiveBatch.objects.filter(pk=batch_id).update(raw=b"tamper"),
        lambda: ArchiveRecord.objects.filter(batch_id=batch_id).update(namespace="changed"),
        lambda: ArchiveRecord.objects.filter(batch_id=batch_id).delete(),
        lambda: ArchiveReviewEvent.objects.filter(record__batch_id=batch_id).update(finding="NO_ISSUE_NOTED"),
        lambda: ArchiveReviewEvent.objects.filter(record__batch_id=batch_id).delete(),
    ):
        try:
            with transaction.atomic(): call()
            raise AssertionError("restored written archive accepted mutation")
        except IntegrityError:
            pass
    assert checks == DENIAL_CHECKS
    assert _pins(batch_id) == before
    return {
        "status": "PASS",
        "nonempty_tables": len(TABLES),
        "archive_exact_bytes_preserved": True,
        "ordered_records_preserved": True,
        "review_event_chain_preserved": True,
        "denial_checks": checks,
        "denied_read_count": sum(checks.values()),
        "positive_reads_after_denial": True,
        "restored_rows_are_not_current_grants": True,
        "source_rights_verified": False,
        "scientific_approval_created": False,
        "publication_authorized": False,
    }
