"""Ephemeral ordering of one existing, sealed, current citation batch.

Only optional metadata audit writes; no publication, retrieval or answer modification.
The only permitted adapter mode is synthetic; audit acceptance is mandatory.
"""
import json
import os
from contextlib import contextmanager
from hashlib import sha256
from time import monotonic
from uuid import uuid4

from django.conf import settings
from django.db import connection

from apps.casework import services as cases
from apps.delivery_queue.services import synthetic_queue_atomic
from apps.derived_maintenance.catalog import DerivedDenied
from apps.derived_maintenance.integration import cleared
from apps.mufti_review.identity import IdentityUnavailable
from apps.platform_recovery.integration import mutation_service
from apps.precise_citations import sources
from apps.precise_citations.boundary import digest, verify

from .authority import GatewayAuthority
from .contract import ProviderSpec
from .execution import invoke
from .models import CandidateBatch, GatewayOutcome, GatewayRun
from .rerank_audit import DatabaseRerankAudit
from .rerank_contract import (
    PROMPT,
    PROMPT_VERSION,
    SCHEMA_VERSION,
    TASK,
    TASK_VERSION,
    AuditEvent,
    RankCandidate,
    RankRequest,
    RerankAudit,
    RerankProvider,
    candidate_id,
    validate_ranking,
)
from .services import DEADLINE_SECONDS, IDENTIFIER, MAX_QUERY, authorized, validate_output


def configuration():
    if (os.environ.get("FATWA_PRODUCTION") != "0"
            or getattr(settings, "FATWA_AI_GATEWAY_ENABLED", False) is not True
            or getattr(settings, "FATWA_AI_CITATION_RERANK_ENABLED", False) is not True):
        raise cases.CaseConflict("ai_rerank_disabled")
    authority = getattr(settings, "FATWA_AI_RERANK_AUTHORITY", None)
    provider = getattr(settings, "FATWA_AI_RERANK_PROVIDER", None)
    audit = getattr(settings, "FATWA_AI_RERANK_AUDIT", None)
    if (not isinstance(authority, GatewayAuthority)
            or not isinstance(provider, RerankProvider)
            or not isinstance(audit, RerankAudit)):
        raise cases.CaseConflict("ai_rerank_configuration_required")
    # Durable audit admission/final acceptance is itself a current permission.
    # Check it at every pure config revalidation, not only at record() time:
    # source/identity/authority callbacks may revoke the flag after the insert
    # but before the outer transaction commits or releases the provider result.
    if (isinstance(audit, DatabaseRerankAudit)
            and getattr(settings, "FATWA_AI_RERANK_AUDIT_DURABLE_ENABLED", False) is not True):
        raise cases.CaseConflict("ai_rerank_durable_audit_disabled")
    try:
        epoch, spec = authority.projection_epoch(), provider.spec
    except Exception as exc:
        raise cases.CaseConflict("ai_rerank_configuration_invalid") from exc
    if (type(epoch) is not str or not 1 <= len(epoch) <= 131072
            or type(spec) is not ProviderSpec or spec.mode != "SYNTHETIC"
            or any(type(v) is not str or not IDENTIFIER.fullmatch(v)
                   for v in (spec.key, spec.model_id, spec.model_version, spec.adapter_version))):
        raise cases.CaseConflict("ai_rerank_configuration_invalid")
    killed = getattr(settings, "FATWA_AI_DISABLED_PROVIDERS", frozenset())
    if type(killed) not in (set, frozenset) or spec.key in killed:
        raise cases.CaseConflict("ai_rerank_provider_disabled")
    return authority, epoch, provider, spec, audit


def check_config(saved):
    current = configuration()
    if (any(current[i] is not saved[i] for i in (0, 2, 4))
            or current[1] != saved[1] or current[3] != saved[3]):
        raise cases.CaseConflict("ai_rerank_projection_changed")


class AuditUnavailable(cases.CaseConflict):
    """The configured audit could not accept the metadata-only event."""


def emit(config, attempt, binding, status, run_id, batch_digest, ranking=()):
    event = AuditEvent(attempt, TASK, TASK_VERSION, PROMPT_VERSION, SCHEMA_VERSION,
                       config[3], binding, status, digest(ranking) if ranking else "",
                       run_id=str(run_id), batch_digest=batch_digest)
    try:
        accepted = config[4].record(event)
    except Exception as exc:
        raise AuditUnavailable("ai_rerank_audit_unavailable") from exc
    if accepted is not True:
        raise AuditUnavailable("ai_rerank_audit_unavailable")


