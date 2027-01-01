"""Default-off private native adapter for exact developer numbered editions.

No registry entry becomes a durable CitationAnchor or scientific approval.
Trusted code configures edition bytes and two independently current policies.
No user-supplied AccessContext, public route, source download, or AI access.
"""
import os
from contextlib import contextmanager
from dataclasses import asdict

from django.conf import settings

from apps.casework import services as cases
from apps.casework_web.access import RequestDirectory
from apps.delivery_queue.services import synthetic_queue_atomic
from apps.platform_recovery.integration import mutation_context, mutation_service

from .boundary import digest, enabled, scope
from .numbered_verse_registry import (
    AccessContext,
    EditionRegistry,
    RegistryDenied,
    VerseLocator,
)

FLAG = "FATWA_PRECISE_NUMBERED_VERSES_ENABLED"
REGISTRY = "FATWA_PRECISE_NUMBERED_VERSES_REGISTRY"


def _configured(provider):
    enabled()
    directory = getattr(settings, "FATWA_CASEWORK_IDENTITY_PROVIDER", None)
    if (
        os.environ.get("FATWA_PRODUCTION") != "0"
        or getattr(settings, FLAG, False) is not True
        or provider is None
        or not (provider is directory or (
            type(provider) is RequestDirectory and provider._provider is directory
        ))
    ):
        raise cases.CaseConflict("numbered_source_unavailable")
    registry = getattr(settings, REGISTRY, None)
    if type(registry) is not EditionRegistry or registry.authority is None:
        raise cases.CaseConflict("numbered_source_unavailable")
    return registry


def _epoch(registry):
    try:
        value = registry.authority.projection_epoch()
    except Exception as exc:
        raise cases.CaseConflict("numbered_source_unavailable") from exc
    if type(value) is not str or not 1 <= len(value) <= 131072:
        raise cases.CaseConflict("numbered_source_unavailable")
    return value


@mutation_context
@contextmanager
def projection(*, case_id, subject_id, provider, locator, action, synthetic_fixtures_only,
               case_versions=None):
    if type(locator) is not VerseLocator or synthetic_fixtures_only is not True:
        raise cases.CaseConflict("numbered_source_unavailable")
    registry = _configured(provider)
    authority = registry.authority
    epoch = _epoch(registry)
    # Whole typed locator, including edition and inclusive coordinate range,
    # becomes the resource digest. The edition digest is not a grant.
    locator_digest = digest({"schema": "numbered-verse-native.dev.v1",
                             "locator": asdict(locator)})
    citation_action = {"READ": "READ_SOURCE", "CITE": "CITE_SOURCE"}[action]
    with synthetic_queue_atomic():
        with scope(case_id=case_id, subject_id=subject_id, provider=provider,
                   synthetic_fixtures_only=True, restricted_case_ids=[case_id]) as guard:
            if guard.authority is authority:
                raise cases.CaseConflict("numbered_source_unavailable")
            if case_versions is not None:
                current_case, _ = guard.permit(case_id, "READ")
                if (current_case.revision, current_case.evidence_version) != case_versions:
                    raise cases.CaseConflict("numbered_source_unavailable")
            case, actor = guard.permit(case_id, citation_action, "NUMBERED_VERSE",
                                       locator_digest, locator.edition_digest)
            try:
                context = AccessContext(provider.provider_id, actor.subject_id, actor.role,
                                        actor.auth_epoch, case.public_ref)
                result = (registry.read(locator, context=context) if action == "READ"
                          else registry.cite_candidate(locator, context=context))
            except (RegistryDenied, ValueError) as exc:
                raise cases.CaseConflict("numbered_source_unavailable") from exc
            # Keep every real callback before the final source and case pins.
            guard.permit(case_id, citation_action, "NUMBERED_VERSE",
                         locator_digest, locator.edition_digest)
            # Native HTML rendering consumes this projection inside the same
            # case locks and source-policy lifetime, never after it.
            yield result

        def final_pins():
            current = _configured(provider)
            if current is not registry or current.authority is not authority or _epoch(current) != epoch:
                raise cases.CaseConflict("numbered_source_unavailable")
            guard.final_pins(verify_files=False)
            # Epoch callbacks can return the old snapshot while disabling or
            # replacing a configured authority. Re-read the live configuration
            # after *both* final epoch callbacks, without another callback.
            current = _configured(provider)
            if (
                current is not registry
                or current.authority is not authority
                or getattr(settings, "FATWA_PRECISE_CITATIONS_AUTHORITY", None) is not guard.authority
            ):
                raise cases.CaseConflict("numbered_source_unavailable")

        # Scope has invoked its citation/identity callbacks and closed privacy
        # readers. The outer canonical transaction retains the case locks.
        final_pins()
        from apps.private_media.links import retain_projection
        from apps.staff_sessions.integration import retain_final_guard

        retain_projection(final_pins)
        retain_final_guard(final_pins, failure=cases.CaseConflict,
                           code="numbered_source_unavailable")


def _project(**values):
    with projection(**values) as result:
        return result


@mutation_service
def read_numbered_verse(*, case_id, subject_id, provider, locator, synthetic_fixtures_only=False):
    """Exact READ projection; independent CITE is not implied."""
    return _project(case_id=case_id, subject_id=subject_id, provider=provider, locator=locator,
                    action="READ", synthetic_fixtures_only=synthetic_fixtures_only)


@mutation_service
def cite_numbered_verse_candidate(*, case_id, subject_id, provider, locator,
                                  synthetic_fixtures_only=False):
    """Exact coordinate candidate only; no copied verse bytes or saved citation."""
    return _project(case_id=case_id, subject_id=subject_id, provider=provider, locator=locator,
                    action="CITE", synthetic_fixtures_only=synthetic_fixtures_only)
