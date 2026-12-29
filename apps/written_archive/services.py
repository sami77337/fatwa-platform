"""Owned PostgreSQL synthetic archive storage, private and case-independent.

No source-byte reader or scientific/public transition. Native callers supply
an actual current request-bound operational directory; exact pure authority and
scanner pins are retained through final response middleware.
"""
import json
import os
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256

from django.conf import settings
from django.db import IntegrityError, connection
from django.utils import timezone

from apps.casework import services as cases
from apps.delivery_queue.services import synthetic_queue_atomic
from apps.operational_workspace import identity
from apps.operational_workspace.written_archive import (
    _existing_blocked_or_unavailable, _scanner_selected,
)
from apps.platform_recovery.integration import mutation_service, require_admission
from apps.staff_sessions import integration as sessions
from apps.upload_security.contract import MAX_BYTES
from tools.written_fatwa_preview.archive_word import ArchiveError
from tools.written_fatwa_preview.native_preflight import prepare, require_current_deadlines

from . import contract
from .authority import ArchiveStoreAuthority
from .models import ArchiveBatch, ArchiveRecord


def deny():
    raise cases.CaseConflict("written_archive_store_unavailable")


def enabled():
    return (
        os.environ.get("FATWA_PRODUCTION") == "0"
        and getattr(settings, "FATWA_WRITTEN_ARCHIVE_STORE_ENABLED", False) is True
        and getattr(settings, "FATWA_OPERATIONAL_WORKSPACE_ENABLED", False) is True
    )


def policy():
    authority = getattr(settings, "FATWA_WRITTEN_ARCHIVE_STORE_AUTHORITY", None)
    if not enabled() or not isinstance(authority, ArchiveStoreAuthority):
        deny()
    try:
        revision = authority.projection_epoch()
    except Exception:
        deny()
    if type(revision) is not str or not 1 <= len(revision) <= 131072:
        deny()
    return authority, revision


class Scope:
    """Exact, independent grants; direct trusted owned fixture calls only."""

    def __init__(self, provider, subject_id, synthetic_fixtures_only, request_pins=None):
        cases._guard(synthetic_fixtures_only)
        require_admission()
        self.policy = policy()
        self.directory = identity.configured(provider)
        # When the application has staff sessions, accept only an actual
        # request-bound operations provider; no raw identity fallback.
        self.session_required = sessions.enabled()
        self.mfa_required = getattr(settings, "FATWA_STAFF_MFA_ENABLED", False) is True
        self.scanner_selection = None
        if self.session_required and type(provider) is not identity.RequestDirectory:
            deny()
        if self.mfa_required and not self.session_required:
            deny()
        self.provider = provider
        self.epoch = identity.epoch(provider)
        self.actor = identity.resolve(provider, subject_id)
        self.actor_pin = identity.pin(self.actor)
        self.deadline = self.actor.valid_until
        self.calls = []
        self.request_pins = request_pins
        if request_pins is not None and (not self.session_required or not callable(request_pins)):
            deny()
        self.pins()

    def configuration_pins(self):
        """Recheck actual configuration after callbacks without calling them again."""
        require_admission()
        if (
            not enabled()
            or getattr(settings, "FATWA_WRITTEN_ARCHIVE_STORE_AUTHORITY", None) is not self.policy[0]
            or identity.configured(self.provider) is not self.directory
            or sessions.enabled() != self.session_required
            or (getattr(settings, "FATWA_STAFF_MFA_ENABLED", False) is True) != self.mfa_required
            or self.deadline <= timezone.now()
        ):
            deny()
        selected = self.scanner_selection
        if selected is not None and (
            getattr(settings, "FATWA_UPLOAD_SECURITY_ENABLED", False) is not True
            or getattr(settings, "FATWA_UPLOAD_SCAN_POLICY", None) is not selected[1]
            or getattr(settings, "FATWA_UPLOAD_SCANNER", None) is not selected[3]
            or (getattr(settings, "FATWA_UPLOAD_SECURITY_ALLOW_SYNTHETIC", False) is True) != selected[5]
        ):
            deny()

    def pins(self):
        require_admission()
        if self.request_pins is not None:
            self.request_pins()
        current = policy()
        if (
            current[0] is not self.policy[0] or current[1] != self.policy[1]
            or identity.configured(self.provider) is not self.directory
            or identity.epoch(self.provider) != self.epoch
            or self.deadline <= timezone.now()
        ):
            deny()
        # Even a callback returning the old epoch can change the configured
        # authority, directory, session gate or scanner before it returns.
        self.configuration_pins()

    def _grant(self, action, resource):
        try:
            until = self.policy[0].authorize(
                provider_id=self.provider.provider_id,
                subject_id=self.actor.subject_id,
                role=self.actor.role,
                auth_epoch=self.actor.auth_epoch,
                action=action,
                resource=deepcopy(resource),
            )
        except Exception:
            deny()
        if not identity.valid_deadline(until):
            deny()
        self.deadline = min(self.deadline, until)

    def permit(self, action, resource):
        self.pins()
        self._grant(action, resource)
        self.calls.append((action, deepcopy(resource)))
        self.pins()

    def check(self):
        self.pins()
        actor = identity.resolve(self.provider, self.actor.subject_id)
        if identity.pin(actor) != self.actor_pin or actor.valid_until < self.deadline:
            deny()
        for action, resource in self.calls:
            self._grant(action, resource)
        self.pins()


