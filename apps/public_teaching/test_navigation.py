"""Ordinary navigation from a released scholar's metadata to their teaching page."""

from uuid import UUID

from django.test import SimpleTestCase, override_settings

from . import navigation


@override_settings(ROOT_URLCONF="apps.public_teaching.urls")
class ScholarNavigationTests(SimpleTestCase):
    def test_links_only_for_scholar_with_materials(self):
        first, second = UUID(int=1), UUID(int=2)
        records = {str(first): [{"title": "Synthetic material"}], str(second): []}

        class Current:
            def scholar(self, identifier):
                return {"materials": records[str(identifier)]}

        self.assertEqual(
            navigation.scholar_materials_url(Current(), first),
            f"/library-preview/teaching/scholars/{first}/#scholar-general-materials",
        )
        self.assertEqual(navigation.scholar_materials_url(Current(), second), "")
        self.assertEqual(navigation.scholar_materials_url(None, first), "")
