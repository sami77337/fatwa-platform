"""Pure fabricated fixtures; never read owner source material."""

import json
import unittest
from hashlib import sha256

from tools.fiqh_import.book622_candidate import (
    UPSTREAM_DB_SHA256,
    UPSTREAM_TITLE_SHA256,
    CandidateError,
    Shape,
    merge_candidate,
)


def encode(rows):
    return b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode() for row in rows)


def fixture():
    root = dict(
        source_row_id=1,
        parent_source_row_id=None,
        source_page_id=20,
        printed_part="intro",
        printed_page=5,
        source_page_number=None,
        source_order=1,
        sibling_order=1,
        depth=1,
        title_text=None,
    )
    child = dict(root, source_row_id=2, parent_source_row_id=1, source_order=2, depth=2)
    titles = [
        dict(source_row_id=1, lucene_title_key="622-1", title="  Fake \r\n heading  "),
        dict(source_row_id=2, lucene_title_key="622-2", title="Fake child"),
    ]
    return [root, child], titles


class ReconstructionTests(unittest.TestCase):
    def merge(self, rows=None, titles=None, **overrides):
        original_rows, original_titles = fixture()
        raw = encode(original_rows if rows is None else rows)
        title_raw = encode(original_titles if titles is None else titles)
        params = dict(
            structure_sha256=sha256(raw).hexdigest(),
            title_map_sha256=sha256(title_raw).hexdigest(),
            upstream_db_sha256=UPSTREAM_DB_SHA256,
            upstream_title_sha256=UPSTREAM_TITLE_SHA256,
            shape=Shape(2, (1,), {1: 1, 2: 1}),
        )
        params.update(overrides)
        return merge_candidate(raw, title_raw, **params)

    def test_exact_titles_location_and_null_page_number_preserved(self):
        result = self.merge()
        rows = [json.loads(line) for line in result["reconstructed-candidate.jsonl"].splitlines()]
        self.assertEqual(rows[0]["title_text"], fixture()[1][0]["title"])
        self.assertEqual(rows[0]["printed_page"], 5)
        self.assertIsNone(rows[0]["source_page_number"])
        self.assertIsNone(rows[0]["source_entry_number"])
        self.assertEqual(rows[1]["path_ids"], [1, 2])
        self.assertEqual(rows[0]["children_count"], 1)
        self.assertFalse(rows[0]["is_leaf"])
        self.assertEqual(self.merge(), result)
        manifest = json.loads(result["candidate-manifest.json"])
        self.assertEqual(manifest["status"], "RECONSTRUCTED_CANDIDATE")
        self.assertNotIn("source_archive_sha256", manifest)
        self.assertFalse(manifest["historical_archive_verified"])
        self.assertEqual(
            manifest["artifacts"]["reconstructed-candidate.jsonl"]["sha256"],
            sha256(result["reconstructed-candidate.jsonl"]).hexdigest(),
        )

    def test_wrong_hashes_and_graph_are_rejected(self):
        for key in (
            "structure_sha256",
            "title_map_sha256",
            "upstream_db_sha256",
            "upstream_title_sha256",
        ):
            with self.subTest(key=key), self.assertRaises(CandidateError):
                self.merge(**{key: "a" * 64})
        for key, value in (
            ("parent_source_row_id", 2),
            ("depth", 3),
            ("sibling_order", 2),
            ("printed_page", 0),
            ("title_text", "invented"),
        ):
            rows, titles = fixture()
            rows[1][key] = value
            with self.subTest(key=key), self.assertRaises(CandidateError):
                self.merge(rows, titles)

    def test_title_map_must_match_every_exact_id_and_key(self):
        rows, titles = fixture()
        for changed in (
            titles[:1],
            [titles[0], titles[0]],
            [titles[0], dict(titles[1], lucene_title_key="623-2")],
            [titles[0], dict(titles[1], title=" ")],
        ):
            with self.assertRaises(CandidateError):
                self.merge(rows, changed)
