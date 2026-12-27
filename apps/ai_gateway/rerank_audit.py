"""Explicit synthetic, PostgreSQL-backed reranking audit and current read boundary."""

import os
from abc import ABC, abstractmethod
from contextlib import contextmanager

from django.conf import settings
from django.db import IntegrityError

from apps.casework import services as cases
from apps.delivery_queue.services import synthetic_queue_atomic
from apps.platform_recovery.integration import mutation_context
from apps.precise_citations.boundary import body, scope, seal, verify

from .models import RerankAuditEntry
from .rerank_audit_contract import NEGATIVE_TERMINAL, audit_fields
from .rerank_contract import RerankAudit


def _writer_enabled(sink):
    if (os.environ.get("FATWA_PRODUCTION") != "0"
            or getattr(settings, "FATWA_AI_GATEWAY_ENABLED", False) is not True
            or getattr(settings, "FATWA_AI_CITATION_RERANK_ENABLED", False) is not True
            or getattr(settings, "FATWA_AI_RERANK_AUDIT_DURABLE_ENABLED", False) is not True
            or getattr(settings, "FATWA_AI_RERANK_AUDIT", None) is not sink):
        raise cases.CaseConflict("ai_rerank_durable_audit_disabled")


class DatabaseRerankAudit(RerankAudit):
    """No production or external sink; only append inside owned synthetic PG.

    Negative terminals may close an existing admission after the original
    gate or rights were revoked. They cannot admit a new attempt, store output,
    or become a usable candidate. SQL enforces matching admission and uniqueness.
    """

    def record(self, event):
        try:
            fields = audit_fields(event)
        except ValueError as exc:
            raise cases.CaseConflict("ai_rerank_audit_event_invalid") from exc
        if fields["status"] not in NEGATIVE_TERMINAL:
            _writer_enabled(self)
        try:
            with synthetic_queue_atomic():
                seal(RerankAuditEntry(**fields))
        except IntegrityError as exc:
            raise cases.CaseConflict("ai_rerank_audit_lifecycle_invalid") from exc
        return True


class RerankAuditReadAuthority(ABC):
    """Explicit current grant bound to the exact attempt and both row seals.

    projection_epoch is pure, atomic and non-reused, including expirations
    and permission changes. An audit read never grants use/processing rights.
    """

    @abstractmethod
    def permits(self, *, provider_id, subject_id, auth_epoch, case_ref,
                attempt_id, admission_digest, final_digest):
        raise NotImplementedError

    @abstractmethod
    def projection_epoch(self):
        raise NotImplementedError


def _read_configuration():
    if (os.environ.get("FATWA_PRODUCTION") != "0"
            or getattr(settings, "FATWA_AI_GATEWAY_ENABLED", False) is not True
            or getattr(settings, "FATWA_AI_RERANK_AUDIT_READ_ENABLED", False) is not True):
        raise cases.CaseConflict("ai_rerank_audit_read_disabled")
    authority = getattr(settings, "FATWA_AI_RERANK_AUDIT_READ_AUTHORITY", None)
    if not isinstance(authority, RerankAuditReadAuthority):
        raise cases.CaseConflict("ai_rerank_audit_read_authority_required")
    try:
        epoch = authority.projection_epoch()
    except Exception as exc:
        raise cases.CaseConflict("ai_rerank_audit_read_epoch_invalid") from exc
    if type(epoch) is not str or not 1 <= len(epoch) <= 131072:
        raise cases.CaseConflict("ai_rerank_audit_read_epoch_invalid")
    return authority, epoch


def _check_read_config(config):
    current = _read_configuration()
    if current[0] is not config[0] or current[1] != config[1]:
        raise cases.CaseConflict("ai_rerank_audit_read_projection_changed")


def _common(row):
    fields = body(row)
    for key in ("id", "stage", "status", "rank_digest"):
        fields.pop(key)
    return fields


@mutation_context
@contextmanager
def read_boundary(*, case_id, subject_id, provider, attempt_id, synthetic_fixtures_only=False):
    """Current case editor plus a separate exact read grant; metadata only.

    The admission-row lock serializes a concurrent FINAL insert because the SQL
    trigger takes the same lock. No query, source text, source ID, candidate
    ordering, raw provider key or original source bytes are fetched or returned.
    """
    config = _read_configuration()
    case_id, attempt_id = cases._uuid(case_id), cases._uuid(attempt_id)
    with synthetic_queue_atomic():
        with scope(case_id=case_id, subject_id=subject_id, provider=provider,
                   synthetic_fixtures_only=synthetic_fixtures_only) as guard:
            case, actor = guard.permit(case_id, "EDIT")
            admission = RerankAuditEntry.objects.select_for_update(of=("self",)).filter(
                attempt_id=attempt_id, run__case_id=case_id, stage="ADMISSION"
            ).first()
            if admission is None:
                raise cases.CaseConflict("ai_rerank_audit_unavailable")
            verify(admission)
            final = RerankAuditEntry.objects.filter(attempt_id=attempt_id, stage="FINAL").first()
            if final is not None:
                verify(final)
                if _common(admission) != _common(final):
                    raise cases.CaseConflict("ai_rerank_audit_integrity")
            values = dict(
                provider_id=guard.provider.provider_id,
                subject_id=actor.subject_id,
                auth_epoch=actor.auth_epoch,
                case_ref=case.public_ref,
                attempt_id=str(attempt_id),
                admission_digest=admission.digest,
                final_digest=final.digest if final else "",
            )

            def permit():
                try:
                    allowed = config[0].permits(**values)
                except Exception as exc:
                    raise cases.CaseConflict("ai_rerank_audit_read_denied") from exc
                if allowed is not True:
                    raise cases.CaseConflict("ai_rerank_audit_read_denied")
                _check_read_config(config)

            permit()
            yield {
                "attempt_id": str(attempt_id),
                "status": final.status if final else "INCOMPLETE",
                "task": admission.task,
                "task_version": admission.task_version,
                "prompt_version": admission.prompt_version,
                "schema_version": admission.schema_version,
                "model_id": admission.model_id,
                "model_version": admission.model_version,
                "adapter_version": admission.adapter_version,
                "provider_mode": admission.provider_mode,
                "profile_digest": admission.profile_digest,
                "context_digest": admission.context_digest,
                "batch_digest": admission.batch_digest,
                "admission_digest": admission.digest,
                "final_digest": final.digest if final else "",
                "rank_digest": final.rank_digest if final else "",
            }
            permit()
        _check_read_config(config)
