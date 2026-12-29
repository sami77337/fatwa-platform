"""Database-free HTTP shell checks for the existing public collection entry point."""

from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import patch

from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import services
from .policy import PreviewPolicy


@override_settings(
    FATWA_LIBRARY_PREVIEW_ENABLED=True,
    FATWA_EXPERIMENTAL_PUBLICATION_ENABLED=True,
    FATWA_CASE_CITATIONS_ENABLED=True,
    FATWA_KNOWLEDGE_LINKS_ENABLED=True,
)
class CollectionNavigationTests(SimpleTestCase):
    def setUp(self):
        super().setUp()
        policy = override_settings(
            FATWA_LIBRARY_PREVIEW_POLICY=PreviewPolicy(
                (), (), timezone.now() + timedelta(minutes=30), True
            )
        )
        policy.enable()
        self.addCleanup(policy.disable)
        self.client = Client(REMOTE_ADDR="127.0.0.1", HTTP_HOST="127.0.0.1")

    def catalog(self):
        # Replace only the storage-backed read with an empty synthetic DTO.
        # Real routing, preview policy, request boundary and template are exercised.
        with patch.object(services, "browse_response_projection", return_value=nullcontext({
            "items": [], "categories": [], "total": 0,
            "has_previous": False, "has_next": False,
        })):
            return self.client.get(reverse("library_preview:index"))

    @override_settings(FATWA_PUBLIC_COLLECTIONS_ENABLED=True)
    def test_enabled_collection_catalog_is_discoverable(self):
        page = self.catalog()
        self.assertContains(page, f'href="{reverse("public_collections:index")}"')

    @override_settings(FATWA_PUBLIC_COLLECTIONS_ENABLED=False)
    def test_disabled_collection_catalog_has_no_link(self):
        page = self.catalog()
        self.assertNotContains(page, f'href="{reverse("public_collections:index")}"')