@contextmanager
def current_batch(base, run_id, expected_batch_digest, query_digest, config):
    run = GatewayRun.objects.filter(pk=run_id, case_id=base["case_id"]).first()
    if run is None or run.query_digest != query_digest:
        raise cases.CaseConflict("ai_rerank_exact_run_required")
    with authorized(base, revision=run.expected_revision, evidence=run.expected_evidence_version,
                    query_digest=query_digest, run=run) as ctx:
        outcome = GatewayOutcome.objects.filter(run=run).first()
        batch = CandidateBatch.objects.filter(run=run).first()
        if (outcome is None or outcome.status != "SUCCEEDED" or batch is None
                or batch.digest != expected_batch_digest or cleared("AI_CANDIDATES", run.pk)):
            raise cases.CaseConflict("ai_rerank_batch_unavailable")
        verify(outcome)
        verify(batch)
        if digest(batch.entries) != outcome.output_digest:
            raise cases.CaseConflict("ai_rerank_batch_changed")
        entries = validate_output(json.dumps({"candidates": batch.entries}).encode(), run)
        if not entries:
            raise cases.CaseConflict("ai_rerank_batch_empty")
        spec = config[3]
        actor, case, guard = ctx["actor"], ctx["case"], ctx["guard"]
        grants = []

        def permit(action, kind, identifier, resource_digest):
            values = dict(provider_id=guard.provider.provider_id, subject_id=actor.subject_id,
                          auth_epoch=actor.auth_epoch, case_ref=case.public_ref,
                          action=action, task=TASK, destination_provider=spec.key,
                          model_id=spec.model_id, model_version=spec.model_version,
                          resource_kind=kind, resource_id=identifier, resource_digest=resource_digest)
            grants.append(values)

        permit("USE", "CASE", str(case.pk), "")
        permit("PROCESS_CONTEXT", "DRAFT_FRAGMENT", query_digest, query_digest)
        permit("PROCESS_CONTEXT", "CANDIDATE_BATCH", str(batch.pk), batch.digest)
        permit("PROCESS_CONTEXT", run.source["kind"], run.source["id"], run.source["digest"])

        def reauthorize():
            for values in grants:
                try:
                    accepted = config[0].permits(**values)
                except Exception as exc:
                    raise cases.CaseConflict("ai_rerank_authority_unavailable") from exc
                if accepted is not True:
                    raise cases.CaseConflict("ai_rerank_processing_denied")
            check_config(config)

        # Candidate text is read only after independently permitting every exact ID.
        pins = []
        for i, entry in enumerate(entries):
            pin = {**run.source, "locator": sources.locator("TEXT", entry["start"], entry["end"])}
            identifier = candidate_id(batch.digest, i)
            permit("PROCESS_CONTEXT", "CANDIDATE", identifier, digest(pin))
            pins.append((identifier, pin))
        reauthorize()
        candidates = tuple(RankCandidate(identifier, sources.read(
            guard, pin, owner_case_id=case.pk)["selected"]) for identifier, pin in pins)
        binding = digest([TASK_VERSION, PROMPT_VERSION, SCHEMA_VERSION, str(run.pk),
                          run.digest, outcome.digest, batch.digest, query_digest,
                          spec.key, spec.model_id, spec.model_version, spec.adapter_version,
                          [(c.candidate_id, sha256(c.text.encode()).hexdigest()) for c in candidates]])
        yield candidates, binding, ctx["snapshot"]
        reauthorize()
    # Existing source/privacy callbacks run on authorized exit; repeat pure AI config last.
    check_config(config)


@mutation_service
def rerank(*, case_id, subject_id, provider, run_id, expected_batch_digest, query,
           synthetic_fixtures_only=False):
    if connection.in_atomic_block or synthetic_fixtures_only is not True:
        raise cases.CaseConflict("ai_rerank_outer_synthetic_boundary_required")
    if (type(query) is not str or not query.strip() or len(query) > MAX_QUERY
            or any(ord(c) < 32 and c not in "\t\n\r" for c in query)
            or type(expected_batch_digest) is not str
            or len(expected_batch_digest) != 64
            or any(c not in "0123456789abcdef" for c in expected_batch_digest)):
        raise cases.CaseConflict("ai_rerank_input_invalid")
    run_id = cases._uuid(run_id)
    base = dict(case_id=cases._uuid(case_id), subject_id=subject_id, provider=provider,
                synthetic_fixtures_only=True)
    query_digest = sha256(query.encode()).hexdigest()
    config = configuration()
    attempt = str(uuid4())
    # An outer owned atomic retains the admission write through every current
    # authority/source callback, including the pure check after authorized exit.
    # If admission rolls back, no durable attempt exists and no provider runs.
    with synthetic_queue_atomic():
        with current_batch(base, run_id, expected_batch_digest, query_digest, config) as initial:
            candidates, binding, _ = initial
            emit(config, attempt, binding, "ADMITTED", run_id, expected_batch_digest)
    # Same worker-slot/deadline policy as existing citation execution.
    deadline = monotonic() + DEADLINE_SECONDS
    request = RankRequest(TASK, TASK_VERSION, PROMPT_VERSION, SCHEMA_VERSION, PROMPT,
                          query, candidates, deadline)
    status, ranking = "PROVIDER_FAILED", ()
    try:
        returned, raw = invoke(config[2], request, timeout=DEADLINE_SECONDS)
        if returned and monotonic() <= deadline:
            try:
                ranking = validate_ranking(raw, tuple(c.candidate_id for c in candidates))
                status = "SUCCEEDED" if ranking else "ABSTAINED"
            except ValueError:
                status = "OUTPUT_REJECTED"
    except Exception:
        status = "PROVIDER_FAILED"
    try:
        # The durable terminal is provisional inside this transaction until
        # every final rights check completes. Rollback leaves ADMITTED only.
        with synthetic_queue_atomic():
            with current_batch(base, run_id, expected_batch_digest, query_digest, config) as fresh:
                if fresh != initial:
                    raise cases.CaseConflict("ai_rerank_current_batch_changed")
                emit(config, attempt, binding, status, run_id, expected_batch_digest, ranking)
    except AuditUnavailable as exc:
        emit(config, attempt, binding, "ABORTED", run_id, expected_batch_digest)
        raise exc
    except (cases.CaseConflict, IdentityUnavailable, DerivedDenied) as exc:
        emit(config, attempt, binding, "REVOKED", run_id, expected_batch_digest)
        raise cases.CaseConflict("ai_rerank_current_trust_revoked") from exc
    except Exception as exc:
        emit(config, attempt, binding, "ABORTED", run_id, expected_batch_digest)
        raise cases.CaseConflict("ai_rerank_aborted") from exc
    return {"status": status, "ranking": ranking, "candidate_batch_digest": expected_batch_digest,
            "audit_attempt_id": attempt}
