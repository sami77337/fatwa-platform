"""Synthetic-only ephemeral reviewed-list tag suggestions from one original question."""

import os
from contextlib import contextmanager
from time import monotonic

from django.apps import apps
from django.conf import settings
from django.db import connection

from apps.casework import services as cases
from apps.casework.models import CaseEvidence
from apps.data_privacy import integration as privacy
from apps.data_privacy import services as privacy_policy
from apps.delivery_queue.services import synthetic_queue_atomic
from apps.platform_recovery.integration import mutation_context, mutation_service
from apps.precise_citations.boundary import scope
from apps.research_library import services as library

from .authority import GatewayAuthority
from .contract import ProviderSpec
from .execution import invoke
from .services import DEADLINE_SECONDS
from .tag_contract import (
    HEX,
    MAX_WINDOW,
    PROMPT,
    PROMPT_VERSION,
    SCHEMA_VERSION,
    TASK,
    TASK_VERSION,
    TagProvider,
    TagRequest,
    catalogue_digest,
    digest,
    identifier,
    validate_candidates,
)


def require_enabled():
    if (
        os.environ.get("FATWA_PRODUCTION") != "0"
        or getattr(settings, "FATWA_AI_GATEWAY_ENABLED", False) is not True
        or getattr(settings, "FATWA_AI_TAG_CANDIDATES_ENABLED", False) is not True
    ):
        raise cases.CaseConflict("ai_tag_disabled")


def configuration():
    require_enabled()
    authority = getattr(settings, "FATWA_AI_TAG_AUTHORITY", None)
    provider = getattr(settings, "FATWA_AI_TAG_PROVIDER", None)
    catalogue = getattr(settings, "FATWA_AI_TAG_REVIEWED_CATALOGUE", None)
    if not isinstance(authority, GatewayAuthority) or not isinstance(provider, TagProvider):
        raise cases.CaseConflict("ai_tag_configuration_required")
    killed = getattr(settings, "FATWA_AI_DISABLED_PROVIDERS", frozenset())
    if type(killed) not in (set, frozenset):
        raise cases.CaseConflict("ai_tag_provider_disabled")
    killed_snapshot = frozenset(killed)
    try:
        epoch, spec, seal = authority.projection_epoch(), provider.spec, catalogue_digest(catalogue)
    except Exception as exc:
        raise cases.CaseConflict("ai_tag_configuration_invalid") from exc
    if (
        type(epoch) is not str
        or not 1 <= len(epoch) <= 131072
        or type(spec) is not ProviderSpec
        or spec.mode != "SYNTHETIC"
        or not all(
            identifier(v)
            for v in (spec.key, spec.model_id, spec.model_version, spec.adapter_version)
        )
    ):
        raise cases.CaseConflict("ai_tag_configuration_invalid")
    current_killed = getattr(settings, "FATWA_AI_DISABLED_PROVIDERS", frozenset())
    require_enabled()
    # No provider or authority callbacks after these identity and mode pins.
    if (
        getattr(settings, "FATWA_AI_TAG_AUTHORITY", None) is not authority
        or getattr(settings, "FATWA_AI_TAG_PROVIDER", None) is not provider
        or getattr(settings, "FATWA_AI_TAG_REVIEWED_CATALOGUE", None) is not catalogue
        or type(current_killed) not in (set, frozenset)
        or frozenset(current_killed) != killed_snapshot
    ):
        raise cases.CaseConflict("ai_tag_projection_changed")
    if spec.key in killed_snapshot:
        raise cases.CaseConflict("ai_tag_provider_disabled")
    return authority, epoch, provider, spec, catalogue, seal, killed_snapshot


def check_config(saved):
    live = configuration()
    if any(live[i] is not saved[i] for i in (0, 2, 4)) or any(
        live[i] != saved[i] for i in (1, 3, 5, 6)
    ):
        raise cases.CaseConflict("ai_tag_projection_changed")


