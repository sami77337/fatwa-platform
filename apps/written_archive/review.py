"""Private case-independent observations on immutable, freshly scanned records.

This synthetic-only service has no raw archive disclosure, no
source-right verification, no scholarly acceptance and no publication transition.
"""
from copy import deepcopy

from django.conf import settings
from django.db import IntegrityError, connection

from apps.delivery_queue.services import synthetic_queue_atomic
from apps.operational_workspace import identity
from apps.platform_recovery.integration import mutation_service
from apps.casework.services import CaseConflict
from apps.staff_sessions import integration as sessions
from . import contract, services
from .authority import ArchiveReviewAuthority
from .models import ArchiveRecord, ArchiveReviewEvent


def _policy():
    authority = getattr(settings, "FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY", None)
    if (getattr(settings, "FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED", False) is not True
            or not isinstance(authority, ArchiveReviewAuthority)):
        services.deny()
    try:
        epoch = authority.projection_epoch()
    except Exception:
        services.deny()
    if type(epoch) is not str or not 1 <= len(epoch) <= 131072:
        services.deny()
    return authority, epoch


class ReviewScope(services.Scope):
    def __init__(self, *args):
        self.review_policy = _policy()
        self.review_calls = []
        super().__init__(*args)

    def configuration_pins(self):
        super().configuration_pins()
        if (
            getattr(settings, "FATWA_WRITTEN_ARCHIVE_REVIEW_ENABLED", False) is not True
            or getattr(settings, "FATWA_WRITTEN_ARCHIVE_REVIEW_AUTHORITY", None) is not self.review_policy[0]
        ):
            services.deny()

    def pins(self):
        super().pins()
        current = _policy()
        if current[0] is not self.review_policy[0] or current[1] != self.review_policy[1]:
            services.deny()
        self.configuration_pins()

    def _review_grant(self, action, resource):
        try:
            until = self.review_policy[0].authorize(
                provider_id=self.provider.provider_id,
                subject_id=self.actor.subject_id,
                role=self.actor.role,
                auth_epoch=self.actor.auth_epoch,
                action=action,
                resource=deepcopy(resource),
            )
        except Exception:
            services.deny()
        if not identity.valid_deadline(until):
            services.deny()
        self.deadline = min(self.deadline, until)

    def permit_review(self, action, resource):
        self.pins()
        self._review_grant(action, resource)
        self.review_calls.append((action, deepcopy(resource)))
        self.pins()

    def check(self):
        super().check()
        for action, resource in self.review_calls:
            self._review_grant(action, resource)
        self.pins()


def _hash(value, allow_empty=False):
    if type(value) is not str or not (contract.HEX.fullmatch(value) or allow_empty and not value):
        services.deny()
    return value


def _exact(*, scope, namespace, source_row_id, record_sha256,
           producer_batch_id=None, receipt_digest=None, selected_record_only=False):
    namespace = services._namespace(namespace)
    source_row_id = services._identifier(source_row_id)
    _hash(record_sha256)
    parent = {}
    if not selected_record_only:
        parent = {
            "batch__producer_batch_id": services._identifier(producer_batch_id),
            "batch__digest": _hash(receipt_digest),
        }
    elif producer_batch_id is not None or receipt_digest is not None:
        services.deny()
    scope.permit("READ_INDEX", {"namespace": namespace, "source_row_id": source_row_id})
    row = ArchiveRecord.objects.select_related("batch").filter(
        namespace=namespace, source_row_id=source_row_id,
        batch__namespace=namespace, record_sha256=record_sha256, **parent,
    ).first()
    if row is None:
        services.deny()
    batch = row.batch
    # Selected readers furnish only their visible record pins. The full,
    # unchanged review mandate still receives the exact verified parent.
    producer_batch_id, receipt_digest = batch.producer_batch_id, batch.digest
    exact = {
        "namespace": namespace, "producer_batch_id": producer_batch_id,
        "batch_id": str(batch.pk), "receipt_digest": receipt_digest,
        "source_row_id": source_row_id, "record_id": str(row.pk),
        "record_sha256": record_sha256, "uploader_provider_id": batch.provider_id,
        "uploader_subject_id": batch.subject_id,
    }
    # Same current store permissions and preflight as read_record, but retain
    # the ephemeral receipt so scanner/blocked-hash checks also cover commit.
    resource = {
        **services._resource(namespace, bytes(batch.raw)),
        "producer_batch_id": producer_batch_id,
    }
    scope.permit("SCAN_READ", resource)
    preview, receipt = services._scan(bytes(batch.raw), scope)
    services._verify(batch, preview, receipt)
    scope.permit("READ_RECORD", {
        **resource, "preview_sha256": batch.preview_sha256,
        "receipt_digest": receipt_digest, "source_row_id": source_row_id,
        "record_sha256": record_sha256,
    })
    if (not 1 <= row.ordinal <= batch.record_count
            or row.record_payload != contract.canonical(preview["records"][row.ordinal - 1])):
        services.deny()
    services._check_receipt(receipt)
    return row, exact, receipt


