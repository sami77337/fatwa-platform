"""Synthetic native atomic intake of an explicitly authorized exact part set.

Parent identity is producer-asserted; no original parent bytes are parsed or
authenticated here. No new durable parent receipt, live Case, or publication.
"""
from django.conf import settings
from django.db import IntegrityError, connection

from apps.delivery_queue.services import synthetic_queue_atomic
from apps.platform_recovery.integration import mutation_service
from tools.written_fatwa_preview.archive_word import ArchiveError
from . import contract, services
from .bulk_contract import validate_envelope, validate_previews
from .models import ArchiveBatch, ArchiveRecord


class BulkScope(services.Scope):
    def configuration_pins(self):
        super().configuration_pins()
        if getattr(settings, "FATWA_WRITTEN_ARCHIVE_BULK_ENABLED", False) is not True:
            services.deny()


def _insert(scope, namespace, raw, preview, receipt, entries, payload, expected):
    evidence = services._scan_evidence(receipt)
    batch = ArchiveBatch(
        namespace=namespace, producer_batch_id=preview["batch_id"], raw=raw,
        raw_size=len(raw), raw_sha256=preview["package_sha256"],
        manifest_sha256=preview["manifest_sha256"], preview_schema=preview["schema"],
        preview_payload=payload, preview_sha256=contract.digest(payload),
        scan_payload=evidence, scan_sha256=contract.digest(evidence), record_count=len(entries),
        provider_id=scope.provider.provider_id, subject_id=scope.actor.subject_id,
        auth_epoch=scope.actor.auth_epoch,
    )
    batch.canonical_payload = contract.canonical(services._seal_body(batch))
    batch.digest = contract.digest(batch.canonical_payload)
    batch.save(force_insert=True)
    rows = [ArchiveRecord(batch=batch, namespace=namespace, **value) for value in entries]
    ArchiveRecord.objects.bulk_create(rows)
    expected[0].add((batch.pk, batch.digest))
    expected[1].update((row.pk, batch.pk, row.record_sha256) for row in rows)
    return batch


@mutation_service
def stage_partition(*, namespace, parts, lineage, provider, subject_id,
                    synthetic_fixtures_only=False, request_pins=None):
    scope = BulkScope(provider, subject_id, synthetic_fixtures_only, request_pins)
    namespace = services._namespace(namespace)
    try:
        lineage = validate_envelope(parts, lineage)
    except ArchiveError:
        services.deny()
    digest = contract.digest(contract.canonical(lineage))
    # Explicit independent aggregate grant before any scan. The mandate is
    # bound to the ordered exact part hashes and full supplied lineage.
    scope.permit("STORE_PARTITION", {
        "namespace": namespace, "producer_asserted_parent_sha256": lineage["parent_sha256"],
        "lineage_sha256": digest, "part_sha256": [line["sha256"] for line in lineage["parts"]],
    })
    prepared = []
    for raw in parts:
        resource = services._resource(namespace, raw)
        scope.permit("SCAN_STAGE", resource)
        preview, receipt = services._scan(raw, scope)
        try:
            entries = contract.derive_index(raw, preview)
            payload = contract.canonical(preview)
        except ArchiveError:
            services.deny()
        scope.permit("STORE", {**resource, "producer_batch_id": preview["batch_id"],
                               "preview_sha256": contract.digest(payload)})
        prepared.append((raw, preview, receipt, entries, payload))
    try:
        validate_previews(lineage, [p[1] for p in prepared])
    except ArchiveError:
        services.deny()

    receipts = tuple(entry[2] for entry in prepared)

    def pin_all():
        # A later receipt's authority callback can run after an earlier
        # receipt's check and outlive its shorter scan deadline. Recheck the
        # entire set without calling authorize again before admitting writes.
        try:
            for receipt in receipts:
                receipt.pins()
        except ArchiveError:
            services.deny()
        scope.configuration_pins()
        # The later receipt's scanner-spec or blocked-ledger callback may
        # itself outlive an earlier receipt; one callback-free clock sample
        # verifies the whole set after the final callback.
        services._check_receipt_deadlines(*receipts)

    def check_all():
        for receipt in receipts:
            services._check_receipt(receipt)
        scope.pins()
        pin_all()

    try:
        with synthetic_queue_atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(748663,1)")
            expected = services._fingerprint()
            check_all()
            if services._fingerprint() != expected:
                services.deny()
            existing = [ArchiveBatch.objects.filter(namespace=namespace,
                        producer_batch_id=p[1]["batch_id"]).first() for p in prepared]
            if any(existing) and not all(existing):
                services.deny()
            batches = []
            if all(existing):
                for batch, (raw, preview, receipt, _, _) in zip(existing, prepared, strict=True):
                    if ((batch.provider_id, batch.subject_id) !=
                            (scope.provider.provider_id, scope.actor.subject_id)
                            or bytes(batch.raw) != raw):
                        services.deny()
                    services._verify(batch, preview, receipt)
                    batches.append(batch)
            else:
                if (ArchiveBatch.objects.count()+len(prepared) > contract.MAX_BATCHES
                        or ArchiveRecord.objects.filter(namespace=namespace,
                           source_row_id__in=lineage["ordered_record_ids"]).exists()):
                    services.deny()
                for raw, preview, receipt, entries, payload in prepared:
                    batch = _insert(scope, namespace, raw, preview, receipt, entries, payload, expected)
                    services._verify(batch, preview, receipt)
                    batches.append(batch)
            check_all()
            if services._fingerprint() != expected:
                services.deny()
            services._retain_response(scope, *receipts)
            pin_all()
            return {
                "status": "REVIEW_REQUIRED", "lineage_sha256": digest,
                "producer_asserted_parent_sha256": lineage["parent_sha256"],
                "parent_bytes_verified": False, "ordered_record_ids": lineage["ordered_record_ids"],
                "parts": [services._summary(batch) for batch in batches],
                "source_rights_verified": False, "scientific_approval": False,
                "publication_authorized": False,
            }
    except IntegrityError:
        services.deny()
