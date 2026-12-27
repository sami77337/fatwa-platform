import json
import unittest
from hashlib import sha256
from uuid import UUID

from .human_gold_intake import evaluate, IntakeError


def raw(value):
    return json.dumps(value, separators=(",", ":")).encode()


def pin(data):
    return sha256(data).hexdigest()


class GoldIntakeTests(unittest.TestCase):
    def setUp(self):
        self.ids = [str(UUID(int=n)) for n in (1, 2)]
        self.manifest = {
            "schema": "human-gold-manifest-v1",
            "documents": [
                {"document_id": d, "generation_id": str(UUID(int=3)),
                 "source_pin_sha256": str(i+1)*64}
                for i, d in enumerate(self.ids)
            ],
            "queries": [{"id": "q1", "query_sha256": "a"*64},
                        {"id": "q2", "query_sha256": "b"*64}],
        }
        self.gold = {
            "schema": "human-gold-judgements-v1", "provenance": "SYNTHETIC_FIXTURE",
            "manifest_sha256": pin(raw(self.manifest)),
            "author_ref": "fixture-author", "reviewer_ref": "fixture-reviewer",
            "judgements": [
                {"id": "q1", "query_sha256": "a"*64, "labels": {
                    self.ids[0]: "RELEVANT", self.ids[1]: "NOT_RELEVANT"}},
                {"id": "q2", "query_sha256": "b"*64, "labels": {
                    self.ids[0]: "NOT_RELEVANT", self.ids[1]: "NOT_RELEVANT"}},
            ],
        }
        self.run = {
            "schema": "human-gold-ranked-run-v1",
            "manifest_sha256": pin(raw(self.manifest)),
            "model_sha256": "c"*64, "index_sha256": "d"*64,
            "rankings": [{"id": "q1", "query_sha256": "a"*64,
                          "document_ids": list(reversed(self.ids))},
                         {"id": "q2", "query_sha256": "b"*64, "document_ids": []}],
        }

    def evaluate(self, provenance="SYNTHETIC_FIXTURE"):
        values = tuple(raw(v) for v in (self.manifest, self.gold, self.run))
        return evaluate(*values, expected_sha256=tuple(map(pin, values)),
                        expected_provenance=provenance)

    def test_metrics_and_unverified_status(self):
        result = self.evaluate()
        self.assertEqual(result["status"], "STRUCTURE_VALIDATED_PROVENANCE_UNVERIFIED")
        self.assertFalse(result["scientific_acceptance"])
        self.assertEqual(result["metrics"]["mean_reciprocal_rank_at_5"], .5)
        self.assertEqual(result["metrics"]["positive_queries"], 1)
        self.assertEqual(result["metrics"]["no_relevant_queries_empty_candidates"], 1)

    def test_exact_provenance_and_independent_claimed_review(self):
        with self.assertRaises(IntakeError):
            self.evaluate("OWNER_PROVIDED_HUMAN_JUDGEMENTS")
        self.gold["provenance"] = "OWNER_PROVIDED_HUMAN_JUDGEMENTS"
        self.assertFalse(self.evaluate(self.gold["provenance"])["human_provenance_verified"])
        self.gold["reviewer_ref"] = self.gold["author_ref"]
        with self.assertRaises(IntakeError):
            self.evaluate(self.gold["provenance"])

    def test_partial_or_fabricated_labels_fail(self):
        del self.gold["judgements"][0]["labels"][self.ids[0]]
        with self.assertRaises(IntakeError):
            self.evaluate()

    def test_rank_run_unknown_duplicate_stale_query_fail(self):
        for ids in ([self.ids[0]]*2, [str(UUID(int=99))]):
            self.run["rankings"][0]["document_ids"] = ids
            with self.assertRaises(IntakeError):
                self.evaluate()
        self.run["rankings"][0]["document_ids"] = self.ids
        self.run["rankings"][0]["query_sha256"] = "e"*64
        with self.assertRaises(IntakeError):
            self.evaluate()

    def test_changed_manifest_or_wrong_expected_hash_fails(self):
        values = tuple(raw(v) for v in (self.manifest, self.gold, self.run))
        with self.assertRaises(IntakeError):
            evaluate(*values, expected_sha256=("0"*64, *tuple(map(pin, values[1:]))),
                     expected_provenance="SYNTHETIC_FIXTURE")
        self.manifest["documents"][0]["source_pin_sha256"] = "e"*64
        with self.assertRaises(IntakeError):
            self.evaluate()

    def test_duplicate_json_key_denied_even_with_valid_hash(self):
        values = list(map(raw, (self.manifest, self.gold, self.run)))
        values[1] = values[1].replace(b'"schema":', b'"schema":"duplicate","schema":', 1)
        with self.assertRaises(IntakeError):
            evaluate(*values, expected_sha256=tuple(map(pin, values)),
                     expected_provenance="SYNTHETIC_FIXTURE")
