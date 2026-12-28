"""Default-off, backend-only candidate projection on the native search boundary."""
from dataclasses import asdict

from django.conf import settings
from django.utils import timezone

from apps.casework import services as cases
from apps.platform_recovery.integration import mutation_service

from . import governance_pins, policy, semantic_contract as contract, services
from .text import digest, query


def _configured():
    policy.enabled()
    if getattr(settings, "FATWA_SEMANTIC_CANDIDATES_ENABLED", False) is not True:
        raise cases.CaseConflict("semantic_candidates_disabled")
    ranker = getattr(settings, "FATWA_SEMANTIC_CANDIDATES_RANKER", None)
    pin = getattr(settings, "FATWA_SEMANTIC_CANDIDATES_PIN", None)
    if not isinstance(ranker, contract.LocalRanker):
        raise cases.CaseConflict("semantic_ranker_unconfigured")
    try:
        contract.validate_pin(pin, now=timezone.now())
        current = ranker.projection_pin()
        contract.validate_pin(current, now=timezone.now())
    except Exception:
        raise cases.CaseConflict("semantic_ranker_pin_invalid_or_expired") from None
    if current != pin:
        raise cases.CaseConflict("semantic_ranker_pin_changed")
    return ranker, pin


def _assert_snapshot(initial):
    ranker, pin = _configured()
    if ranker is not initial[0] or pin != initial[1]:
        raise cases.CaseConflict("semantic_ranker_pin_changed")


@mutation_service
def candidates(*, value, scope="CASE", kind="ALL", limit=contract.MAX_RESULTS, **base):
    """Return unjudged candidates, never text, scores, answers or authority.

    No remote provider is implemented or configured by this function. The ranker
    is server-owned and must use an offline, exact-pin-keyed local index. The
    normal source-open service independently reauthorizes an elected ID.
    This is a distinct API, not a new exposed search mode or replacement for FTS.
    """
    if (
        base.get("provider") is None
        or base["provider"] is not getattr(settings, "FATWA_CASEWORK_IDENTITY_PROVIDER", None)
    ):
        raise cases.CaseConflict("semantic_configured_identity_required")
    query(value, "FTS")
    if (
        type(scope) is not str or scope not in {"CASE", "SCOPED"}
        or type(kind) is not str or kind not in services.KINDS
        or type(limit) is not int or not 1 <= limit <= contract.MAX_RESULTS
    ):
        raise cases.CaseConflict("semantic_request_invalid_or_capacity")
    with policy.boundary(**base, action="SEARCH", scope=scope) as context:
        result = in_context(context, value=value, kind=kind, limit=limit)
        result.pop("ranker_pin_digest")
        return result


def pin_digest(pin):
    return digest({**asdict(pin), "valid_until": pin.valid_until.isoformat()})


def in_context(context, *, value, kind="ALL", limit=contract.MAX_RESULTS):
    """Rank against the already authorized Search scope; rendering stays guarded."""
    if context.action != "SEARCH":
        raise cases.CaseConflict("semantic_request_invalid_or_capacity")
    governance_pins.require_configured_identity(context.provider)
    query(value, "FTS")
    if kind not in services.KINDS or type(limit) is not int or not 1 <= limit <= contract.MAX_RESULTS:
        raise cases.CaseConflict("semantic_request_invalid_or_capacity")
    initial = _configured()
    # This exact configuration is compared again after all native authorization
    # and byte-validation callbacks, inside the existing locked projection.
    context.semantic_snapshot = initial
    handles = []
    case_by_document = {}
    for case in context.cases.values():
        previous = context.documents.get(str(case.pk))
        generation, available, status = services._case_data(context, case)
        if previous is not None and previous != context.documents[str(case.pk)]:
            raise cases.CaseConflict("search_current_sources_changed")
        if status["state"] != "CURRENT":
            raise cases.CaseConflict("semantic_index_not_current")
        for identifier, source in available.items():
            if kind == "ALL" or source.kind == kind:
                if len(handles) >= contract.MAX_CANDIDATES:
                    raise cases.CaseConflict("semantic_request_invalid_or_capacity")
                handles.append(
                    contract.Candidate(identifier, str(generation.pk), digest(source.pin))
                )
                case_by_document[identifier] = str(case.pk)
    _assert_snapshot(initial)
    try:
        request = contract.make_request(
            pin=initial[1], query=value, candidates=tuple(handles), limit=limit,
            now=timezone.now(),
        )
    except contract.ContractError as exc:
        raise cases.CaseConflict(str(exc)) from None
    ranked = ()
    if request.candidates:
        try:
            response = initial[0].rank(request)
        except Exception:
            raise cases.CaseConflict("semantic_ranker_unavailable") from None
        _assert_snapshot(initial)
        try:
            ranked = contract.validate_response(request, response, now=timezone.now())
        except contract.ContractError as exc:
            raise cases.CaseConflict(str(exc)) from None
    result = {
        "profile": contract.PROFILE,
        "status": "UNJUDGED_CANDIDATES",
        "model_id": request.pin.model_id,
        "model_sha256": request.pin.model_sha256,
        "index_sha256": request.pin.index_sha256,
        "source_manifest_sha256": request.pin.source_manifest_sha256,
        "candidates": [
            {**asdict(candidate), "case_id": case_by_document[candidate.document_id]}
            for candidate in ranked
        ],
        "relevance_verified": False,
        "promotion_performed": False,
    }
    result["ranker_pin_digest"] = pin_digest(initial[1])
    return result