def _namespace(value):
    try:
        return contract.namespace(value)
    except ArchiveError:
        deny()


def _identifier(value):
    try:
        return contract.identifier(value)
    except ArchiveError:
        deny()


def _resource(namespace, raw):
    if type(raw) is not bytes or not 1 <= len(raw) <= MAX_BYTES:
        deny()
    return {"namespace": namespace, "raw_sha256": sha256(raw).hexdigest(), "raw_size": len(raw)}


def _scan(raw, scope):
    if connection.in_atomic_block:
        deny()  # no external scanner or waiting under a database transaction
    selected = _scanner_selected()
    scope.scanner_selection = selected

    def check():
        scope.check()
        if _scanner_selected() != selected:
            deny()

    def blocked(value):
        return _existing_blocked_or_unavailable(value, selected)

    try:
        return prepare(raw, scanner=selected[3], policy=selected[1],
                       allow_synthetic=selected[5], check=check, blocked=blocked)
    except ArchiveError:
        deny()


def _retain_response(scope, receipt, *additional_receipts):
    # The native transport retains only pure revision/session/scanner pins,
    # after all grant callbacks and through the outer session middleware.
    # Direct native fixture callers also require current configuration at the
    # return/commit boundary, after the last scan receipt callback.
    receipts = (receipt, *additional_receipts)
    scope.configuration_pins()
    _check_receipt_deadlines(*receipts)
    if not scope.session_required:
        return

    def final():
        try:
            scope.pins()
            if _scanner_selected() != scope.scanner_selection:
                deny()
            for selected_receipt in receipts:
                selected_receipt.pins()
            if _scanner_selected() != scope.scanner_selection:
                deny()
            scope.pins()
            # For a partition, the shared guard retains every receipt; the
            # last session check must not leave an earlier deadline unchecked.
            for selected_receipt in receipts:
                selected_receipt.pins()
            scope.configuration_pins()
            _check_receipt_deadlines(*receipts)
        except ArchiveError:
            deny()

    final()
    sessions.retain_final_guard(final, failure=cases.CaseConflict,
                                code="written_archive_response_unavailable")


def _scan_evidence(receipt):
    return contract.canonical({
        "kind": "EPHEMERAL_EXACT_SCAN_AT_INTAKE",
        "durable_clearance": False,
        "scanner": asdict(receipt.spec),
        "policy": asdict(receipt.policy),
        "files": [list(value) for value in receipt.files],
    })


def _seal_body(batch):
    keys = (
        "id", "namespace", "producer_batch_id", "raw_size", "raw_sha256",
        "manifest_sha256", "preview_schema", "preview_sha256", "scan_sha256",
        "record_count", "provider_id", "subject_id", "auth_epoch",
    )
    return {key: str(batch.id) if key == "id" else getattr(batch, key) for key in keys}


def _entries(batch):
    return list(batch.records.order_by("ordinal").values(
        "ordinal", "source_row_id", "record_payload", "record_sha256", "namespace"
    ))


def _fingerprint():
    # Used under the archive write lock; cannot silently accept an unexpected
    # append performed by a grant callback.
    return (
        set(ArchiveBatch.objects.values_list("id", "digest")),
        set(ArchiveRecord.objects.values_list("id", "batch_id", "record_sha256")),
    )