def _body(event):
    return {
        "id": str(event.id), "record_id": str(event.record_id),
        **{key: getattr(event, key) for key in (
            "namespace", "producer_batch_id", "batch_digest", "record_sha256",
            "provider_id", "subject_id", "auth_epoch", "role", "kind", "finding",
            "sequence", "previous_digest",
        )},
    }


def _result(event):
    return {
        **_body(event), "digest": event.digest, "status": "REVIEW_REQUIRED",
        "source_rights_verified": False, "scientific_approval": False,
        "publication_authorized": False,
    }


def _selected_result(event):
    """No actor identifiers or parent/row UUIDs escape the selected projection."""
    return {
        **{key: getattr(event, key) for key in (
            "kind", "finding", "sequence", "previous_digest", "digest",
        )},
        "status": "REVIEW_REQUIRED", "source_rights_verified": False,
        "scientific_approval": False, "publication_authorized": False,
    }


def _history(row):
    events = list(ArchiveReviewEvent.objects.filter(record=row).order_by("sequence")[:9])
    if len(events) > 8:
        services.deny()
    previous = ""
    for sequence, event in enumerate(events, 1):
        if (event.sequence != sequence or event.previous_digest != previous
                or event.namespace != row.namespace
                or event.producer_batch_id != row.batch.producer_batch_id
                or event.batch_digest != row.batch.digest or event.record_sha256 != row.record_sha256
                or event.subject_id == row.batch.subject_id
                or event.canonical_payload != contract.canonical(_body(event))
                or event.digest != contract.digest(event.canonical_payload)):
            services.deny()
        previous = event.digest
    return events


def _fingerprint():
    return set(ArchiveReviewEvent.objects.values_list("id", "record_id", "digest"))


def _check(scope, receipt):
    services._check_receipt(receipt)
    scope.pins()


def _append_review(*, scope, source_row_id, record_sha256, namespace, previous_digest, kind, finding,
                   producer_batch_id=None, receipt_digest=None, selected_record_only=False):
    if (type(kind) is not str or kind not in {"TECHNICAL", "EDITORIAL"}
            or type(finding) is not str or finding not in {"ISSUE_NOTED", "NO_ISSUE_NOTED"}):
        services.deny()
    _hash(previous_digest, allow_empty=True)
    row, exact, scanner = _exact(
        scope=scope, namespace=namespace, producer_batch_id=producer_batch_id,
        source_row_id=source_row_id, receipt_digest=receipt_digest, record_sha256=record_sha256,
        selected_record_only=selected_record_only,
    )
    if scope.actor.subject_id == row.batch.subject_id:
        services.deny()
    resource = {**exact, "kind": kind, "finding": finding, "previous_digest": previous_digest}
    scope.permit_review("APPEND_REVIEW", resource)
    try:
        with synthetic_queue_atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(748663,1)")
            before = _fingerprint()
            base = services._fingerprint()
            _check(scope, scanner)
            if before != _fingerprint() or base != services._fingerprint():
                services.deny()
            events = _history(row)
            if len(events) >= 8 or previous_digest != (events[-1].digest if events else ""):
                services.deny()
            event = ArchiveReviewEvent(
                record=row, namespace=row.namespace, producer_batch_id=exact['producer_batch_id'],
                batch_digest=exact['receipt_digest'], record_sha256=row.record_sha256,
                provider_id=scope.provider.provider_id, subject_id=scope.actor.subject_id,
                auth_epoch=scope.actor.auth_epoch, role=scope.actor.role, kind=kind, finding=finding,
                sequence=len(events)+1, previous_digest=previous_digest,
            )
            event.canonical_payload = contract.canonical(_body(event))
            event.digest = contract.digest(event.canonical_payload)
            event.save(force_insert=True)
            before.add((event.pk, row.pk, event.digest))
            _check(scope, scanner)
            if before != _fingerprint() or base != services._fingerprint():
                services.deny()
            services._retain_response(scope, scanner)
            return _selected_result(event) if selected_record_only else _result(event)
    except IntegrityError:
        services.deny()


