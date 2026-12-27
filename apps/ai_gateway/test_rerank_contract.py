"""Synthetic, dependency-free output contract tests."""
import json
import unittest

from .rerank_contract import candidate_id, validate_ranking


class RerankContractTests(unittest.TestCase):
    def setUp(self):
        self.ids = tuple(candidate_id("a" * 64, i) for i in range(3))

    def test_exact_permutation_or_explicit_abstention(self):
        self.assertEqual(validate_ranking(json.dumps({"ranking": list(reversed(self.ids))}).encode(), self.ids),
                         tuple(reversed(self.ids)))
        self.assertEqual(validate_ranking(b'{"ranking":[]}', self.ids), ())

    def test_cannot_invent_drop_duplicate_or_generate_claims(self):
        for value in [
            {"ranking": self.ids[:1]},
            {"ranking": (self.ids[0], self.ids[0], self.ids[2])},
            {"ranking": (*self.ids[:2], "0" * 64)},
            {"ranking": self.ids, "answer": "invented"},
            {"ranking": [True, 1, None]},
            {"ranking": [{"id": self.ids[0]}]},
            {"ranking": "all"},
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_ranking(json.dumps(value).encode(), self.ids)

    def test_malformed_transport_and_invalid_input_set(self):
        for raw in (b'{"ranking":[],"ranking":[]}', b"\xff", b"x"*4097, b'{"ranking":NaN}', "json"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                validate_ranking(raw, self.ids)
        for ids in ((), self.ids*2, (self.ids[0], self.ids[0]), ("bad",)):
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                validate_ranking(b'{"ranking":[]}', ids)

    def test_identity_is_bound_to_exact_batch_and_position(self):
        self.assertNotEqual(candidate_id("a"*64, 0), candidate_id("b"*64, 0))
        self.assertNotEqual(candidate_id("a"*64, 0), candidate_id("a"*64, 1))
        for batch, pos in (("invalid", 0), ("a"*64, True), ("a"*64, 5)):
            with self.assertRaises(ValueError):
                candidate_id(batch, pos)