def _check_receipt_deadlines(*receipts):
    try:
        require_current_deadlines(*receipts)
    except ArchiveError:
        deny()


def _check_receipt(receipt):
    try:
        receipt.check()
    except ArchiveError:
        deny()


def _verify(batch, preview, receipt, entries=None):
    try:
        raw = bytes(batch.raw)
        expected = contract.derive_index(raw, preview)
        payload = contract.canonical(preview)
        scan = json.loads(batch.scan_payload)
        body = contract.canonical(_seal_body(batch))
        if (
            batch.raw_size != len(raw)
            or batch.raw_sha256 != sha256(raw).hexdigest()
            or batch.producer_batch_id != preview["batch_id"]
            or batch.preview_schema != preview["schema"]
            or batch.manifest_sha256 != preview["manifest_sha256"]
            or batch.preview_payload != payload
            or batch.preview_sha256 != contract.digest(payload)
            or batch.record_count != len(expected)
            or type(scan) is not dict
            or set(scan) != {"kind", "durable_clearance", "scanner", "policy", "files"}
            or scan["kind"] != "EPHEMERAL_EXACT_SCAN_AT_INTAKE"
            or scan["durable_clearance"] is not False
            or scan["files"] != [list(value) for value in receipt.files]
            or batch.scan_payload != contract.canonical(scan)
            or batch.scan_sha256 != contract.digest(batch.scan_payload)
            or batch.canonical_payload != body
            or batch.digest != contract.digest(body)
            or (entries if entries is not None else _entries(batch))
                != [{**row, "namespace": batch.namespace} for row in expected]
        ):
            deny()
    except (ArchiveError, ValueError, TypeError, KeyError):
        deny()


def _summary(batch):
    return {
        "id": str(batch.id),
        "namespace": batch.namespace,
        "producer_batch_id": batch.producer_batch_id,
        "raw_sha256": batch.raw_sha256,
        "raw_size": batch.raw_size,
        "manifest_sha256": batch.manifest_sha256,
        "record_count": batch.record_count,
        "receipt_digest": batch.digest,
        "status": "REVIEW_REQUIRED",
        "scientific_approval": False,
        "publication_authorized": False,
        "source_rights_verified": False,
    }


@mutation_service
def stage(*, namespace, raw, provider, subject_id, synthetic_fixtures_only=False, request_pins=None):
    scope = Scope(provider, subject_id, synthetic_fixtures_only, request_pins)
    namespace = _namespace(namespace)
    resource = _resource(namespace, raw)
    scope.permit("SCAN_STAGE", resource)
    preview, receipt = _scan(raw, scope)
    try:
        entries = contract.derive_index(raw, preview)
        payload = contract.canonical(preview)
    except ArchiveError:
        deny()
    exact = {**resource, "producer_batch_id": preview["batch_id"],
             "preview_sha256": contract.digest(payload)}
    scope.permit("STORE", exact)
    try:
        with synthetic_queue_atomic():
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(748663,1)")
            expected = _fingerprint()
            _check_receipt(receipt)
            if _fingerprint() != expected:
                deny()
            old = ArchiveBatch.objects.filter(
                namespace=namespace, producer_batch_id=preview["batch_id"]
            ).first()
            if old is not None:
                if (old.provider_id, old.subject_id) != (scope.provider.provider_id, scope.actor.subject_id):
                    deny()
                if old.raw_sha256 != resource["raw_sha256"] or bytes(old.raw) != raw:
                    deny()
                _verify(old, preview, receipt)
                _check_receipt(receipt)
                if _fingerprint() != expected:
                    deny()
                _retain_response(scope, receipt)
                return _summary(old)
            if ArchiveBatch.objects.count() >= contract.MAX_BATCHES:
                deny()
            if ArchiveRecord.objects.filter(
                namespace=namespace, source_row_id__in=[e["source_row_id"] for e in entries]
            ).exists():
                deny()
            evidence = _scan_evidence(receipt)
            batch = ArchiveBatch(
                namespace=namespace,
                producer_batch_id=preview["batch_id"],
                raw=raw,
                raw_size=len(raw),
                raw_sha256=resource["raw_sha256"],
                manifest_sha256=preview["manifest_sha256"],
                preview_schema=preview["schema"],
                preview_payload=payload,
                preview_sha256=exact["preview_sha256"],
                scan_payload=evidence,
                scan_sha256=contract.digest(evidence),
                record_count=len(entries),
                provider_id=scope.provider.provider_id,
                subject_id=scope.actor.subject_id,
                auth_epoch=scope.actor.auth_epoch,
            )
            batch.canonical_payload = contract.canonical(_seal_body(batch))
            batch.digest = contract.digest(batch.canonical_payload)
            batch.save(force_insert=True)
            rows = [ArchiveRecord(batch=batch, namespace=namespace, **value) for value in entries]
            ArchiveRecord.objects.bulk_create(rows)
            expected[0].add((batch.pk, batch.digest))
            expected[1].update((row.pk, batch.pk, row.record_sha256) for row in rows)
            _verify(batch, preview, receipt)
            _check_receipt(receipt)
            if _fingerprint() != expected:
                deny()
            _retain_response(scope, receipt)
            return _summary(batch)
    except IntegrityError:
        deny()