def reject_linked_original(evidence):
    # The exact derived-source grants for copied material have not yet been
    # defined for this task. Do not substitute case/grant or classification rights.
    for label in (
        "case_attachments.CaseAttachment",
        "transcript_case_links.TranscriptLink",
        "source_case_intake.EvidenceBinding",
    ):
        if (
            apps.is_installed("apps." + label.split(".")[0])
            and apps.get_model(label).objects.filter(evidence_id=evidence.pk).exists()
        ):
            raise cases.CaseConflict("ai_tag_linked_source_unsupported")


def retain_response_pins(config, base, snapshot, *guard_pairs):
    """Keep exact domain pins through the outer session authority's last callbacks.

    The authority and identity epochs are specified as pure, current revisions;
    never re-run provider generation or processing callbacks here.
    """
    def final():
        check_config(config)
        for guard, privacy_guard in guard_pairs:
            guard.final_pins(verify_files=False)
            privacy_guard.final_pins()
        pin, text = snapshot[8], snapshot[9]
        evidence_id, version, source_digest, start, end = pin
        evidence = CaseEvidence.objects.filter(
            pk=evidence_id, case_id=base["case_id"], kind="ORIGINAL", version=version,
        ).first()
        if (
            evidence is None
            or evidence.text_sha256 != source_digest
            or cases._digest(evidence.text) != source_digest
            or evidence.text[start:end] != text
        ):
            raise cases.CaseConflict("ai_tag_response_source_changed")
        reject_linked_original(evidence)
        # Other final pins may observe callbacks that change live settings.
        killed = getattr(settings, "FATWA_AI_DISABLED_PROVIDERS", frozenset())
        require_enabled()
        if (
            getattr(settings, "FATWA_AI_TAG_HTTP_ENABLED", False) is not True
            or getattr(settings, "FATWA_AI_TAG_AUTHORITY", None) is not config[0]
            or getattr(settings, "FATWA_AI_TAG_PROVIDER", None) is not config[2]
            or getattr(settings, "FATWA_AI_TAG_REVIEWED_CATALOGUE", None) is not config[4]
            or type(killed) not in (set, frozenset)
            or frozenset(killed) != config[6]
        ):
            raise cases.CaseConflict("ai_tag_response_configuration_changed")

    final()
    from apps.private_media.links import retain_projection
    from apps.staff_sessions.integration import retain_final_guard

    retain_projection(final)
    retain_final_guard(final, failure=cases.CaseConflict, code="ai_tag_response_unavailable")


