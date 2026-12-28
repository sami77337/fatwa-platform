"""Neutral fixtures; actual specialist gold and source rights remain absent."""
import json
import unittest
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256

from apps.canonical_search import test_local_semantic_ranker as fixtures
from apps.canonical_search.test_local_semantic_ranker import FixtureEncoder, canonical, identity
from . import human_gold_replay as replay
from .human_gold_intake import IntakeError, evaluate


class GoldReplayTests(unittest.TestCase):
    """Reuse exact offline artifact setup and test the development replay seam."""

    setUp = fixtures.PinnedVectorRankerTests.setUp
    artifacts = fixtures.PinnedVectorRankerTests.artifacts
    load = fixtures.PinnedVectorRankerTests.load

    def setup_gold(self):
        self.queries = {"q1": "neutral astronomy question".encode(),
                        "q2": "neutral soil question".encode()}
        self.gold_manifest = {
            "schema": "human-gold-manifest-v1",
            "documents": [identity(row) for row in self.handles[:3]],
            "queries": [{"id": i, "query_sha256": sha256(q).hexdigest()}
                        for i, q in self.queries.items()],
        }
        self.gold = {
            "schema": "human-gold-judgements-v1",
            "manifest_sha256": sha256(canonical(self.gold_manifest)).hexdigest(),
            "provenance": "SYNTHETIC_FIXTURE",
            "author_ref": "fixture-author", "reviewer_ref": "fixture-reviewer",
            "judgements": [
                {**row, "labels": {handle.document_id: (
                    "RELEVANT" if row["id"] == "q1" and handle == self.handles[0]
                    else "NOT_RELEVANT") for handle in self.handles[:3]}}
                for row in self.gold_manifest["queries"]
            ],
        }
        self.ranker = self.load()

    def run_replay(self, **changes):
        manifest, gold = canonical(self.gold_manifest), canonical(self.gold)
        args = dict(
            manifest_raw=manifest, gold_raw=gold,
            expected_manifest_sha256=sha256(manifest).hexdigest(),
            expected_gold_sha256=sha256(gold).hexdigest(),
            expected_provenance="SYNTHETIC_FIXTURE",
            query_bytes=self.queries,
            source_manifest_raw=canonical(self.manifest),
            expected_pin=self.artifacts()["expected_pin"],
            ranker=self.ranker,
        )
        return replay.execute(**dict(args, **changes))

    def test_replay_exact_ranker_produces_valid_rank_run_without_text_or_acceptance(self):
        self.setup_gold()
        result = self.run_replay()
        body = json.loads(result)
        self.assertEqual(body["rankings"][0]["document_ids"],
                         [self.handles[i].document_id for i in (0, 2, 1)])
        self.assertEqual(len(FixtureEncoder.loaded.calls), 2)
        self.assertNotIn(b"neutral", result)
        artifacts = (canonical(self.gold_manifest), canonical(self.gold), result)
        scored = evaluate(*artifacts, expected_sha256=tuple(
            sha256(raw).hexdigest() for raw in artifacts),
            expected_provenance="SYNTHETIC_FIXTURE")
        self.assertEqual(scored["metrics"]["mean_reciprocal_rank_at_5"], 1)
        self.assertTrue(scored["gold_hash_bound"])
        self.assertEqual(scored["source_manifest_sha256"], self.artifacts()["expected_pin"].source_manifest_sha256)
        self.assertFalse(scored["scientific_acceptance"])
        self.assertFalse(scored["source_rights_verified"])

    def test_replayed_run_cannot_be_scored_against_changed_gold_even_if_rehashed(self):
        self.setup_gold()
        result = self.run_replay()
        self.gold["judgements"][0]["labels"][self.handles[1].document_id] = "RELEVANT"
        artifacts = (canonical(self.gold_manifest), canonical(self.gold), result)
        with self.assertRaises(IntakeError):
            evaluate(*artifacts, expected_sha256=tuple(
                sha256(raw).hexdigest() for raw in artifacts),
                expected_provenance="SYNTHETIC_FIXTURE")

    def test_v2_partial_rank_pool_is_rejected_even_with_rehashed_artifact(self):
        self.setup_gold()
        result = json.loads(self.run_replay())
        result["rankings"][0]["document_ids"].pop()
        artifacts = (canonical(self.gold_manifest), canonical(self.gold), canonical(result))
        with self.assertRaises(IntakeError):
            evaluate(*artifacts, expected_sha256=tuple(
                sha256(raw).hexdigest() for raw in artifacts),
                expected_provenance="SYNTHETIC_FIXTURE")

    def test_incomplete_frozen_gold_and_wrong_gold_pin_stop_before_ranking(self):
        self.setup_gold()
        with self.assertRaises(IntakeError):
            self.run_replay(expected_gold_sha256="0"*64)
        self.gold["judgements"][0]["labels"].pop(self.handles[0].document_id)
        with self.assertRaises(IntakeError):
            self.run_replay()
        self.assertEqual(FixtureEncoder.loaded.calls, [])

    def test_changed_query_and_changed_source_manifest_stop_before_ranking(self):
        self.setup_gold()
        changes = {**self.queries, "q2": b"different"}
        for args in ({"query_bytes": changes},
                     {"source_manifest_raw": canonical(self.manifest) + b" "}):
            with self.subTest(args=list(args)), self.assertRaises(IntakeError):
                self.run_replay(**args)
        self.assertEqual(FixtureEncoder.loaded.calls, [])

    def test_unindexed_source_pin_generation_even_with_rehashed_gold_are_rejected(self):
        self.setup_gold()
        for key, value in (("generation_id", self.handles[4].document_id),
                           ("source_pin_sha256", "f"*64)):
            previous = self.gold_manifest["documents"][0][key]
            self.gold_manifest["documents"][0][key] = value
            self.gold["manifest_sha256"] = sha256(canonical(self.gold_manifest)).hexdigest()
            with self.subTest(key=key), self.assertRaises(IntakeError):
                self.run_replay()
            self.gold_manifest["documents"][0][key] = previous
        self.assertEqual(FixtureEncoder.loaded.calls, [])

    def test_ranker_pin_change_or_expiry_never_return_partial_run(self):
        self.setup_gold()
        pin = self.artifacts()["expected_pin"]
        with self.assertRaises(IntakeError):
            self.run_replay(expected_pin=replace(pin, model_sha256="0"*64))
        def expire():
            self.clock.return_value = pin.valid_until + timedelta(seconds=1)
            return (1.0, 0.0, 0.0)
        FixtureEncoder.loaded.override = expire
        with self.assertRaises(IntakeError):
            self.run_replay()
