"""Default-off case-scoped service for exact neutral hadith source candidates.

Trusted server code configures the registry and independent rights policies.
No route, persisted citation, approval, grading, publication or export.
"""

import os
from dataclasses import asdict

from django.conf import settings

from apps.casework import services as cases
from apps.delivery_queue.services import synthetic_queue_atomic
from apps.platform_recovery.integration import mutation_service

from .boundary import digest, enabled, scope
from .hadith_reference import HadithLocator, HadithRegistry
from .numbered_verse_registry import AccessContext

FLAG = "FATWA_PRECISE_HADITH_ENABLED"
REGISTRY = "FATWA_PRECISE_HADITH_REGISTRY"
DENIED = "hadith_source_unavailable"


def _configured(provider):
    enabled()
    if (
        os.environ.get("FATWA_PRODUCTION") != "0"
        or getattr(settings, FLAG, False) is not True
        or provider is None
        or getattr(settings, "FATWA_CASEWORK_IDENTITY_PROVIDER", None) is not provider
    ):
        raise cases.CaseConflict(DENIED)
    registry = getattr(settings, REGISTRY, None)
    if type(registry) is not HadithRegistry or registry._authority is None:
        raise cases.CaseConflict(DENIED)
    return registry


def _epoch(registry):
    # Reuse the exact registry's strict, currently configured epoch contract.
    try:
        return registry._epoch()
    except ValueError as exc:
        raise cases.CaseConflict(DENIED) from exc


def _project(*, case_id, subject_id, provider, locator, action, synthetic_fixtures_only):
    if type(locator) is not HadithLocator or synthetic_fixtures_only is not True:
        raise cases.CaseConflict(DENIED)
    registry = _configured(provider)
    authority = registry._authority
    epoch = _epoch(registry)
    locator_digest = digest({"schema": "hadith-native.dev.v1", "locator": asdict(locator)})
    citation_action = {"READ": "READ_SOURCE", "CITE": "CITE_SOURCE"}[action]

    with synthetic_queue_atomic():
        with scope(
            case_id=case_id,
            subject_id=subject_id,
            provider=provider,
            synthetic_fixtures_only=True,
            restricted_case_ids=[case_id],
        ) as guard:
            # Two independent authorities, never a shared permissive policy.
            if guard.authority is authority:
                raise cases.CaseConflict(DENIED)
            case, actor = guard.permit(
                case_id, citation_action, "HADITH", locator_digest, locator.binding_digest
            )
            try:
                context = AccessContext(
                    provider.provider_id, actor.subject_id, actor.role, actor.auth_epoch,
                    case.public_ref,
                )
                result = (
                    registry.read(locator, context=context) if action == "READ"
                    else registry.cite_candidate(locator, context=context)
                )
            except ValueError as exc:
                raise cases.CaseConflict(DENIED) from exc
            # A later citation/identity callback may revoke the independent grant.
            guard.permit(
                case_id, citation_action, "HADITH", locator_digest, locator.binding_digest
            )

        def final_pins():
            # Scope has finished its callbacks. Keep the case/provider/session
            # and source-rights generation pinned until final response checks.
            guard.final_pins(verify_files=False)
            current = _configured(provider)
            if (
                current is not registry
                or current._authority is not authority
                or _epoch(current) != epoch
            ):
                raise cases.CaseConflict(DENIED)
            # A final epoch callback can return the old snapshot while
            # disabling or replacing the configured registry or authority.
            current = _configured(provider)
            if (
                current is not registry
                or current._authority is not authority
                or getattr(settings, "FATWA_PRECISE_CITATIONS_AUTHORITY", None) is not guard.authority
            ):
                raise cases.CaseConflict(DENIED)

        final_pins()
        from apps.private_media.links import retain_projection
        from apps.staff_sessions.integration import retain_final_guard

        retain_projection(final_pins)
        retain_final_guard(final_pins, failure=cases.CaseConflict, code=DENIED)
        return result


@mutation_service
def read_hadith(*, case_id, subject_id, provider, locator, synthetic_fixtures_only=False):
    """One exact row plus notice, authorized for READ only."""
    return _project(
        case_id=case_id, subject_id=subject_id, provider=provider, locator=locator,
        action="READ", synthetic_fixtures_only=synthetic_fixtures_only,
    )


@mutation_service
def cite_hadith_candidate(*, case_id, subject_id, provider, locator, synthetic_fixtures_only=False):
    """Coordinate candidate only, never source text, persisted citation or approval."""
    return _project(
        case_id=case_id, subject_id=subject_id, provider=provider, locator=locator,
        action="CITE", synthetic_fixtures_only=synthetic_fixtures_only,
    )
