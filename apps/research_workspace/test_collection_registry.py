"""Verify existing collection handler and dispatcher registries agree (no DB)."""
from django.test import SimpleTestCase

from . import collection_views, views


class CollectionRegistryTests(SimpleTestCase):
    def test_declared_collection_handlers_are_reachable_through_existing_dispatcher(self):
        self.assertEqual(collection_views.ACTIONS, views.COLLECTION_ACTIONS)
        self.assertTrue(collection_views.ACTIONS <= views.ACTIONS)
