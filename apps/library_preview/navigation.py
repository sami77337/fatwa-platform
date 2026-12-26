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