@privacy.contextual
@contextmanager
def selected(
    base,
    config,
    expected_revision,
    expected_evidence_version,
    evidence_id,
    source_digest,
    start,
    end,
    expected_catalogue_digest,
):
    privacy_guard = privacy_policy.SCOPES.get()[-1]
    with scope(**base, restricted_case_ids=[base["case_id"]]) as guard:
        case, actor = guard.permit(base["case_id"], "EDIT")
        cases._versions(case, expected_revision, expected_evidence_version)
        catalogue, cat_seal = config[4], config[5]
        if catalogue.reviewer_id == actor.subject_id or cat_seal != expected_catalogue_digest:
            raise cases.CaseConflict("ai_tag_exact_independent_catalogue_required")
        evidence = case.evidence.filter(pk=evidence_id, version=1, kind="ORIGINAL").first()
        if evidence is None or evidence.text_sha256 != source_digest:
            raise cases.CaseConflict("ai_tag_exact_original_required")
        reject_linked_original(evidence)
        # Conditional classification makes case and source READ/AI separate;
        # no labelled source may escape a current privacy policy.
        privacy_pins = tuple(
            privacy.staff("CASE", case.pk, provider=guard.provider, actor=actor, action=action)
            for action in ("READ", "AI")
        )
        spec = config[3]
        pin = (str(evidence.pk), evidence.version, source_digest, start, end)
        range_seal = digest(pin)
        permits = (
            ("USE", "CASE", str(case.pk), ""),
            ("PROCESS_CONTEXT", "TAG_CATALOGUE", catalogue.catalogue_id, cat_seal),
            ("PROCESS_CONTEXT", "CASE_EVIDENCE", str(evidence.pk), source_digest),
            ("PROCESS_CONTEXT", "CASE_EVIDENCE_RANGE", range_seal, range_seal),
        )

        def authorize():
            for action, kind, resource_id, resource_digest in permits:
                try:
                    allowed = config[0].permits(
                        provider_id=guard.provider.provider_id,
                        subject_id=actor.subject_id,
                        auth_epoch=actor.auth_epoch,
                        case_ref=case.public_ref,
                        action=action,
                        task=TASK,
                        destination_provider=spec.key,
                        model_id=spec.model_id,
                        model_version=spec.model_version,
                        resource_kind=kind,
                        resource_id=resource_id,
                        resource_digest=resource_digest,
                    )
                except Exception as exc:
                    raise cases.CaseConflict("ai_tag_authority_unavailable") from exc
                if allowed is not True:
                    raise cases.CaseConflict("ai_tag_processing_denied")
            check_config(config)

        authorize()
        if end > len(evidence.text) or cases._digest(evidence.text) != source_digest:
            raise cases.CaseConflict("ai_tag_source_changed")
        text = evidence.text[start:end]
        if not text.strip():
            raise cases.CaseConflict("ai_tag_empty_range")
        privacy_state = None
        if any(v is not None for v in privacy_pins):
            policy, epoch = privacy_policy.policy()
            privacy_state = (id(policy), epoch)
        snapshot = (
            case.pk,
            case.revision,
            case.evidence_version,
            library._actor(actor),
            guard.identity_state,
            guard.directory_state,
            id(guard.authority),
            guard.epoch,
            pin,
            text,
            privacy_pins,
            privacy_state,
        )
        yield snapshot, guard, privacy_guard, text
        authorize()
        # These are immutable original rows under the canonical case lock; the
        # copied-source relation is independently rechecked after callbacks.
        reject_linked_original(evidence)
    reject_linked_original(evidence)
    cases._verify(case)
    check_config(config)


@mutation_context
@contextmanager
def suggestion_projection(
    *,
    case_id,
    subject_id,
    provider,
    expected_revision,
    expected_evidence_version,
    evidence_id,
    source_digest,
    start,
    end,
    expected_catalogue_digest,
    synthetic_fixtures_only=False,
    retain_http_response=False,
):
    """Hold current source and authority pins through the caller's response rendering."""
    if connection.in_atomic_block or synthetic_fixtures_only is not True:
        raise cases.CaseConflict("ai_tag_outer_synthetic_boundary_required")
    if (
        type(start) is not int
        or type(end) is not int
        or not 0 <= start < end
        or end - start > MAX_WINDOW
        or type(source_digest) is not str
        or HEX.fullmatch(source_digest) is None
        or type(expected_catalogue_digest) is not str
        or HEX.fullmatch(expected_catalogue_digest) is None
        or type(expected_revision) is not int
        or type(expected_evidence_version) is not int
    ):
        raise cases.CaseConflict("ai_tag_invalid_input")
    base = dict(
        case_id=cases._uuid(case_id),
        subject_id=subject_id,
        provider=provider,
        synthetic_fixtures_only=True,
    )
    evidence_id = cases._uuid(evidence_id)
    config = configuration()
    arguments = (
        base,
        config,
        expected_revision,
        expected_evidence_version,
        evidence_id,
        source_digest,
        start,
        end,
        expected_catalogue_digest,
    )
    with synthetic_queue_atomic():
        with selected(*arguments) as initial:
            snapshot, initial_guard, initial_privacy, text = initial
        check_config(config)
    # HTTP can be disabled by the initial authority callbacks even while the
    # independent service task remains enabled. Do not start its provider then.
    if retain_http_response and getattr(settings, "FATWA_AI_TAG_HTTP_ENABLED", False) is not True:
        raise cases.CaseConflict("ai_tag_http_disabled")
    deadline = monotonic() + DEADLINE_SECONDS
    request = TagRequest(
        TASK,
        TASK_VERSION,
        SCHEMA_VERSION,
        PROMPT_VERSION,
        PROMPT,
        config[5],
        config[4].entries,
        start,
        end,
        text,
        deadline,
    )
    status, candidates = "PROVIDER_FAILED", ()
    try:
        returned, raw = invoke(config[2], request, timeout=DEADLINE_SECONDS)
        if returned and monotonic() <= deadline:
            try:
                candidates = validate_candidates(raw, config[4], start, end, text)
                status = "CANDIDATES" if candidates else "ABSTAINED"
            except ValueError:
                status = "OUTPUT_REJECTED"
    except Exception:
        status = "PROVIDER_FAILED"
    result = {
        "status": status,
        "review_state": "UNREVIEWED",
        "catalogue_id": config[4].catalogue_id,
        "catalogue_version": config[4].version,
        "catalogue_digest": config[5],
        "source": {
            "kind": "ORIGINAL",
            "evidence_id": str(evidence_id),
            "digest": source_digest,
            "revision": expected_revision,
            "evidence_version": expected_evidence_version,
            "start": start,
            "end": end,
        },
        "candidates": tuple(
            {"tag_id": v.tag_id, "start": v.start, "end": v.end} for v in candidates
        ),
    }
    with synthetic_queue_atomic():
        with selected(*arguments) as current:
            if current[0] != snapshot:
                raise cases.CaseConflict("ai_tag_current_source_changed")
            labels = {tag.tag_id: tag.label for tag in config[4].entries}
            rows = tuple(
                {
                    **entry,
                    "label": labels[entry["tag_id"]],
                    "text": current[3][entry["start"] - start : entry["end"] - start],
                }
                for entry in result["candidates"]
            )
            yield result, rows
        # Recheck the original admission, not merely freshly issued grants.
        initial_guard.final_pins()
        initial_privacy.final_pins()
        current[1].final_pins()
        current[2].final_pins()
        check_config(config)
        if retain_http_response:
            retain_response_pins(
                config, base, snapshot, (initial_guard, initial_privacy),
                (current[1], current[2]),
            )


