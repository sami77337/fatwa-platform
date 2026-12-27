"""Same-case exact native LessonVersion, without media or relation access."""

from contextlib import contextmanager
from contextvars import ContextVar

from django.apps import apps
from django.conf import settings
from django.utils import timezone

from apps.casework import services as cases

from .lesson_contract import lesson_projection
from .rights import Resource, require

_CHECKS = ContextVar("fatwa_lesson_collection_pins", default=())


@contextmanager
def projection_boundary():
    checks = []
    token = _CHECKS.set((*_CHECKS.get(), checks))
    try:
        yield
        for check in checks:
            check()
    finally:
        _CHECKS.reset(token)


def row_resource(case, identifier):
    if not apps.is_installed("apps.scholarly_links"):
        raise cases.CaseConflict("research_lesson_unavailable")
    from apps.scholarly_links.models import LessonVersion

    row = LessonVersion.objects.filter(pk=cases._uuid(identifier), lesson__series__case=case).first()
    if row is None:
        raise cases.CaseConflict("research_lesson_unavailable")
    return Resource("LESSON_VERSION", str(row.pk), row.sha256)


def _identity_snapshot(provider):
    method = getattr(provider, "projection_epoch", None)
    try:
        value = method() if callable(method) else None
    except Exception as exc:
        raise cases.CaseConflict("research_lesson_identity_snapshot_required") from exc
    if type(value) is not str or not 1 <= len(value) <= 131072:
        raise cases.CaseConflict("research_lesson_identity_snapshot_required")
    return (id(provider), provider.provider_id, value)


def authorized(case, actor, provider, resource):
    if resource != row_resource(case, resource.identifier):
        raise cases.CaseConflict("research_lesson_source_changed")
    from apps.scholarly_links import services as scholarly

    identity = _identity_snapshot(provider)
    require(actor, provider, case, "DISCOVER", resource)
    require(actor, provider, case, "READ_METADATA", resource)
    dto = scholarly.read_same_case_lesson_metadata(
        case_id=case.pk, lesson_version_id=resource.identifier,
        subject_id=actor.subject_id, provider=provider, synthetic_fixtures_only=True,
    )
    try:
        result = lesson_projection(dto, resource.identifier, resource.sha256)
    except ValueError as exc:
        raise cases.CaseConflict("research_lesson_source_changed") from exc
    guard = dto["_guard"]
    require(actor, provider, case, "DISCOVER", resource)
    require(actor, provider, case, "READ_METADATA", resource)
    guard.check()

    def final_pins():
        # Pure snapshots only here: no new permissions/identity callbacks after
        # later collection readers, HTML rendering or the final session guard.
        scholarly._enabled()
        try:
            unchanged = (
                getattr(settings, "FATWA_SCHOLARLY_LINKS_AUTHORITY", None) is guard.policy
                and _identity_snapshot(provider) == identity
                and guard.policy.projection_epoch() == guard.epoch
                and scholarly._same_case_lesson_metadata_pin(case.pk, resource.identifier) == dto["_pin"]
                and timezone.now() < guard.actor.valid_until
            )
        except Exception as exc:
            raise cases.CaseConflict("research_lesson_projection_changed") from exc
        if not unchanged:
            raise cases.CaseConflict("research_lesson_projection_changed")
        if guard.privacy_guard is not None:
            guard.privacy_guard.final_pins()

    final_pins()
    for checks in _CHECKS.get():
        checks.append(final_pins)
    from apps.staff_sessions.integration import retain_final_guard

    retain_final_guard(final_pins, failure=cases.CaseConflict,
                       code="research_lesson_projection_changed")
    return resource, result


def select(*, version_id, case, actor, provider):
    fresh, _ = authorized(case, actor, provider, row_resource(case, version_id))
    return fresh
