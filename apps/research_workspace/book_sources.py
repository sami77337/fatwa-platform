"""Exact same-case book resources, independently authorized by native Library.

The external SourceRights registry covers reference TOC and transcript sources;
it does not grant use of a canonical LibraryVersion. A BOOK_VERSION is a distinct
metadata pointer, never an implicit CITE, EXPORT, DOWNLOAD or publication grant.
"""

from contextlib import contextmanager
from contextvars import ContextVar

from django.apps import apps

from apps.casework import services as cases
from apps.platform_recovery.integration import mutation_service

from .book_contract import book_projection
from .rights import Resource, require

_CHECKS = ContextVar("fatwa_book_collection_pins", default=())


@contextmanager
def projection_boundary():
    """Revalidate every successfully displayed book after later reader callbacks."""
    checks = []
    token = _CHECKS.set((*_CHECKS.get(), checks))
    try:
        yield
        for check in checks:
            check()
    finally:
        _CHECKS.reset(token)


def row_resource(case, identifier):
    if not apps.is_installed("apps.research_library"):
        raise cases.CaseConflict("research_book_unavailable")
    from apps.research_library.models import LibraryVersion

    row = LibraryVersion.objects.filter(pk=cases._uuid(identifier), item__case=case).first()
    if row is None or row.payload.get("kind") != "BOOK":
        raise cases.CaseConflict("research_book_unavailable")
    return Resource("BOOK_VERSION", str(row.pk), row.digest)


def authorized(case, actor, provider, resource):
    """Require workspace grants before READ, then verify exact native DTO and final pins."""
    if resource != row_resource(case, resource.identifier):
        raise cases.CaseConflict("research_book_source_changed")
    from apps.research_library import services as library

    base = dict(case_id=case.pk, subject_id=actor.subject_id, provider=provider,
                synthetic_fixtures_only=True)
    require(actor, provider, case, "DISCOVER", resource)
    require(actor, provider, case, "READ_METADATA", resource)
    with library.staff_boundary(**base):
        boundary = library._SCOPES.get()[-1]
        dto = library.authorize_material(**base, version_id=resource.identifier, usage="READ")
        try:
            result = book_projection(dto, resource.identifier, resource.sha256)
        except ValueError as exc:
            raise cases.CaseConflict("research_book_source_changed") from exc
        require(actor, provider, case, "DISCOVER", resource)
        require(actor, provider, case, "READ_METADATA", resource)
    # Domain boundary has finished its live checks. Keep its pure snapshots
    # through collection-wide and native HTML projection and final session checks.
    for checks in _CHECKS.get():
        checks.append(boundary.final_pins)
    from apps.staff_sessions.integration import retain_final_guard

    retain_final_guard(boundary.final_pins, failure=cases.CaseConflict,
                       code="research_book_projection_changed")
    return resource, result


@mutation_service
def select(*, version_id, case, actor, provider):
    resource = row_resource(case, version_id)
    fresh, _ = authorized(case, actor, provider, resource)
    return fresh