def _project(scope, namespace, batch, row=None, *, plan_canonical=False):
    if batch is None or batch.namespace != namespace or (plan_canonical and row is None):
        deny()
    raw = bytes(batch.raw)
    resource = {**_resource(namespace, raw), "producer_batch_id": batch.producer_batch_id}
    if resource["raw_sha256"] != batch.raw_sha256 or resource["raw_size"] != batch.raw_size:
        deny()
    scope.permit("SCAN_READ", resource)
    preview, receipt = _scan(raw, scope)
    _verify(batch, preview, receipt)
    exact = {**resource, "preview_sha256": batch.preview_sha256, "receipt_digest": batch.digest}
    if row is None:
        scope.permit("READ_ARCHIVE", exact)
        result = {"receipt": _summary(batch), "preview": deepcopy(preview)}
    else:
        # Independent permission to disclose just one indexed record.
        scope.permit("READ_RECORD", {
            **exact, "source_row_id": row.source_row_id, "record_sha256": row.record_sha256,
        })
        if (
            row.batch_id != batch.id or row.namespace != namespace
            or not 1 <= row.ordinal <= batch.record_count
            or row.record_payload != contract.canonical(preview["records"][row.ordinal - 1])
        ):
            deny()
        if plan_canonical:
            # The pure planner may expose referenced source/asset metadata not
            # present in READ_RECORD alone. Require its own exact-plan grant.
            # Only the stored, freshly scanned bytes can enter this path.
            from tools.written_fatwa_preview import canonical_plan

            _check_receipt(receipt)
            try:
                plan = canonical_plan.build_plan(
                    raw=raw, namespace=namespace, producer_batch_id=batch.producer_batch_id,
                    expected_raw_sha256=batch.raw_sha256,
                    selection=[{"source_row_id": row.source_row_id,
                                "record_sha256": row.record_sha256}],
                    synthetic_fixtures_only=True,
                )
            except ArchiveError:
                deny()
            scope.permit("PLAN_CANONICAL", {
                **exact, "source_row_id": row.source_row_id,
                "record_sha256": row.record_sha256, "plan_sha256": plan["plan_sha256"],
            })
            result = {"receipt_digest": batch.digest, "plan": plan}
        else:
            result = {
                "namespace": namespace,
                "source_row_id": row.source_row_id,
                "record": deepcopy(preview["records"][row.ordinal - 1]),
                "record_sha256": row.record_sha256,
                "status": "REVIEW_REQUIRED",
                "scientific_approval": False,
                "publication_authorized": False,
                "source_rights_verified": False,
            }
    # All bytes are reverified on read. No raw package/blob is returned.
    _check_receipt(receipt)
    fresh = ArchiveBatch.objects.filter(pk=batch.pk).first()
    if fresh is None or bytes(fresh.raw) != raw or fresh.digest != batch.digest:
        deny()
    _verify(fresh, preview, receipt)
    scope.pins()
    _retain_response(scope, receipt)
    return result


