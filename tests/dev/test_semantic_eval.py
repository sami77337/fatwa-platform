"""Pure synthetic metric and provenance checks; no network or ML runtime."""

import json
import unittest
from hashlib import sha256

from tools.dev.semantic_eval import fixture_from_bytes, score_rankings, verify_bytes


def fixture():
    return {
        "synthetic_only": True,
        "docs": {"a": "lamp", "b": "train", "c": "plant"},
        "queries": [
            {
                "id": "q1",
                "text": "light",
                "gold": ["a"],
                "hard_negative": ["b"],
                "kind": "paraphrase",
            },
            {"id": "q2", "text": "glass", "gold": [], "hard_negative": [], "kind": "no_answer"},
        ],
    }


class SemanticEvalTests(unittest.TestCase):
    def test_hash_and_synthetic_flag_are_explicit(self):
        raw = json.dumps(fixture()).encode()
        self.assertEqual(
            fixture_from_bytes(raw, sha256(raw).hexdigest(), synthetic_only=True), fixture()
        )
        with self.assertRaises(ValueError):
            fixture_from_bytes(raw, "0" * 64, synthetic_only=True)
        with self.assertRaises(ValueError):
            fixture_from_bytes(raw, sha256(raw).hexdigest(), synthetic_only=False)
        with self.assertRaises(ValueError):
            verify_bytes(b"abc", 4, sha256(b"abc").hexdigest())
        with self.assertRaises(ValueError):
            verify_bytes(b"abc", 3, "0" * 64)

    def test_malformed_gold_and_duplicate_queries_rejected(self):
        for mutation in ("unknown", "overlap", "duplicate"):
            data = fixture()
            if mutation == "unknown":
                data["queries"][0]["gold"] = ["bad"]
            elif mutation == "overlap":
                data["queries"][0]["hard_negative"] = ["a"]
            else:
                data["queries"][1]["id"] = "q1"
            raw = json.dumps(data).encode()
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                fixture_from_bytes(raw, sha256(raw).hexdigest(), synthetic_only=True)

    def test_metrics_keep_no_answer_separate_and_hard_negative_order(self):
        result = score_rankings(fixture(), {"q1": [("b", 0.9), ("a", 0.8)], "q2": [("c", 0.1)]})
        self.assertEqual(result["positive_count"], 1)
        self.assertEqual(result["means"]["precision_at_5_fixed"], 0.2)
        self.assertEqual(result["means"]["precision_at_5_returned"], 0.5)
        self.assertEqual(result["means"]["recall_at_5"], 1)
        self.assertEqual(result["means"]["reciprocal_rank_at_5"], 0.5)
        self.assertFalse(result["per_query"][0]["hard_negatives_below_gold"])
        self.assertEqual(result["no_answer"][0]["top"], ["c", 0.1])
        self.assertNotIn("correct", result["no_answer"][0])

    def test_unknown_duplicate_or_unsorted_ranking_rejected(self):
        for ranked in [[("z", 0.5)], [("a", 0.5), ("a", 0.4)], [("a", 0.4), ("b", 0.5)]]:
            with self.subTest(ranked=ranked), self.assertRaises(ValueError):
                score_rankings(fixture(), {"q1": ranked, "q2": []})

    def test_missing_gold_is_miss_not_failure_of_evaluator(self):
        result = score_rankings(fixture(), {"q1": [("b", 1)], "q2": []})
        self.assertEqual(result["means"]["recall_at_5"], 0)
        self.assertEqual(result["means"]["reciprocal_rank_at_5"], 0)
        self.assertIsNone(result["no_answer"][0]["top"])

    def test_hard_negative_denominator_excludes_undesigned_controls(self):
        data = fixture()
        data["queries"].append(
            {"id": "q3", "text": "leaf", "gold": ["c"], "hard_negative": [], "kind": "lexical"}
        )
        result = score_rankings(data, {"q1": [("a", 1), ("b", 0)], "q2": [], "q3": [("c", 1)]})
        self.assertEqual(result["positive_count"], 2)
        self.assertEqual(result["hard_negative_eligible_count"], 1)
        self.assertEqual(result["hard_negative_pass_count"], 1)
        self.assertIsNone(result["per_query"][1]["hard_negatives_below_gold"])
