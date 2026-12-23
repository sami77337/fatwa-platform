"""Pure comparisons of independently supplied synthetic evaluation results."""

import copy
import json
import unittest

from .evaluation import ROOT, evaluate
from .regression import compare_reports


class RegressionTests(unittest.TestCase):
    def test_historical_reports_compare_without_claiming_acceptance(self):
        before = json.loads((ROOT / "metrics.json").read_text(encoding="utf-8"))
        after = json.loads((ROOT / "metrics_v14.json").read_text(encoding="utf-8"))
        result = compare_reports(before, after)
        self.assertEqual(result["changed_queries"], 0)
        self.assertEqual(result["query_count"], 42)
        self.assertEqual(result["status"], "COMPARISON_ONLY_NOT_ACCEPTANCE")
        self.assertNotEqual(result["before_version"], result["after_version"])

    def test_result_differences_recompute_scores_and_do_not_mutate_reports(self):
        before = evaluate()
        after = copy.deepcopy(before)
        candidate = after["queries"][0]
        removed = candidate["improved"].pop(0)
        candidate["improved_score"]["recall_at_5"] = 1.0
        original = copy.deepcopy(after)
        result = compare_reports(before, after)
        self.assertEqual(result["changed_queries"], 1)
        row = result["queries"][0]
        self.assertEqual(row["id"], candidate["id"])
        self.assertEqual(row["removed"], [removed])
        self.assertLess(row["delta"]["recall_at_5"], 0)
        self.assertLess(result["summary_delta"]["recall_at_5"], 0)
        self.assertEqual(after, original)

    def test_error_change_and_negative_controls_remain_visible(self):
        before = evaluate()
        after = copy.deepcopy(before)
        row = next(x for x in after["queries"] if x["invalid_query"])
        row["error"] = None
        result = compare_reports(before, after)
        self.assertEqual(result["changed_queries"], 1)
        changed = next(x for x in result["queries"] if x["id"] == row["id"])
        self.assertNotEqual(changed["before_error"], changed["after_error"])
        negative = next(x for x in after["queries"] if not x["expected"] and not x["invalid_query"])
        negative["improved"] = [before["queries"][0]["improved"][0]]
        result = compare_reports(before, after)
        self.assertEqual(result["summary_delta"]["negative_false_positive_queries"], 1)

    def test_incompatible_fixture_identity_and_duplicate_results_are_rejected(self):
        before = evaluate()
        for mutate in (
            lambda value: value.update(fixture_sha256="other"),
            lambda value: value["queries"].pop(),
            lambda value: value["queries"][0].update(expected=[]),
            lambda value: value["queries"][0].update(id=value["queries"][1]["id"]),
            lambda value: value["queries"][0].update(improved=["unknown"]),
            lambda value: value["queries"][0].update(improved=["hamza", "hamza"]),
        ):
            after = copy.deepcopy(before)
            mutate(after)
            with self.assertRaises(ValueError):
                compare_reports(before, after)
