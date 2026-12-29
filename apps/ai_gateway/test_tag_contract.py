import json
from dataclasses import replace
from unittest import TestCase

from .tag_contract import ReviewedCatalogue, Tag, catalogue_digest, validate_candidates


def catalogue():
    return ReviewedCatalogue(
        "reviewed-list",
        1,
        "review-17",
        "other",
        "2026-01-01T00:00:00Z",
        (Tag("alpha", "Alpha"), Tag("beta", "\u0633\u0624\u0627\u0644")),
    )


class TagContractTests(TestCase):
    def parse(self, value):
        return validate_candidates(json.dumps(value).encode(), catalogue(), 9, 13, "a\u0633 b")

    def test_exact_ids_offsets_and_abstention(self):
        result = self.parse({"candidates": [{"tag_id": "alpha", "start": 10, "end": 11}]})
        self.assertEqual((result[0].tag_id, result[0].start, result[0].end), ("alpha", 10, 11))
        self.assertEqual(self.parse({"candidates": []}), ())
        self.assertNotEqual(
            catalogue_digest(catalogue()), catalogue_digest(replace(catalogue(), version=2))
        )

    def test_denies_unknown_extra_duplicate_invalid_offsets_empty_evidence(self):
        good = {"tag_id": "alpha", "start": 9, "end": 10}
        for entries in (
            [{**good, "tag_id": "invented"}],
            [{**good, "label": "new"}],
            [good, good],
            [{**good, "start": True}],
            [{**good, "start": 8}],
            [{**good, "start": 11, "end": 12}],
            [{**good, "end": 14}],
        ):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                self.parse({"candidates": entries})
        for raw in (
            b'{"candidates":[],"answer":"invented"}',
            b'{"candidates":[],"candidates":[]}',
            b"\xff",
            b" " * 4097,
            b'{"candidates":NaN}',
            b'{"candidates":false}',
        ):
            with self.subTest(raw=raw[:80]), self.assertRaises(ValueError):
                validate_candidates(raw, catalogue(), 9, 13, "a\u0633 b")

    def test_catalogue_exact_distinct_bounded_and_provenance(self):
        for changed in (
            replace(catalogue(), version=True),
            replace(catalogue(), review_id=""),
            replace(catalogue(), reviewed_at="2999-01-01T00:00:00Z"),
            replace(catalogue(), entries=()),
            replace(catalogue(), entries=(Tag("alpha", "Alpha"), Tag("alpha", "Beta"))),
            replace(catalogue(), entries=(Tag("alpha", " Alpha"),)),
            replace(catalogue(), entries=(Tag("alpha", "Alpha"), Tag("beta", "Alpha"))),
            replace(catalogue(), entries=tuple(Tag(f"t{i}", f"L{i}") for i in range(65))),
        ):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                catalogue_digest(changed)