@mutation_service
def append_review(*, namespace, producer_batch_id, source_row_id, receipt_digest,
                  record_sha256, previous_digest, kind, finding, provider, subject_id,
                  synthetic_fixtures_only=False, request_pins=None):
    scope = ReviewScope(provider, subject_id, synthetic_fixtures_only, request_pins)
    return _append_review(
        scope=scope, namespace=namespace, producer_batch_id=producer_batch_id,
        source_row_id=source_row_id, receipt_digest=receipt_digest, record_sha256=record_sha256,
        previous_digest=previous_digest, kind=kind, finding=finding,
    )


@mutation_service
def append_selected_review(*, namespace, source_row_id, record_sha256, previous_digest,
                           kind, finding, provider, subject_id,
                           synthetic_fixtures_only=False, request_pins=None):
    """Append an independent observation without requiring/disclosing parent pins."""
    scope = ReviewScope(provider, subject_id, synthetic_fixtures_only, request_pins)
    return _append_review(
        scope=scope, namespace=namespace, source_row_id=source_row_id, record_sha256=record_sha256,
        previous_digest=previous_digest, kind=kind, finding=finding, selected_record_only=True,
    )

def _read_history(*, scope, namespace, source_row_id, record_sha256, producer_batch_id=None,
                  receipt_digest=None, selected_record_only=False):
    row, exact, scanner = _exact(
        scope=scope, namespace=namespace, producer_batch_id=producer_batch_id,
        source_row_id=source_row_id, receipt_digest=receipt_digest, record_sha256=record_sha256,
        selected_record_only=selected_record_only,
    )
    scope.permit_review("READ_REVIEW_HISTORY", exact)
    events = _history(row)
    _check(scope, scanner)
    expected = [event.digest for event in events]

    def current_history():
        scope.pins()
        if [event.digest for event in _history(row)] != expected:
            services.deny()
        scope.pins()

    current_history()
    services._retain_response(scope, scanner)
    sessions.retain_final_guard(current_history, failure=CaseConflict,
                                code="written_archive_review_response_unavailable")
    project = _selected_result if selected_record_only else _result
    return {"events": [project(event) for event in events],
            "current_digest": events[-1].digest if events else ""}

@mutation_service
def read_history(*, namespace, producer_batch_id, source_row_id, receipt_digest,
                 record_sha256, provider, subject_id, synthetic_fixtures_only=False, request_pins=None):
    scope = ReviewScope(provider, subject_id, synthetic_fixtures_only, request_pins)
    return _read_history(
        scope=scope, namespace=namespace, producer_batch_id=producer_batch_id,
        source_row_id=source_row_id, receipt_digest=receipt_digest, record_sha256=record_sha256,
    )


@mutation_service
def read_selected_history(*, namespace, source_row_id, record_sha256, provider, subject_id,
                          synthetic_fixtures_only=False, request_pins=None):
    """Read one exact observation chain under the existing full-record mandates."""
    scope = ReviewScope(provider, subject_id, synthetic_fixtures_only, request_pins)
    return _read_history(
        scope=scope, namespace=namespace, source_row_id=source_row_id,
        record_sha256=record_sha256, selected_record_only=True,
    )
