"""Search-result reason labels from already projected display fields only."""

from django.test import SimpleTestCase

from . import services


class BrowseReasonTests(SimpleTestCase):
    def test_matched_fields_and_neutral_reason_never_add_body(self):
        reference = {key: "" for key in services.SOURCE_FIELDS}
        reference["work_title"] = "Reference"
        row = {
            "id": "synthetic",
            "title": "Title Alpha",
            "category": "Beta Category",
            "body": "Body synthetic-public-display-value",
            "references": [reference],
        }
        for query, expected in (
            ("title", ["title"]),
            ("category", ["category"]),
            ("body", ["body"]),
            ("reference", ["reference"]),
            ("alpha beta", ["indexed"]),
            ("", []),
        ):
            with self.subTest(query=query):
                item = services._listing_item(row, services.normalize_editorial_search(query))
                self.assertEqual(item["match_reasons"], expected)
                self.assertNotIn("body", item)
                self.assertNotIn(row["body"], str(item))
                self.assertEqual(item["title"], row["title"])
                self.assertEqual(item["references"], row["references"])
    def test_reference_cross_field_phrase_is_neutral(self):
        reference = {key: "" for key in services.SOURCE_FIELDS}
        reference["work_title"] = "Alpha"
        reference["heading_title"] = "Beta"
        row = {"title": "Synthetic", "category": "General", "body": "Text", "references": [reference]}
        result = services._listing_item(row, "alpha beta")
        self.assertEqual(result["match_reasons"], ["indexed"])
