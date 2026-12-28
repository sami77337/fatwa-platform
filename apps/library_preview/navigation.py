"""Public entry points are visible only in the explicitly enabled composition."""

from urllib.parse import urlencode

from django.apps import apps
from django.conf import settings
from django.urls import NoReverseMatch, reverse

from apps.editorial_search.query_terms import normalize_editorial_search


def teaching_catalog_url():
    if (
        not apps.is_installed("apps.public_teaching")
        or getattr(settings, "FATWA_PUBLIC_TEACHING_ENABLED", False) is not True
        or getattr(settings, "FATWA_PUBLIC_TEACHING_PUBLIC_ENABLED", False) is not True
    ):
        return ""
    try:
        return reverse("teaching_catalog")
    except NoReverseMatch:
        return ""


def collections_catalog_url():
    if (
        not apps.is_installed("apps.public_collections")
        or getattr(settings, "FATWA_PUBLIC_COLLECTIONS_ENABLED", False) is not True
    ):
        return ""
    try:
        return reverse("public_collections:index")
    except NoReverseMatch:
        return ""


def requester_intake_url():
    """Advertise only the explicitly enabled local synthetic intake."""
    if not apps.is_installed("apps.casework_web"):
        return ""
    from apps.casework_web.guard import enabled

    if not enabled():
        return ""
    try:
        return reverse("casework_intake")
    except NoReverseMatch:
        return ""


def research_materials_url():
    """Link the public catalog, not an individual source or private workspace.

    The link conveys no material rights: the destination independently verifies
    each current release, permission and exact version on every read.
    """
    if (
        not apps.is_installed("apps.research_library")
        or getattr(settings, "FATWA_RESEARCH_LIBRARY_ENABLED", False) is not True
        or getattr(settings, "FATWA_RESEARCH_LIBRARY_PUBLIC_ENABLED", False) is not True
    ):
        return ""
    from apps.research_library.authority import LibraryAuthority

    if not isinstance(getattr(settings, "FATWA_RESEARCH_LIBRARY_AUTHORITY", None), LibraryAuthority):
        return ""
    try:
        return reverse("research_library:index")
    except NoReverseMatch:
        return ""


def editorial_category_url(category):
    """Link a current public editorial category using the catalog's own filter."""
    from . import services

    try:
        services.filters(category=category)
    except services.InvalidFilter:
        return ""
    if not normalize_editorial_search(category):
        # The catalog treats an empty normalized key as no category filter.
        # An apparent classification link must never open all categories.
        return ""
    return reverse("library_preview:index") + "?" + urlencode({"category": category})