@mutation_service
def read_batch(*, namespace, producer_batch_id, provider, subject_id, synthetic_fixtures_only=False, request_pins=None):
    scope = Scope(provider, subject_id, synthetic_fixtures_only, request_pins)
    namespace, producer_batch_id = _namespace(namespace), _identifier(producer_batch_id)
    scope.permit("READ_INDEX", {"namespace": namespace, "producer_batch_id": producer_batch_id})
    batch = ArchiveBatch.objects.filter(namespace=namespace, producer_batch_id=producer_batch_id).first()
    return _project(scope, namespace, batch)


@mutation_service
def read_record(*, namespace, source_row_id, provider, subject_id, synthetic_fixtures_only=False, request_pins=None):
    scope = Scope(provider, subject_id, synthetic_fixtures_only, request_pins)
    namespace, source_row_id = _namespace(namespace), _identifier(source_row_id)
    scope.permit("READ_INDEX", {"namespace": namespace, "source_row_id": source_row_id})
    row = ArchiveRecord.objects.select_related("batch").filter(
        namespace=namespace, source_row_id=source_row_id
    ).first()
    if row is None:
        deny()
    return _project(scope, namespace, row.batch, row=row)


@mutation_service
def plan_record(*, namespace, producer_batch_id, raw_sha256, receipt_digest, source_row_id,
                record_sha256, provider, subject_id, synthetic_fixtures_only=False,
                request_pins=None):
    """Read-only feasibility plan on one exact stored record, never an import.

    The archive store authority must independently grant PLAN_CANONICAL for
    the exact derived plan digest after granting current READ_INDEX, SCAN_READ
    and READ_RECORD. This neither creates an author/requester identity nor
    authenticates historical authorship, source rights or scientific review.
    """
    scope = Scope(provider, subject_id, synthetic_fixtures_only, request_pins)
    namespace = _namespace(namespace)
    producer_batch_id, source_row_id = _identifier(producer_batch_id), _identifier(source_row_id)
    for value in (raw_sha256, receipt_digest, record_sha256):
        if type(value) is not str or contract.HEX.fullmatch(value) is None:
            deny()
    scope.permit("READ_INDEX", {"namespace": namespace, "source_row_id": source_row_id})
    row = ArchiveRecord.objects.select_related("batch").filter(
        namespace=namespace, source_row_id=source_row_id, record_sha256=record_sha256,
        batch__namespace=namespace, batch__producer_batch_id=producer_batch_id,
        batch__raw_sha256=raw_sha256, batch__digest=receipt_digest,
    ).first()
    if row is None:
        deny()
    return _project(scope, namespace, row.batch, row=row, plan_canonical=True)


@mutation_service
def plan_selected_record(*, namespace, source_row_id, record_sha256, provider,
                         subject_id, synthetic_fixtures_only=False, request_pins=None):
    """Plan a known exact record without requiring or disclosing parent pins.

    The same PLAN_CANONICAL mandate covers the full internally derived plan.
    Its digest identifies that authorized plan, not the redacted projection.
    No archive-wide grant or source approval is implied.
    """
    scope = Scope(provider, subject_id, synthetic_fixtures_only, request_pins)
    namespace, source_row_id = _namespace(namespace), _identifier(source_row_id)
    if type(record_sha256) is not str or contract.HEX.fullmatch(record_sha256) is None:
        deny()
    scope.permit("READ_INDEX", {"namespace": namespace, "source_row_id": source_row_id})
    row = ArchiveRecord.objects.select_related("batch").filter(
        namespace=namespace, source_row_id=source_row_id, record_sha256=record_sha256,
        batch__namespace=namespace,
    ).first()
    if row is None:
        deny()

    plan = _project(scope, namespace, row.batch, row=row, plan_canonical=True)["plan"]
    # Explicit projection: the parent receipt/hash/manifest/identifier and the
    # row's ordinal belong to the parent, not to an individual reader.
    record_keys = (
        "source_row_id", "record_sha256", "logical_source_key", "source_record",
        "assets", "sources", "scalar_candidate", "structural_holds", "source_issues",
        "historic_authorship", "staff_answer_author", "requester_identity", "state",
    )
    plan_keys = (
        "namespace", "gates", "case_creation_authorized", "answer_creation_authorized",
        "scientific_approval", "publication_authorized", "source_rights_verified",
        "status", "plan_sha256",
    )
    return {"plan": {
        "schema": "written-fatwa-record-plan-projection.v1",
        **{key: plan[key] for key in plan_keys},
        "records": [{key: plan["records"][0][key] for key in record_keys}],
    }}