@mutation_service
def suggest(**kwargs):
    """Service-only API retains its original ephemeral candidate schema."""
    with suggestion_projection(**kwargs) as (result, _):
        return result


@mutation_context
@contextmanager
def preparation_projection(*, case_id, subject_id, provider, expected_revision,
                           expected_evidence_version, start, end,
                           synthetic_fixtures_only=False,
                           retain_http_response=False):
    """Resolve only one native ORIGINAL locator; no provider call and no write."""
    if (
        connection.in_atomic_block
        or synthetic_fixtures_only is not True
        or type(start) is not int
        or type(end) is not int
        or not 0 <= start < end
        or end - start > MAX_WINDOW
        or type(expected_revision) is not int
        or type(expected_evidence_version) is not int
    ):
        raise cases.CaseConflict("ai_tag_invalid_input")
    base = dict(case_id=cases._uuid(case_id), subject_id=subject_id,
                provider=provider, synthetic_fixtures_only=True)
    config = configuration()
    # Only metadata before the retained native scope; original bytes and all
    # rendering are inside selected(), where exact authority is checked.
    rows = list(CaseEvidence.objects.filter(case_id=base["case_id"], kind="ORIGINAL", version=1)
                .values_list("pk", "text_sha256")[:2])
    if len(rows) != 1:
        raise cases.CaseConflict("ai_tag_exact_original_required")
    evidence_id, source_digest = rows[0]
    arguments = (
        base, config, expected_revision, expected_evidence_version, evidence_id,
        source_digest, start, end, config[5],
    )
    with synthetic_queue_atomic():
        with selected(*arguments) as current:
            yield {
                "source": {
                    "evidence_id": str(evidence_id),
                    "digest": source_digest,
                    "revision": expected_revision,
                    "evidence_version": expected_evidence_version,
                    "start": start,
                    "end": end,
                },
                "catalogue_id": config[4].catalogue_id,
                "catalogue_version": config[4].version,
                "catalogue_digest": config[5],
                "text": current[3],
            }
        current[1].final_pins()
        current[2].final_pins()
        check_config(config)
        if retain_http_response:
            retain_response_pins(config, base, current[0], (current[1], current[2]))
